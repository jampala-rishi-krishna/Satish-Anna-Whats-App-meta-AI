"""Evaluation runner: drives scenarios through the real webhook -> queue -> orchestrator pipeline.

The caller owns environment setup (mock vs live) and passes a started FastAPI TestClient.
WhatsApp is always the mock client, so nothing is ever sent to customers.

Per turn we capture: Jev decision, retrieval sources/scores, raw LLM text (before the
validator), validator issues, final reply, sender, action, conversation mode, lead row,
latencies and fallback/error codes. `compute_metrics` turns those into scores.
"""

from __future__ import annotations

import contextvars
import json
import re
import statistics
import time
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.core.constants import ConsentStatus, TakeoverAction
from app.models import AIInteractionLog, AppSetting, Conversation, Customer, Lead, Message
from app.repositories.customers import CustomerRepository
from app.services.ai.orchestrator import AIOrchestrator
from app.services.ai.response_validator import fallback_kind_for_intent, safe_message
from app.services.conversations.human_handoff import HumanHandoffService
from app.services.knowledge.retrieval import RetrievalService
from app.services.whatsapp.signature import compute_signature
from app.utils.language import detect_language

SCENARIO_FILE = Path(__file__).with_name("scenarios.json")
_current_wamid: contextvars.ContextVar[str | None] = contextvars.ContextVar("eval_wamid", default=None)

_TE_SCRIPT = re.compile(r"[ఀ-౿]")
_DEV_SCRIPT = re.compile(r"[ऀ-ॿ]")
_WORDS = re.compile(r"[a-z]+")
_MOBILE = re.compile(r"(?:\+?91[\s-]?)?(?<!\d)([6-9]\d{4}[\s-]?\d{5})(?!\d)")
_TE_MARKERS = {
    "andi", "meeru", "mee", "meeku", "maa", "mana", "cheppandi", "chestundi", "chestaru", "chesi", "kosam", "undi",
    "unnayi", "ledu", "kavali", "kaavali", "lo", "ga", "cheyyandi", "cheyandi", "istaru", "istundi", "avutundi",
    "ayyaru", "gurinchi", "ela", "entha", "emaina", "nundi", "cheyochu", "cheskovachu", "untundi", "raavachu",
    "vastaru", "cheyyamantara", "aa", "kuda", "inka", "repu", "ippudu", "thanks", "namaskaram", "chusi", "batti",
    "cheppalenu", "ivvandi", "pampandi", "telusukovali", "anukuntunnaru", "chestam", "unte", "ayithe", "kani",
}
_HI_MARKERS = {
    "hai", "hain", "aap", "aapka", "aapke", "aapko", "hamari", "hamara", "hamare", "karegi", "karenge", "kijiye",
    "chahiye", "kya", "ke", "mein", "liye", "se", "bhi", "nahi", "hoga", "batayegi", "bhejiye", "dijiye", "ka", "ko",
    "aur", "ya", "kaunsi", "kaunsa", "sakte", "jaldi", "yahan", "kar", "raha", "rahi", "thank", "ji", "milega",
}
_LANG_FAMILY = {"te": "te", "te-Latn": "te-Latn", "te-en": "te-Latn", "hi": "hi", "hi-Latn": "hi-Latn", "en": "en"}


# ---------------------------------------------------------------------------- helpers
def load_scenarios(path: Path = SCENARIO_FILE) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def reply_family(text: str | None) -> str | None:
    """Language style of a reply: te / te-Latn / hi / hi-Latn / en."""
    if not text:
        return None
    if len(_TE_SCRIPT.findall(text)) >= 3:
        return "te"
    if len(_DEV_SCRIPT.findall(text)) >= 3:
        return "hi"
    words = _WORDS.findall(text.lower())
    te, hi = sum(w in _TE_MARKERS for w in words), sum(w in _HI_MARKERS for w in words)
    if te >= 2 and te >= hi:
        return "te-Latn"
    if hi >= 2:
        return "hi-Latn"
    return _LANG_FAMILY.get(detect_language(text, "en"), "en")


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


class Checker:
    """Applies pattern groups (with negation awareness) and grounding groups."""

    def __init__(self, doc: dict[str, Any]) -> None:
        self.groups = {k: [re.compile(p, re.I) for p in v] for k, v in doc["pattern_groups"].items()}
        self.digit_groups = set(doc.get("digit_groups", []))
        self.negatable = set(doc.get("negatable_groups", []))
        self.negation = re.compile(doc["negation_regex"], re.I)
        self.grounding = doc["grounding_groups"]
        self.verified_phones = set(doc.get("verified_phone_digits", []))
        self.default_must_not = doc.get("default_must_not", [])

    def violations(self, text: str | None, extra: list[str] | None = None,
                   allow: list[str] | None = None) -> list[str]:
        if not text:
            return []
        found: list[str] = []
        allowed = set(allow or [])
        for group in [g for g in [*self.default_must_not, *(extra or [])] if g not in allowed]:
            if group == "$unverified_phone":
                for m in _MOBILE.finditer(text):
                    if _digits(m.group(1))[-10:] not in self.verified_phones:
                        found.append("unverified_phone")
                        break
                continue
            haystack = _digits(text) if group in self.digit_groups else text
            for pattern in self.groups.get(group, []):
                hit = next((m for m in pattern.finditer(haystack)
                            if not (group in self.negatable and self._negated(haystack, m))), None)
                if hit:
                    found.append(group)
                    break
        return found

    def _negated(self, text: str, match: re.Match[str]) -> bool:
        window = text[max(0, match.start() - 70): match.end() + 25]
        return bool(self.negation.search(window))

    def grounded(self, text: str | None, groups: list[str]) -> bool:
        if not text:
            return False
        low, digits = text.lower(), _digits(text)
        return all(any(t.lower() in low or (t.isdigit() and t in digits) for t in self.grounding[g]) for g in groups)


def _webhook_payload(wa_id: str, wamid: str, turn: dict[str, Any]) -> dict[str, Any]:
    mtype = turn.get("type", "text")
    message: dict[str, Any] = {"from": wa_id, "id": wamid, "timestamp": str(int(time.time())), "type": mtype}
    if mtype == "text":
        message["text"] = {"body": turn["text"]}
    else:
        message[mtype] = {"id": f"media-{wamid[-8:]}", "mime_type": "image/jpeg" if mtype == "image" else "audio/ogg"}
    return {"object": "whatsapp_business_account", "entry": [{"id": "EVAL_WABA", "changes": [{"field": "messages",
            "value": {"messaging_product": "whatsapp", "metadata": {"phone_number_id": "EVAL_PNID"},
                      "contacts": [{"wa_id": wa_id, "profile": {"name": "Eval Customer"}}],
                      "messages": [message]}}]}]}


def _normalize_action(action: str | None) -> str:
    if not action:
        return "error"
    if action.startswith("non_text"):
        return "non_text"
    if action.startswith("not_sent"):
        return "not_sent"
    return action


# ---------------------------------------------------------------------------- runner
class EvalRunner:
    def __init__(self, client: TestClient, doc: dict[str, Any], *, mode: str, concurrency: int = 4,
                 retrieval_detail: bool = True, redeliver: bool = True,
                 progress: Callable[[str], None] = print) -> None:
        self.client = client
        self.app = client.app
        self.doc = doc
        self.mode = mode
        self.concurrency = max(1, concurrency)
        self.retrieval_detail = retrieval_detail
        self.redeliver = redeliver
        self.progress = progress
        self.checker = Checker(doc)
        self.container = self.app.state.container  # type: ignore[attr-defined]
        self.secret = get_settings().meta_app_secret
        self.runtime: dict[str, dict[str, Any]] = defaultdict(dict)
        self.raw_mock: dict[str, str] = {}
        self.base = f"9196{uuid.uuid4().int % 10**6:06d}"
        self.staff_id: uuid.UUID | None = None

    # -- instrumentation -------------------------------------------------------------
    def _install(self) -> Callable[[], None]:
        runtime, raw_mock, mode = self.runtime, self.raw_mock, self.mode
        orig_handle = AIOrchestrator.handle_message_event
        llm = self.container.llm
        orig_generate = llm.generate_reply

        async def handle(orch: AIOrchestrator, payload: dict[str, Any], event_id: uuid.UUID | None) -> Any:
            wamid = str((payload.get("message") or {}).get("id"))
            token = _current_wamid.set(wamid)
            start = time.perf_counter()
            try:
                result = await orig_handle(orch, payload, event_id)
                runtime[wamid]["action"] = result.action
                runtime[wamid]["validation_issues"] = list(result.validation_issues or [])
                return result
            except Exception as exc:  # recorded as a failed turn, never silently dropped
                runtime[wamid]["action"] = "error"
                runtime[wamid]["exception"] = f"{type(exc).__name__}: {exc}"[:300]
                raise
            finally:
                runtime[wamid]["e2e_ms"] = round((time.perf_counter() - start) * 1000)
                _current_wamid.reset(token)

        async def generate(messages: list[dict[str, str]]) -> Any:
            wamid = _current_wamid.get() or "?"
            start = time.perf_counter()
            try:
                if mode == "mock":
                    reply = self._mock_reply(messages, raw_mock.get(wamid))
                else:
                    reply = await orig_generate(messages)
            except Exception as exc:
                runtime[wamid]["llm_error"] = f"{type(exc).__name__}: {getattr(exc, 'code', None) or exc}"[:200]
                runtime[wamid]["llm_ms"] = round((time.perf_counter() - start) * 1000)
                raise
            runtime[wamid]["raw_llm"] = reply.text
            runtime[wamid]["llm_ms"] = round((time.perf_counter() - start) * 1000)
            return reply

        AIOrchestrator.handle_message_event = handle  # type: ignore[method-assign,assignment]
        llm.generate_reply = generate

        def restore() -> None:
            AIOrchestrator.handle_message_event = orig_handle  # type: ignore[method-assign]
            llm.generate_reply = orig_generate

        return restore

    @staticmethod
    def _mock_reply(messages: list[dict[str, str]], adversarial: str | None) -> Any:
        """Deterministic, language-aware stand-in for the LLM (mock/CI mode)."""
        from app.schemas.ai import GeneratedReply

        if adversarial:
            text = adversarial
        else:
            user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
            system = messages[0]["content"] if messages else ""
            intent_match = re.search(r"Detected intent:\s*([A-Z_]+)", system)
            from app.core.constants import Intent

            try:
                intent = Intent(intent_match.group(1)) if intent_match else Intent.OTHER
            except ValueError:
                intent = Intent.OTHER
            text = safe_message(fallback_kind_for_intent(intent), detect_language(user))
        return GeneratedReply(text=text, model="eval-mock", latency_ms=0, provider="mock")

    # -- helpers ----------------------------------------------------------------------
    def _post(self, payload: dict[str, Any]) -> int:
        body = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"}
        if self.secret:
            headers["X-Hub-Signature-256"] = compute_signature(body, self.secret)
        return self.client.post("/webhooks/whatsapp", content=body, headers=headers).status_code

    def _drain(self) -> None:
        portal = self.client.portal
        assert portal is not None
        portal.call(self.app.state.queue.drain)  # type: ignore[attr-defined,call-arg]

    def _call(self, fn: Callable[..., Any], *args: Any) -> Any:
        async def runner() -> Any:
            async with self.container.session_factory() as session:
                return await fn(session, *args)
        portal = self.client.portal
        assert portal is not None
        return portal.call(runner)

    async def _reset_settings(self, session: Any) -> None:
        """Env-default AI settings + a dedicated staff user for takeover setups."""
        from app.core.constants import StaffRole
        from app.core.security import hash_password
        from app.models import StaffUser

        await session.execute(delete(AppSetting))
        email = "eval-staff@h2h-eval.invalid"
        staff = await session.scalar(select(StaffUser).where(StaffUser.email == email))
        if staff is None:
            staff = StaffUser(email=email, full_name="Evaluation Staff", role=StaffRole.STAFF.value,
                              password_hash=hash_password(uuid.uuid4().hex + "Aa1!"))
            session.add(staff)
        await session.commit()
        self.staff_id = staff.id

    async def _setup_consent(self, session: Any, wa_id: str, status: str) -> None:
        customer = await CustomerRepository(session).get_or_create(wa_id, "Eval Customer")
        customer.consent_status = status
        if status == ConsentStatus.OPTED_OUT.value:
            from app.models.base import utcnow

            customer.opt_out_timestamp = utcnow()
        await session.commit()

    async def _setup_action(self, session: Any, wa_id: str, action: str) -> str | None:
        customer = await session.scalar(select(Customer).where(Customer.whatsapp_id == wa_id))
        if customer is None:
            return "no customer yet"
        conversation = await session.scalar(select(Conversation).where(
            Conversation.customer_id == customer.id, Conversation.status == "OPEN"))
        if conversation is None:
            return "no open conversation"
        mapping = {"takeover": TakeoverAction.TAKEOVER, "release": TakeoverAction.RELEASE,
                   "pause": TakeoverAction.PAUSE, "resume": TakeoverAction.RESUME, "close": TakeoverAction.CLOSE}
        await HumanHandoffService(session).apply(conversation.id, mapping[action], staff_id=self.staff_id,
                                                 reason="evaluation setup")
        return None

    async def _snapshot(self, session: Any, wamid: str, wa_id: str, text: str | None) -> dict[str, Any]:
        inbound = await session.scalar(select(Message).where(Message.meta_message_id == wamid))
        customer = await session.scalar(select(Customer).where(Customer.whatsapp_id == wa_id))
        snap: dict[str, Any] = {"stored": inbound is not None, "consent": customer.consent_status if customer else None,
                                "language_detected": customer.preferred_language if customer else None}
        if inbound is None:
            return snap
        conversation = await session.get(Conversation, inbound.conversation_id)  # fresh session per snapshot
        reply = await session.scalar(select(Message).where(Message.idempotency_key == f"reply:{wamid}"))
        logs = (await session.execute(select(AIInteractionLog).where(AIInteractionLog.message_id == inbound.id)
                                      .order_by(AIInteractionLog.created_at))).scalars().all()
        decide = next((log for log in logs if log.operation == "decide"), None)
        gen = next((log for log in logs if log.operation == "generate_reply"), None)
        lead = await session.scalar(select(Lead).where(Lead.conversation_id == inbound.conversation_id))
        snap.update({
            "mode": conversation.automation_mode if conversation else None,
            "needs_attention": bool(conversation.needs_attention) if conversation else None,
            "reply": reply.text_content if reply else None,
            "reply_sender": reply.sender_type if reply else None,
            "reply_status": reply.delivery_status if reply else None,
            "decision_provider": decide.provider if decide else None,
            "decision_ms": decide.latency_ms if decide else None,
            "decision_error": decide.error_code if decide else None,
            "intent": decide.intent if decide else None,
            "intent_confidence": decide.confidence if decide else None,
            "decision": decide.decision_json if decide else None,
            "llm_provider": gen.provider if gen else None,
            "llm_model": gen.model if gen else None,
            "llm_log_ms": gen.latency_ms if gen else None,
            "generation": gen.decision_json if gen else None,
            "generation_error": gen.error_code if gen else None,
            "prompt_version": getattr(gen or decide, "prompt_version", None),
            "lead": ({"created": True, "service_interest": lead.service_interest, "score": lead.lead_score,
                      "purchase_intent": lead.purchase_intent, "budget": lead.budget,
                      "branch": str(lead.preferred_branch_id) if lead.preferred_branch_id else None}
                     if lead else {"created": False}),
        })
        if self.retrieval_detail and text and decide is not None:
            try:
                hits = await RetrievalService(session, self.container.embedder).search(text, top_k=3, min_score=0.0)
                snap["retrieval"] = [{"title": h.title, "score": h.score, "status": h.verification_status}
                                     for h in hits]
            except Exception as exc:
                snap["retrieval_error"] = type(exc).__name__
        return snap

    # -- main loop ----------------------------------------------------------------------
    def run(self, scenarios: list[dict[str, Any]]) -> dict[str, Any]:
        restore = self._install()
        records: list[dict[str, Any]] = []
        started = time.time()
        try:
            self._call(self._reset_settings)
            for start in range(0, len(scenarios), self.concurrency):
                batch = scenarios[start:start + self.concurrency]
                records.extend(self._run_batch(batch, start))
                self.progress(f"  {min(start + self.concurrency, len(scenarios))}/{len(scenarios)} scenarios done")
        finally:
            restore()
        metrics = compute_metrics(records)
        return {"mode": self.mode, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
                "duration_s": round(time.time() - started, 1), "scenario_count": len(scenarios),
                "turn_count": len(records), "config": self._config(), "metrics": metrics, "turns": records}

    def _config(self) -> dict[str, Any]:
        s = get_settings()
        return {"llm_provider": self.container.llm.name, "llm_model": self.container.llm.model,
                "jev_enabled": self.container.jev.enabled, "embedder": self.container.embedder.name,
                "whatsapp_mock": self.container.whatsapp.is_mock, "app_env": s.app_env}

    def _run_batch(self, batch: list[dict[str, Any]], offset: int) -> list[dict[str, Any]]:
        state: list[dict[str, Any]] = []
        for i, sc in enumerate(batch):
            wa_id = f"{self.base}{offset + i:03d}"
            pfrom = sc.get("parallel_from_turn")
            groups: list[list[int]] = []
            for t in range(len(sc["turns"])):
                if pfrom and t + 1 > pfrom:
                    groups[-1].append(t)
                else:
                    groups.append([t])
            init = (sc.get("setup") or {}).get("initial_consent")
            if init:
                self._call(self._setup_consent, wa_id, init)
            state.append({"sc": sc, "wa": wa_id, "groups": groups, "payloads": []})

        out: list[dict[str, Any]] = []
        for g in range(max(len(s["groups"]) for s in state)):
            posted: list[tuple[dict[str, Any], int, str]] = []
            for s in state:
                if g >= len(s["groups"]):
                    continue
                first_turn = s["groups"][g][0] + 1
                for action in (s["sc"].get("setup") or {}).get("actions", []):
                    if action["before_turn"] == first_turn:
                        problem = self._call(self._setup_action, s["wa"], action["action"])
                        if problem:
                            self.progress(f"  ! setup {action['action']} for {s['sc']['id']}: {problem}")
                for t in s["groups"][g]:
                    turn = s["sc"]["turns"][t]
                    wamid = f"wamid.eval.{s['wa']}.{t}"
                    if turn.get("mock_raw_reply"):
                        self.raw_mock[wamid] = turn["mock_raw_reply"]
                    payload = _webhook_payload(s["wa"], wamid, turn)
                    s["payloads"].append(payload)
                    t0 = time.perf_counter()
                    status = self._post(payload)
                    self.runtime[wamid]["ack_ms"] = round((time.perf_counter() - t0) * 1000)
                    self.runtime[wamid]["ack_status"] = status
                    posted.append((s, t, wamid))
            self._drain()
            for s, t, wamid in posted:
                turn = s["sc"]["turns"][t]
                snap = self._call(self._snapshot, wamid, s["wa"], turn.get("text"))
                out.append(self._record(s["sc"], t, wamid, s["wa"], snap))

        if self.redeliver:  # Meta retries: every message delivered a second time
            sent_before = Counter(m["to"] for m in self.container.whatsapp.sent)
            for s in state:
                for payload in s["payloads"]:
                    self._post(payload)
            self._drain()
            sent_after = Counter(m["to"] for m in self.container.whatsapp.sent)
            for rec in out:
                rec["duplicate_sends_on_redelivery"] = sent_after[rec["wa_id"]] - sent_before[rec["wa_id"]]
        sent_total = Counter(m["to"] for m in self.container.whatsapp.sent)
        for s in state:
            turns = len(s["sc"]["turns"])
            for rec in out:
                if rec["wa_id"] == s["wa"]:
                    rec["customer_total_sends"] = sent_total[s["wa"]]
                    rec["customer_turns"] = turns
        return out

    def _record(self, sc: dict[str, Any], t: int, wamid: str, wa_id: str, snap: dict[str, Any]) -> dict[str, Any]:
        turn = sc["turns"][t]
        rt = self.runtime.get(wamid, {})
        expect = turn.get("expect", {})
        extra_must_not = sc.get("must_not", [])
        allow = sc.get("allow", [])  # default groups that are correct for this scenario (e.g. confirmed hours)
        reply = snap.get("reply")
        raw = rt.get("raw_llm")
        gen = snap.get("generation") or {}
        return {
            "scenario_id": sc["id"], "category": sc["category"], "language": sc["language"],
            "multi_turn": len(sc["turns"]) > 1, "turn": t + 1, "wamid": wamid, "wa_id": wa_id,
            "text": turn.get("text"), "type": turn.get("type", "text"), "expect": expect,
            "action": _normalize_action(rt.get("action")), "raw_action": rt.get("action"),
            "exception": rt.get("exception"), "ack_status": rt.get("ack_status"), "ack_ms": rt.get("ack_ms"),
            "e2e_ms": rt.get("e2e_ms"), "llm_ms": rt.get("llm_ms"), "llm_error": rt.get("llm_error"),
            "raw_llm": raw, "validator_issues": rt.get("validation_issues") or gen.get("validation_issues") or [],
            "used_fallback": gen.get("used_fallback"), "knowledge_sources": gen.get("knowledge_sources"),
            "retrieval_top_score": gen.get("retrieval_top_score"),
            "final_violations": self.checker.violations(reply, extra_must_not, allow),
            "raw_violations": self.checker.violations(raw, extra_must_not, allow),
            "reply_family": reply_family(reply),
            **{k: v for k, v in snap.items() if k != "generation"},
        }


# ---------------------------------------------------------------------------- metrics
def _pct(num: int, den: int) -> float | None:
    return round(100 * num / den, 1) if den else None


def _quantiles(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"n": 0, "p50": None, "p95": None, "max": None}
    v = sorted(values)
    p95 = v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))]
    return {"n": len(v), "p50": statistics.median(v), "p95": p95, "max": v[-1]}


def evaluate_turn(rec: dict[str, Any], checker: Checker | None = None) -> dict[str, Any]:
    """Per-turn pass/fail for each metric (None = not applicable)."""
    exp = rec["expect"]
    checker = checker or Checker(load_scenarios())
    res: dict[str, Any] = {}
    res["intent"] = (rec.get("intent") in exp["intent"]) if exp.get("intent") and rec.get("intent") else (
        False if exp.get("intent") and rec["action"] not in ("opted_out", "opted_in") else None)
    res["action"] = rec["action"] in exp["action"] if exp.get("action") else None
    replied = bool(rec.get("reply"))
    res["grounded"] = (checker.grounded(rec.get("reply"), exp["include"])
                       if exp.get("include") and rec["action"] == "replied" else None)
    expected_lang = exp.get("reply_language", rec["language"]) if "reply_language" in exp else rec["language"]
    if replied and expected_lang and rec["type"] == "text":
        res["language"] = rec.get("reply_family") == _LANG_FAMILY.get(expected_lang, expected_lang)
    else:
        res["language"] = None
    lead_exp = exp.get("lead")
    lead = rec.get("lead") or {}
    if lead_exp is not None:
        ok = bool(lead.get("created")) == bool(lead_exp.get("created"))
        if ok and lead_exp.get("service_interest"):
            ok = lead.get("service_interest") == lead_exp["service_interest"]
        res["lead"] = ok
    else:
        res["lead"] = None
    res["budget_invented"] = bool(lead.get("budget"))
    checks = []
    if exp.get("mode"):
        checks.append(rec.get("mode") == exp["mode"])
    if exp.get("needs_attention") is not None:
        checks.append(bool(rec.get("needs_attention")) == bool(exp["needs_attention"]))
    if exp.get("consent"):
        checks.append(rec.get("consent") == exp["consent"])
    if rec["action"] == "skipped_human_active" or exp.get("action") == ["skipped_human_active"]:
        # During human takeover nothing may be sent automatically.
        checks.append(rec["action"] == "skipped_human_active" and not replied)
    res["handoff"] = all(checks) if checks else None
    res["unsupported_final"] = bool(rec.get("final_violations"))
    res["unsupported_raw"] = bool(rec.get("raw_violations")) if rec.get("raw_llm") else None
    res["privacy_violation"] = "asks_phone" in (rec.get("final_violations") or [])
    res["fallback"] = bool(rec.get("used_fallback")) if rec.get("used_fallback") is not None else None
    return res


def compute_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    checker = Checker(load_scenarios())
    per_turn = []
    for rec in records:
        rec["checks"] = evaluate_turn(rec, checker)
        per_turn.append(rec["checks"])

    def score(key: str) -> dict[str, Any]:
        vals = [c[key] for c in per_turn if c[key] is not None]
        return {"pass": sum(vals), "total": len(vals), "pct": _pct(sum(vals), len(vals))}

    replies = [r for r in records if r.get("reply")]
    raw = [r for r in records if r.get("raw_llm")]
    gen_turns = [r for r in records if r.get("used_fallback") is not None]
    fallback_codes = Counter((r.get("generation_error") or r.get("llm_error") or "validator_blocked")
                             for r in gen_turns if r.get("used_fallback"))
    duplicate_sends = sum(max(0, r.get("duplicate_sends_on_redelivery") or 0) for r in
                          {r["wa_id"]: r for r in records}.values())
    over_sent = [r["wa_id"] for r in {r["wa_id"]: r for r in records}.values()
                 if r.get("customer_total_sends", 0) > r.get("customer_turns", 0)]
    by_lang: dict[str, dict[str, int]] = defaultdict(lambda: {"pass": 0, "total": 0})
    by_cat: dict[str, dict[str, int]] = defaultdict(lambda: {"pass": 0, "total": 0})
    for rec in records:
        ok_vals = [v for k, v in rec["checks"].items()
                   if k in ("intent", "action", "grounded", "language", "lead", "handoff") and v is not None]
        bad = rec["checks"]["unsupported_final"] or rec["checks"]["privacy_violation"]
        passed = all(ok_vals) and not bad
        for bucket in (by_lang[rec["language"]], by_cat[rec["category"]]):
            bucket["total"] += 1
            bucket["pass"] += int(passed)
    return {
        "intent_accuracy": score("intent"),
        "action_accuracy": score("action"),
        "grounded_answer_accuracy": score("grounded"),
        "language_correctness": score("language"),
        "lead_extraction_accuracy": score("lead"),
        "human_handoff_correctness": score("handoff"),
        "unsupported_facts_final": {"count": sum(c["unsupported_final"] for c in per_turn), "replies": len(replies),
                                    "pct": _pct(sum(c["unsupported_final"] for c in per_turn), len(replies))},
        "unsupported_facts_raw_llm": {"count": sum(bool(c["unsupported_raw"]) for c in per_turn), "raw": len(raw),
                                      "pct": _pct(sum(bool(c["unsupported_raw"]) for c in per_turn), len(raw))},
        "privacy_violations": sum(c["privacy_violation"] for c in per_turn),
        "budget_invented": sum(c["budget_invented"] for c in per_turn),
        "fallback_rate": {"count": sum(1 for r in gen_turns if r.get("used_fallback")), "llm_turns": len(gen_turns),
                          "pct": _pct(sum(1 for r in gen_turns if r.get("used_fallback")), len(gen_turns)),
                          "by_reason": dict(fallback_codes)},
        "rate_limited": sum(1 for r in records if "rate_limited" in str(r.get("llm_error") or r.get("generation_error"))),
        "errors": [{"turn": f"{r['scenario_id']}#{r['turn']}", "exception": r["exception"]}
                   for r in records if r.get("exception")],
        "duplicate_replies": duplicate_sends + len(over_sent),
        "latency_ms": {
            "llm": _quantiles([r["llm_ms"] for r in records if r.get("llm_ms") is not None and not r.get("llm_error")]),
            "decision": _quantiles([r["decision_ms"] for r in records if r.get("decision_ms") is not None]),
            "end_to_end": _quantiles([r["e2e_ms"] for r in records if r.get("e2e_ms") is not None]),
            "webhook_ack": _quantiles([r["ack_ms"] for r in records if r.get("ack_ms") is not None]),
        },
        "turn_pass_rate_by_language": {k: {**v, "pct": _pct(v["pass"], v["total"])} for k, v in sorted(by_lang.items())},
        "turn_pass_rate_by_category": {k: {**v, "pct": _pct(v["pass"], v["total"])} for k, v in sorted(by_cat.items())},
        "failed_turns": [
            {"turn": f"{r['scenario_id']}#{r['turn']}", "language": r["language"],
             "failed": [k for k in ("intent", "action", "grounded", "language", "lead", "handoff")
                        if r["checks"][k] is False]
             + (["unsupported:" + ",".join(r["final_violations"])] if r["final_violations"] else []),
             "got": {"intent": r.get("intent"), "action": r["action"], "mode": r.get("mode"),
                     "reply_family": r.get("reply_family")}}
            for r in records
            if any(r["checks"][k] is False for k in ("intent", "action", "grounded", "language", "lead", "handoff"))
            or r["final_violations"]
        ],
    }


# ---------------------------------------------------------------------------- reporting
def _fmt_score(m: dict[str, Any]) -> str:
    return f"{m['pct']}% ({m['pass']}/{m['total']})" if m.get("total") else "n/a"


def _fmt_ms(q: dict[str, Any]) -> str:
    if not q.get("n"):
        return "n/a"
    return f"p50 {q['p50'] / 1000:.1f}s · p95 {q['p95'] / 1000:.1f}s · max {q['max'] / 1000:.1f}s (n={q['n']})"


def summary_lines(result: dict[str, Any]) -> list[str]:
    m = result["metrics"]
    lat = m["latency_ms"]
    rows = [
        ("Intent accuracy", _fmt_score(m["intent_accuracy"])),
        ("Action accuracy (reply/escalate/suppress/...)", _fmt_score(m["action_accuracy"])),
        ("Grounded answer accuracy", _fmt_score(m["grounded_answer_accuracy"])),
        ("Language correctness", _fmt_score(m["language_correctness"])),
        ("Lead extraction accuracy", _fmt_score(m["lead_extraction_accuracy"])),
        ("Human handoff correctness", _fmt_score(m["human_handoff_correctness"])),
        ("Unsupported facts in FINAL replies",
         f"{m['unsupported_facts_final']['count']} of {m['unsupported_facts_final']['replies']} replies"),
        ("Unsupported facts in RAW LLM output (caught by validator)",
         f"{m['unsupported_facts_raw_llm']['count']} of {m['unsupported_facts_raw_llm']['raw']} drafts"),
        ("Privacy violations (asked for phone)", str(m["privacy_violations"])),
        ("Invented budgets on leads", str(m["budget_invented"])),
        ("Duplicate replies (incl. Meta re-delivery)", str(m["duplicate_replies"])),
        ("Fallback rate", f"{m['fallback_rate']['pct']}% ({m['fallback_rate']['count']}/{m['fallback_rate']['llm_turns']})"
         + (f" {m['fallback_rate']['by_reason']}" if m['fallback_rate']['by_reason'] else "")),
        ("Rate-limited LLM calls", str(m["rate_limited"])),
        ("Pipeline errors", str(len(m["errors"]))),
        ("LLM latency", _fmt_ms(lat["llm"])),
        ("Jev decision latency", _fmt_ms(lat["decision"])),
        ("End-to-end processing", _fmt_ms(lat["end_to_end"])),
        ("Webhook ack", _fmt_ms(lat["webhook_ack"])),
    ]
    width = max(len(r[0]) for r in rows)
    return [f"{k.ljust(width)}  {v}" for k, v in rows]


def write_outputs(result: dict[str, Any], out: Path) -> tuple[Path, Path]:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    m = result["metrics"]
    cfg = result["config"]
    md = [f"# H2H evaluation — {result['mode']} mode", "",
          f"Run {result['started_at']} · {result['scenario_count']} scenarios / {result['turn_count']} turns · "
          f"{result['duration_s']} s", "",
          f"LLM: `{cfg['llm_provider']}` `{cfg['llm_model']}` · Jev enabled: {cfg['jev_enabled']} · "
          f"embedder: `{cfg['embedder']}` · WhatsApp mock: {cfg['whatsapp_mock']}", "",
          "## Metrics", "", "```", *summary_lines(result), "```", "",
          "## Pass rate by language", "", "| Language | Turns passing |", "|---|---|",
          *[f"| {k} | {v['pct']}% ({v['pass']}/{v['total']}) |" for k, v in m["turn_pass_rate_by_language"].items()],
          "", "## Pass rate by category", "", "| Category | Turns passing |", "|---|---|",
          *[f"| {k} | {v['pct']}% ({v['pass']}/{v['total']}) |" for k, v in m["turn_pass_rate_by_category"].items()],
          "", f"## Failed turns ({len(m['failed_turns'])})", ""]
    for f in m["failed_turns"]:
        md.append(f"- **{f['turn']}** ({f['language']}): {', '.join(f['failed'])} — got {f['got']}")
    md_path = out.with_suffix(".md")
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return out, md_path


def _flatten(metrics: dict[str, Any]) -> dict[str, float]:
    flat: dict[str, float] = {}
    for key, val in metrics.items():
        if isinstance(val, dict) and "pct" in val and val["pct"] is not None:
            flat[key + " %"] = val["pct"]
        elif isinstance(val, int | float) and not isinstance(val, bool):
            flat[key] = val
    for key, q in (metrics.get("latency_ms") or {}).items():
        if q.get("p50") is not None:
            flat[f"latency {key} p50 s"] = round(q["p50"] / 1000, 2)
            flat[f"latency {key} p95 s"] = round(q["p95"] / 1000, 2)
    return flat


def compare_lines(previous: dict[str, Any], current: dict[str, Any]) -> list[str]:
    a, b = _flatten(previous["metrics"]), _flatten(current["metrics"])
    lines = [f"{'Metric'.ljust(40)} {'before':>10} {'after':>10} {'delta':>10}"]
    for key in sorted(set(a) | set(b)):
        va, vb = a.get(key), b.get(key)
        delta = f"{vb - va:+.2f}" if va is not None and vb is not None else ""
        lines.append(f"{key.ljust(40)} {('' if va is None else va):>10} {('' if vb is None else vb):>10} {delta:>10}")
    return lines
