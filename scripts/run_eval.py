"""Run the H2H evaluation suite through the real pipeline.

    python scripts/run_eval.py --mode mock                 # CI: no network, deterministic
    python scripts/run_eval.py --mode live                 # real Jev + NVIDIA LLM from .env
    python scripts/run_eval.py --mode live --only chemotherapy --concurrency 2
    python scripts/run_eval.py --mode live --compare evals/results/<previous>.json

WhatsApp is ALWAYS the mock client (nothing is sent). A fresh temporary SQLite database is
seeded for every run. Results: evals/results/<timestamp>_<mode>.json and .md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import _bootstrap  # noqa: F401  (sys.path + cwd = backend root)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def _configure_env(mode: str, db_path: Path) -> None:
    common = {
        "APP_ENV": "test" if mode == "mock" else "development",
        "DEBUG": "false",
        "DATABASE_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}",
        "WHATSAPP_MOCK_MODE": "true",
        "META_ACCESS_TOKEN": "",
        "META_PHONE_NUMBER_ID": "",
        "META_APP_SECRET": "eval-app-secret",
        "META_VERIFY_TOKEN": "eval-verify-token",
        "QUEUE_BACKEND": "inline",
        "REDIS_URL": "",
        "AUTO_CREATE_TABLES": "true",
        "RATE_LIMIT_PER_MINUTE": "1000000",
        "CAMPAIGNS_ENABLED": "false",
        "LOG_LEVEL": "ERROR",
    }
    if mode == "mock":
        common.update({"LLM_PROVIDER": "mock", "NVIDIA_API_KEY": "", "GROQ_API_KEY": "", "TYPESAFE_API_KEY": "",
                       "JEV_ENABLED": "false", "EMBEDDING_PROVIDER": "hash", "EMBEDDING_API_KEY": ""})
    os.environ.update(common)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=["mock", "live"], default="mock")
    parser.add_argument("--only", help="comma-separated categories (e.g. pricing,chemotherapy)")
    parser.add_argument("--ids", help="comma-separated scenario ids")
    parser.add_argument("--concurrency", type=int, default=4, help="customers processed in parallel")
    parser.add_argument("--out", type=Path, help="result JSON path (default evals/results/<ts>_<mode>.json)")
    parser.add_argument("--compare", type=Path, help="previous result JSON to compare against")
    parser.add_argument("--no-redeliver", action="store_true", help="skip the duplicate-delivery check")
    args = parser.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="h2h_eval_"))
    _configure_env(args.mode, tmp / "eval.db")

    from fastapi.testclient import TestClient

    from app.core.config import get_settings

    get_settings.cache_clear()
    from app.database.init_db import seed_business, seed_knowledge
    from app.main import app
    from evals.runner import EvalRunner, compare_lines, load_scenarios, summary_lines, write_outputs

    doc = load_scenarios()
    scenarios = doc["scenarios"]
    if args.only:
        wanted = {c.strip() for c in args.only.split(",")}
        scenarios = [s for s in scenarios if s["category"] in wanted]
    if args.ids:
        wanted_ids = {i.strip() for i in args.ids.split(",")}
        scenarios = [s for s in scenarios if s["id"] in wanted_ids]
    if not scenarios:
        print("No scenarios selected.")
        return 2

    with TestClient(app) as client:
        container = app.state.container

        async def seed() -> None:
            async with container.session_factory() as session:
                await seed_business(session)
                await seed_knowledge(session, container.embedder)

        assert client.portal is not None
        client.portal.call(seed)
        print(f"Mode: {args.mode} | LLM: {container.llm.name} {container.llm.model} | Jev: {container.jev.enabled} "
              f"| embedder: {container.embedder.name} | scenarios: {len(scenarios)}")
        result = EvalRunner(client, doc, mode=args.mode, concurrency=args.concurrency,
                            redeliver=not args.no_redeliver).run(scenarios)

    out = args.out or Path("evals/results") / f"{time.strftime('%Y%m%d_%H%M%S')}_{args.mode}.json"
    json_path, md_path = write_outputs(result, out)
    print("\n" + "\n".join(summary_lines(result)))
    failed = result["metrics"]["failed_turns"]
    if failed:
        print(f"\nFailed turns ({len(failed)}):")
        for f in failed[:40]:
            print(f"  {f['turn']:<8} {f['language']:<8} {', '.join(f['failed'])}  got={f['got']}")
    if args.compare:
        previous = json.loads(args.compare.read_text(encoding="utf-8"))
        print("\nComparison vs", args.compare)
        print("\n".join(compare_lines(previous, result)))
    print(f"\nWrote {json_path} and {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
