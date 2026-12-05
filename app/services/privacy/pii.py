"""Central PII masking for everything that leaves the backend (Jev, LLM, embeddings, logs).

Best-effort, pattern-based detection. It is NOT perfect: free-text names without a cue
("my name is ..."), addresses without house/flat markers, numbers written in words or in
Telugu/Devanagari numerals can slip through. See tests/test_pii.py for the documented
false-negative and false-positive cases.

Placeholders are stable, readable tokens so models keep the sentence meaning:
    [PHONE] [EMAIL] [ID_NUMBER] [CARD] [NAME] [ADDRESS]
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.UNICODE)

# 13-19 digit card numbers in groups (validated with Luhn to limit false positives).
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")

# Aadhaar: 12 digits, first digit 2-9, optionally grouped 4-4-4.
_AADHAAR = re.compile(r"(?<!\d)[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d)")

# PAN: 5 letters, 4 digits, 1 letter (case-insensitive, customers type lowercase).
_PAN = re.compile(r"\b[A-Za-z]{5}\d{4}[A-Za-z]\b")

# Indian mobiles: optional +91 / 0091 / 91 / 0 prefix, 10 digits starting 6-9, with spaces,
# hyphens, dots or parentheses anywhere between digit groups.
_IN_MOBILE = re.compile(r"(?<![\w+(])\(?(?:(?:\+|00)?91\)?[\s.\-]*|0)?\(?[6-9](?:[\s.\-()]*\d){9}(?!\d)")
# International / landline: a '+' country code followed by 7-14 more digits with separators,
# or an Indian STD landline (0xx-xxxxxxx).
_INTL = re.compile(r"(?<![\w(])\(?\+\d{1,3}(?:[\s.\-()]*\d){7,14}")
_LANDLINE = re.compile(r"(?<!\d)0\d{2,4}[\s\-]\d{6,8}(?!\d)")

# Names after an explicit cue, in English, romanised Telugu/Hindi and native scripts.
# Loose cues introduce a name for sure, so lowercase names are accepted ("my name is ravi").
_NAME_CUE = re.compile(
    r"(?P<cue>\b(?:my name is|my name's|myself|my self|name is|naa peru|na peru|naa name|"
    r"mera naam|mera name|mera nam)\s*[:\-]?\s+)(?P<name>[A-Za-z][a-zA-Z'.-]{1,30}(?:\s+[A-Za-z][a-zA-Z'.-]{1,30}){0,2})",
    re.IGNORECASE,
)
# Strict cues ("I am", "this is") are often followed by non-names, so require a Capitalised name.
_NAME_CUE_STRICT = re.compile(
    r"(?P<cue>\b(?:[Ii] am|[Ii]'m|[Tt]his is|[Ii]t's|[Mm]ain)\s+)(?P<name>[A-Z][a-zA-Z'.-]{1,30}(?:\s+[A-Z][a-zA-Z'.-]{1,30}){0,2})"
)
_NAME_CUE_NATIVE = re.compile(r"(?P<cue>(?:నా పేరు|నాపేరు|मेरा नाम)\s*)(?P<name>[^\s,.!?।]{2,30})")
# Words that follow "I am" but are not names.
_NOT_NAMES = {
    "interested", "looking", "from", "in", "at", "not", "a", "an", "the", "very", "so", "also", "here",
    "calling", "asking", "planning", "going", "coming", "ready", "fine", "ok", "okay", "good", "happy", "unhappy",
    "bald", "losing", "suffering", "worried", "sorry", "waiting", "available", "free", "busy", "new", "staff",
    "customer", "salon", "owner", "doctor", "patient", "male", "female", "married", "student", "working",
    "hindi", "telugu", "english", "sure", "glad", "thinking", "confused", "still", "just", "done", "back",
    # trailing words in romanised Hindi/Telugu ("mera naam Priya hai", "naa peru Ravi andi")
    "hai", "hoon", "hu", "hun", "andi", "garu", "and", "speaking", "ki", "ka", "ke", "ni", "nu",
    "khammam", "hyderabad", "dilsukhnagar", "regarding", "about", "for", "with", "to", "of", "on",
    "is", "was", "will", "want", "need", "would", "can", "please", "pls", "sir", "madam", "ma'am",
}

# Addresses: house/flat/door/plot markers with their number, or "address is/:" followed by text.
_ADDRESS_MARKER = re.compile(
    r"\b(?:flat|flat no\.?|house no\.?|h\.?\s?no\.?|door no\.?|d\.?\s?no\.?|plot no\.?|plot|apartment|apt\.?|"
    r"room no\.?|block)\s*[:#]?\s*[\w/-]*\d[\w/-]*",
    re.IGNORECASE,
)
_ADDRESS_CUE = re.compile(
    r"(?P<cue>\b(?:my address is|address is|address:|naa address|mera address|mera pata|my address)\s*[:\-]?\s*)"
    r"(?P<addr>[^!?\n]{4,120}?)(?=[.!?](?:\s|$)|\n|$)",
    re.IGNORECASE,
)
_STREET_NUMBER = re.compile(r"(?<!\w)#\s?\d+[\w/-]*,?\s*(?:\d+(?:st|nd|rd|th)\s+(?:cross|main|floor|lane|street))?",
                            re.IGNORECASE)

PLACEHOLDERS = ("[PHONE]", "[EMAIL]", "[ID_NUMBER]", "[CARD]", "[NAME]", "[ADDRESS]")


@dataclass(slots=True)
class MaskResult:
    text: str
    counts: Counter[str] = field(default_factory=Counter)

    @property
    def masked(self) -> bool:
        return bool(self.counts)


def _digits(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


def _luhn_ok(number: str) -> bool:
    total, alt = 0, False
    for ch in reversed(number):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def mask_pii(
    text: str | None,
    *,
    known_names: Iterable[str | None] = (),
    allow_phone_digits: Iterable[str] = (),
) -> MaskResult:
    """Mask PII in `text`.

    known_names: names we already know (e.g. the WhatsApp profile name); every occurrence is
        replaced with [NAME] even without a cue.
    allow_phone_digits: last-10-digit strings that must NOT be masked (the business's own
        verified phone numbers, which appear in assistant turns).
    """
    if not text:
        return MaskResult(text or "")
    counts: Counter[str] = Counter()
    allowed = {d[-10:] for d in allow_phone_digits if d}
    out = text

    def sub(pattern: re.Pattern[str], label: str, value: str, check=None) -> str:  # type: ignore[no-untyped-def]
        def repl(m: re.Match[str]) -> str:
            if check is not None and not check(m.group(0)):
                return m.group(0)
            counts[label] += 1
            return label
        return pattern.sub(repl, value)

    out = sub(_EMAIL, "[EMAIL]", out)
    out = sub(_CARD, "[CARD]", out, lambda s: 13 <= len(_digits(s)) <= 19 and _luhn_ok(_digits(s)))
    out = sub(_AADHAAR, "[ID_NUMBER]", out, lambda s: len(_digits(s)) == 12)
    out = sub(_PAN, "[ID_NUMBER]", out, lambda s: any(c.isalpha() for c in s[:5]) and s[5:9].isdigit())

    def phone_ok(s: str) -> bool:
        digits = _digits(s)
        if digits[-10:] in allowed:
            return False
        return 10 <= len(digits) <= 15
    out = sub(_INTL, "[PHONE]", out, phone_ok)
    out = sub(_IN_MOBILE, "[PHONE]", out, lambda s: phone_ok(s) and _digits(s)[-10] in "6789")
    out = sub(_LANDLINE, "[PHONE]", out, lambda s: _digits(s)[-10:] not in allowed)

    # Known names (profile name): whole-word, case-insensitive, each part of length >= 3.
    for name in known_names:
        for part in {p for p in re.split(r"\s+", (name or "").strip()) if len(p) >= 3}:
            pattern = re.compile(r"(?<!\w)" + re.escape(part) + r"(?!\w)", re.IGNORECASE)
            out, n = pattern.subn("[NAME]", out)
            if n:
                counts["[NAME]"] += n

    def name_repl(m: re.Match[str]) -> str:
        words = m.group("name").split()
        n = 0
        while n < len(words) and words[n].lower().strip(".,") not in _NOT_NAMES:
            n += 1  # name words run until the first non-name word
        if n == 0:
            return m.group(0)
        counts["[NAME]"] += 1
        tail = " ".join(words[n:])
        return m.group("cue") + "[NAME]" + (" " + tail if tail else "")
    out = _NAME_CUE.sub(name_repl, out)
    out = _NAME_CUE_STRICT.sub(name_repl, out)

    def native_name_repl(m: re.Match[str]) -> str:
        counts["[NAME]"] += 1
        return m.group("cue") + "[NAME]"
    out = _NAME_CUE_NATIVE.sub(native_name_repl, out)

    def addr_repl(m: re.Match[str]) -> str:
        counts["[ADDRESS]"] += 1
        return m.group("cue") + "[ADDRESS]"
    out = _ADDRESS_CUE.sub(addr_repl, out)
    out = sub(_ADDRESS_MARKER, "[ADDRESS]", out)
    out = sub(_STREET_NUMBER, "[ADDRESS]", out)
    return MaskResult(out, counts)


def mask_text(text: str | None, **kwargs) -> str:  # type: ignore[no-untyped-def]
    return mask_pii(text, **kwargs).text


def contains_direct_identifier(text: str | None) -> bool:
    """True if phone/email/ID/card patterns remain (used by tests and payload audits)."""
    if not text:
        return False
    return mask_pii(text).counts.keys() & {"[PHONE]", "[EMAIL]", "[ID_NUMBER]", "[CARD]"} != set()
