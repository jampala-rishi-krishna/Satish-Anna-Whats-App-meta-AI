"""Language detection and reply-language policy.

Policy (H2H):
  * Mirror the language of the customer's latest message:
      Telugu script            -> "te"       reply in Telugu script
      Romanised Telugu         -> "te-Latn"  reply in Telugu-English mix (Tenglish, English letters)
      Hindi (Devanagari)       -> "hi"       reply in Hindi
      Romanised Hindi          -> "hi-Latn"  reply in Hinglish
      English                  -> "en"       reply in English
  * Business-initiated messages (follow-ups, campaigns) and ambiguous first messages
    (e.g. just "hi" / "ok") default to the Telugu-English mix: DEFAULT_LANGUAGE = "te-en".
"""

from __future__ import annotations

import re

DEFAULT_LANGUAGE = "te-en"

_TELUGU = re.compile(r"[ఀ-౿]")
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_WORD = re.compile(r"[a-z]+")

_HINGLISH = {
    "kya", "hai", "hain", "kitna", "kitne", "chahiye", "mujhe", "mera", "meri", "aap", "kaise",
    "kahan", "kab", "nahi", "haan", "bhai", "baal", "batao", "bataiye", "karna", "hoga",
    "kaha", "kitni", "milega", "kar", "sakte", "kripya", "dijiye", "hum", "mein", "ko",
}
_TENGLISH = {
    "enti", "ela", "undi", "unnayi", "kavali", "kaavali", "cheppandi", "cheppu", "meeru", "nenu", "naku",
    "naaku", "ekkada", "entha", "emiti", "andi", "garu", "cheyyali", "jutte", "jutu", "juttu", "ledu",
    "avunu", "chestara", "untundi", "vastanu", "raavali", "ivvandi", "kosam", "baagundi", "chesthara",
    "cheyandi", "unda", "undha", "lo", "ki", "gurinchi", "inka", "ippudu", "repu", "eppudu",
    "pampandi", "pampu", "pampinchandi", "medheggara", "meedaggara", "daggara", "elanti", "ela",
    "unnaye", "unnaya", "unnara", "emaina", "edaina", "evaru", "enduku", "entha", "enthaki",
    "vastara", "ravachu", "raavachha", "cheppara", "chepthara", "kaavala", "kavala", "kaadu", "ledha",
    "mee", "maa", "baaga", "pettali", "pettandi", "vundi", "vunnayi", "ekada",
    "chupinchandi", "telusa", "teliyadu", "sare", "sari",
}
_AMBIGUOUS = {"hi", "hii", "hello", "hey", "ok", "okay", "yes", "no", "thanks", "thank", "you", "k", "hmm",
              "good", "morning", "evening", "sir", "madam", "namaste", "namaskaram"}

LANGUAGE_NAMES = {
    "en": "English",
    "hi": "Hindi (Devanagari script)",
    "hi-Latn": "Hinglish: Hindi written in English letters, mixed with common English words, like the customer",
    "te": "Telugu (Telugu script)",
    "te-Latn": "Telugu-English mix (Tenglish): Telugu written in English letters with common English words, "
    "like the customer",
    "te-en": "Telugu-English mix (Tenglish): friendly Telugu written in English letters, mixed with common "
    "English words (e.g. 'Mee hair patch kosam free consultation book cheyyamantara?')",
}


def detect_language(text: str | None, previous: str | None = None) -> str:
    """Language of this message; ambiguous short messages keep `previous` (or the default)."""
    fallback = previous or DEFAULT_LANGUAGE
    if not text:
        return fallback
    if len(_TELUGU.findall(text)) >= 2:
        return "te"
    if len(_DEVANAGARI.findall(text)) >= 2:
        return "hi"
    words = _WORD.findall(text.lower())
    if not words:
        return fallback
    vocab = set(words)
    te_hits, hi_hits = len(vocab & _TENGLISH), len(vocab & _HINGLISH)
    if te_hits and te_hits >= hi_hits:
        return "te-Latn"
    if hi_hits:
        return "hi-Latn"
    if vocab <= _AMBIGUOUS or len(words) < 3:
        return fallback
    return "en"


def reply_language_name(code: str | None) -> str:
    return LANGUAGE_NAMES.get(code or DEFAULT_LANGUAGE, LANGUAGE_NAMES[DEFAULT_LANGUAGE])
