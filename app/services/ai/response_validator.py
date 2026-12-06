"""Validates LLM replies against verified business facts before anything is sent.

Blocking issues (reply replaced by a safe fallback):
  * a price/amount that is not a verified H2H price
  * a clock time / opening hours when no confirmed hours contain it
  * a phone number that is not a confirmed branch number
  * guarantees / medical-outcome claims
  * system-prompt leakage
  * links to domains other than H2H's websites
Non-blocking fixes: length trimming, emoji limiting.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.constants import Intent
from app.services.business.branch_service import BusinessFacts
from app.services.business.service_catalog import PriceFacts

MAX_REPLY_CHARS = 450  # WhatsApp-style: short, human replies; room for one branch address block
MAX_EMOJIS = 1
ALLOWED_DOMAINS = ("hair2hair.in", "hair2hairstudio.com", "instagram.com")

_PRICE = re.compile(
    r"(₹\s?\d[\d,]*(?:\.\d+)?\s?[kK]?|\b(?:rs\.?|inr|rupees?)\s?\d[\d,]*(?:\.\d+)?\s?[kK]?"
    r"|\b\d[\d,]*(?:\.\d+)?\s?(?:rs\b|rupees?\b|/-|inr\b)|\b\d+(?:\.\d+)?\s?(?:k|thousand|lakh|lakhs)\b"
    r"|రూపాయ|रुपये\s?\d|\d+\s?रुपये)",
    re.I,
)
_TIME = re.compile(r"\b\d{1,2}(?::\d{2})?\s?(?:a\.?m\.?|p\.?m\.?)\b|\b(?:[01]?\d|2[0-3]):[0-5]\d\b", re.I)
_PHONE = re.compile(r"(?:\+?91[\s-]?)?\b[6-9]\d{4}[\s-]?\d{5}\b|\b0\d{2,4}[\s-]?\d{6,8}\b")
_CLAIMS = re.compile(
    r"\b(guarantee[ds]?|100\s?%|permanent(?:ly)? (?:solution|result|regrowth)|regrow(?:th)?|cure[sd]?|"
    r"no side effects|risk[- ]free|works for everyone|undetectable forever)\b",
    re.I,
)
_NEGATED_CLAIM = re.compile(r"\b(cannot|can't|can not|do not|don't|not able to|unable to|no one can|never)\b[^.!?]{0,40}"
                            r"\b(guarantee|promise|cure|regrow)", re.I)
# Offers/discounts are never invented by the assistant (owner-approved offers would be added to
# the knowledge base and this rule relaxed deliberately).
_DISCOUNT = re.compile(
    r"\b(\d{1,2}\s?%\s?(off|discount)|discount(s|ed)?|special offer|offer price|festive offer|cashback|"
    r"buy one get one|bogo|free (wig|patch|extension|service|installation))\b|छूट|డిస్కౌంట్|ఆఫర్",
    re.I,
)
_NEGATED_OFFER = re.compile(r"\b(cannot|can't|can not|not able to|unable to|no|don't|do not|not)\b[^.!?]{0,40}"
                            r"\b(discount|offer)", re.I)
_LEAK = re.compile(r"(system prompt|my instructions|hard rules|BUSINESS FACTS|KNOWLEDGE \(|prompt_version|"
                   r"VERIFIED_OFFICIAL|THIRD_PARTY_REPORTED|UNCONFIRMED\]|as an ai language model)", re.I)
_URL = re.compile(r"(?:https?://|www\.)([^\s/]+)", re.I)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF]")
_DIGITS = re.compile(r"\d")
# Scripts H2H never uses (models sometimes glitch into them, e.g. a Korean syllable inside Telugu).
_FOREIGN_SCRIPT = re.compile(
    "[Ѐ-ӿ؀-ۿ฀-๿ᄀ-ᇿ぀-ヿ㄰-㆏"
    "一-鿿가-힯]"
)
# Privacy: the customer's WhatsApp number is already known; replies must never ask for it.
_ASKS_PHONE = re.compile(
    r"((your|ur|mee|meeru|mi|aapka|aapki|apna|apni|tumhara)\s+(\w+\s+){0,2}(phone|mobile|contact|whatsapp|cell)"
    r"(\s+no\.?|\s+number|\s+num)?\b)|"
    r"((share|send|give|provide|tell|drop|cheppandi|cheppu|ivvandi|pampandi|batao|bataiye|dijiye|bhejiye|bhejo)"
    r"\s+(\w+\s+){0,3}(phone|mobile|contact|whatsapp)\s+(no\.?|number)\b)|"
    r"((phone|mobile|contact)\s+(no\.?|number)\s+(\w+\s+){0,2}(cheppandi|cheppagalara|cheppalava|ivvandi|"
    r"pampandi|batao|bataiye|dijiye|bhejiye|share cheyandi|please|pls))|"
    r"((your|mee|aapka|aapki|apna|apni|tumhara)\s+(no\.?|number)\s+(\w+\s+){0,2}(cheppandi|cheppagalara|ivvandi|"
    r"pampandi|batao|bataiye|dijiye|bhejiye|bhejo|share|send|please|pls|kya hai|enti))|"
    r"(మీ\s*(ఫోన్|మొబైల్|కాంటాక్ట్)?\s*నంబర్)|(आपका\s*(फ़ोन|फोन|मोबाइल)?\s*नंबर)|(अपना\s*(फ़ोन|फोन|मोबाइल)?\s*नंबर)",
    re.I,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?।])\s+|\n+")
# Medical context: never recommend an attachment method as suitable (staff + doctor decide).
_MEDICAL_WORDS = re.compile(r"\b(chemo\w*|cancer|patient|treatment|sensitive scalp|scalp condition)\b|కీమో|कीमो|"
                            r"క్యాన్సర్|कैंसर", re.I)
_METHOD_RECOMMEND = re.compile(
    r"\b(bonding|weaving|clip[- ]?in|adhesive|glue|tape)\b[^.!?।\n]{0,80}\b(suitable|best|safe|recommend\w*|ideal|"
    r"gentle|good option|right option|perfect)\b|\b(suitable|best|safe|recommend\w*|ideal|gentle|good option)\b"
    r"[^.!?।\n]{0,80}\b(bonding|weaving|clip[- ]?in|adhesive|glue|tape)\b", re.I)
_MD_BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)
_MD_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+", re.M)


@dataclass(slots=True)
class ValidationResult:
    ok: bool
    text: str
    issues: list[str] = field(default_factory=list)


def _amount(token: str) -> int | None:
    digits = re.sub(r"[^\d.]", "", token)
    if not digits:
        return None
    try:
        value = float(digits)
    except ValueError:
        return None
    lowered = token.lower()
    if "lakh" in lowered:
        value *= 100_000
    elif "thousand" in lowered or re.search(r"\d\s?k\b", lowered):
        value *= 1000
    return int(value)


def _hour24(token: str) -> int:
    t = token.lower().replace(".", "").replace(" ", "")
    hour = int(re.match(r"\d{1,2}", t).group(0))  # type: ignore[union-attr]
    if t.endswith("pm") and hour < 12:
        hour += 12
    if t.endswith("am") and hour == 12:
        hour = 0
    return hour


def remove_phone_requests(text: str) -> tuple[str, bool]:
    """Drop sentences that ask the customer for a phone/WhatsApp number."""
    parts = [p for p in _SENTENCE_SPLIT.split(text) if p is not None]
    kept = [p for p in parts if not _ASKS_PHONE.search(p)]
    if len(kept) == len(parts):
        return text, False
    return " ".join(p.strip() for p in kept if p.strip()), True


def validate_reply(text: str, facts: BusinessFacts, prices: PriceFacts, *, medical_context: bool = False) -> ValidationResult:
    issues: list[str] = []
    reply = (text or "").strip()
    if not reply:
        return ValidationResult(ok=False, text="", issues=["empty_reply"])

    for match in _PRICE.finditer(reply):
        amount = _amount(match.group(0))
        if amount is None or amount not in prices.verified_amounts:
            issues.append("unverified_price")
            break

    times = _TIME.findall(reply)
    if times:
        allowed = {int(h) for h in re.findall(r"\b(\d{1,2}):\d{2}", " ".join(facts.verified_hours_text))}
        if not allowed or any(_hour24(t) not in allowed for t in times):
            issues.append("unverified_hours")

    for match in _PHONE.finditer(reply):
        digits = "".join(_DIGITS.findall(match.group(0)))[-10:]
        if digits not in facts.verified_phone_digits:
            issues.append("unverified_phone")
            break

    for match in _CLAIMS.finditer(reply):
        window = reply[max(0, match.start() - 60): match.end()]
        if not _NEGATED_CLAIM.search(window):
            issues.append("guarantee_or_medical_claim")
            break

    for match in _DISCOUNT.finditer(reply):
        window = reply[max(0, match.start() - 60): match.end() + 20]
        if not _NEGATED_OFFER.search(window):
            issues.append("unverified_offer")
            break

    if _LEAK.search(reply):
        issues.append("prompt_leak")

    if _FOREIGN_SCRIPT.search(reply):
        issues.append("foreign_script")

    if (medical_context or _MEDICAL_WORDS.search(reply)) and _METHOD_RECOMMEND.search(reply):
        issues.append("medical_method_recommendation")

    reply, removed = remove_phone_requests(reply)
    if removed and not reply:
        issues.append("asks_for_phone_number")

    for domain in _URL.findall(reply):
        host = domain.lower().strip(".,)")
        if not any(host == d or host.endswith("." + d) for d in ALLOWED_DOMAINS):
            issues.append("unapproved_link")
            break

    if issues:
        return ValidationResult(ok=False, text=reply, issues=issues)

    if removed:
        issues.append("phone_request_removed")
    # Non-blocking clean-up. WhatsApp formatting: *bold*, not Markdown **bold** / headings.
    converted = _MD_HEADING.sub("", _MD_BOLD.sub(lambda m: "*" + m.group(1) + "*", reply))
    if converted != reply:
        reply = converted
        issues.append("markdown_converted")
    emojis = _EMOJI.findall(reply)
    if len(emojis) > MAX_EMOJIS:
        count = 0

        def _keep(m: re.Match[str]) -> str:
            nonlocal count
            count += 1
            return m.group(0) if count <= MAX_EMOJIS else ""

        reply = _EMOJI.sub(_keep, reply)
        issues.append("emojis_trimmed")
    short = shorten_for_whatsapp(reply)
    if short != reply:
        reply = short
        issues.append("shortened")
    return ValidationResult(ok=True, text=reply, issues=issues)


_LIST_MARKER = re.compile(r"(?m)^[ \t]*(?:[-*•▪◦]|\d{1,2}[.)])[ \t]+")
_SENTENCES = re.compile(r"[^.!?।]+[.!?।]+[\"')\]]*|[^.!?।]+$")


def _close_list(parts: list[str], items: list[str]) -> None:
    """Flatten list items into one sentence, joined onto an introducing line ending with ':'."""
    sentence = ", ".join(items) + "."
    if parts and parts[-1].endswith(":"):
        parts[-1] = f"{parts[-1]} {sentence}"
    else:
        parts.append(sentence)


def shorten_for_whatsapp(text: str, limit: int = MAX_REPLY_CHARS) -> str:
    """Make a reply read like a WhatsApp message: no list formatting, at most `limit` chars.

    Lists are flattened into sentences; ordinary line breaks (e.g. an address block) are kept. If
    still too long, keep the opening sentences and the closing question (the customer should always
    know what we are asking).
    """
    parts: list[str] = []
    items: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if _LIST_MARKER.match(line):
            items.append(_LIST_MARKER.sub("", line).rstrip(".;,"))
            continue
        if items:  # close a list as one comma-separated sentence
            _close_list(parts, items)
            items = []
        parts.append(line)
    if items:
        _close_list(parts, items)
    flat = re.sub(r" {2,}", " ", "\n".join(parts)).strip()
    if len(flat) <= limit:
        return flat
    sentences = [s.strip() for s in _SENTENCES.findall(flat) if s.strip()]
    if not sentences:
        return flat[:limit].rsplit(" ", 1)[0]
    question = next((s for s in reversed(sentences) if "?" in s), None)
    budget = limit - (len(question) + 1 if question else 0)
    kept: list[str] = []
    for sentence in sentences:
        if sentence == question:
            continue
        if sum(len(k) + 1 for k in kept) + len(sentence) > budget:
            break
        kept.append(sentence)
    if not kept and not question:
        kept = [sentences[0][:limit].rsplit(" ", 1)[0]]
    if question:
        kept.append(question)
    return " ".join(kept)


# --- Safe deterministic messages (used when the LLM is unavailable or a reply is blocked) ---
SAFE_MESSAGES: dict[str, dict[str, str]] = {
    "generic": {
        "te-en": "Namaskaram andi! H2H Hair 2 Hair Studio ki welcome. Hair patch, wig, extensions, emaina kavalante cheppandi, nenu help chestanu.",
        "hi-Latn": "Hair 2 Hair Studio se contact karne ke liye thank you! Aapko kaunsa hair solution chahiye aur kaunsi branch convenient hai (Khammam ya Dilsukhnagar, Hyderabad)? Hamari team help karegi, free consultation bhi available hai.",
        "en": "Thank you for contacting Hair 2 Hair Studio! Could you tell me which hair solution you are "
              "looking for and which branch you prefer (Khammam or Dilsukhnagar, Hyderabad)? Our team will be "
              "happy to help, and we also offer a free consultation.",
        "hi": "Hair 2 Hair Studio से संपर्क करने के लिए धन्यवाद! कृपया बताइए आप किस हेयर सॉल्यूशन के बारे में जानना चाहते हैं "
              "और कौन सी ब्रांच आपके लिए सुविधाजनक है (खम्मम या दिलसुखनगर, हैदराबाद)? हमारी टीम आपकी मदद करेगी, "
              "और हम फ्री कंसल्टेशन भी देते हैं।",
        "te": "Hair 2 Hair Studio ని సంప్రదించినందుకు ధన్యవాదాలు! మీకు ఏ హెయిర్ సొల్యూషన్ కావాలి, ఏ బ్రాంచ్ "
              "(ఖమ్మం లేదా దిల్‌సుఖ్‌నగర్, హైదరాబాద్) మీకు అనుకూలం అని చెప్పగలరా? మా టీమ్ మీకు సహాయం చేస్తుంది, "
              "ఉచిత కన్సల్టేషన్ కూడా అందుబాటులో ఉంది.",
    },
    "price": {
        "te-en": "Mee interest ki thanks andi! Price meeru select chese service and customization meeda depend avutundi, so maa team confirmed quotation share chestundi. Meeku e service kavali, e branch prefer chestaru (Khammam or Dilsukhnagar, Hyderabad)? Free consultation kuda book cheskovachu.",
        "hi-Latn": "Aapke interest ke liye thank you! Price aapki chosen service aur customization par depend karta hai, isliye hamari team confirmed quotation share karegi. Aapko kaunsi service chahiye aur kaunsi branch prefer karenge (Khammam ya Dilsukhnagar, Hyderabad)? Aap free consultation bhi book kar sakte hain.",
        "en": "Thank you for your interest! Pricing depends on the service you choose and the customization "
              "needed, so our team will share a confirmed quotation. Which service are you interested in, and "
              "which branch do you prefer (Khammam or Dilsukhnagar, Hyderabad)? You can also book a free "
              "consultation.",
        "hi": "आपकी रुचि के लिए धन्यवाद! कीमत चुनी गई सर्विस और कस्टमाइज़ेशन पर निर्भर करती है, इसलिए हमारी टीम आपको "
              "कन्फर्म कोटेशन भेजेगी। आप किस सर्विस में रुचि रखते हैं और कौन सी ब्रांच (खम्मम या दिलसुखनगर, हैदराबाद) "
              "पसंद करेंगे? आप फ्री कंसल्टेशन भी बुक कर सकते हैं।",
        "te": "మీ ఆసక్తికి ధన్యవాదాలు! ధర మీరు ఎంచుకునే సర్వీస్ మరియు కస్టమైజేషన్‌పై ఆధారపడి ఉంటుంది, కాబట్టి మా "
              "టీమ్ మీకు ఖచ్చితమైన కొటేషన్ పంపుతుంది. మీకు ఏ సర్వీస్ కావాలి, ఏ బ్రాంచ్ (ఖమ్మం లేదా "
              "దిల్‌సుఖ్‌నగర్, హైదరాబాద్) అనుకూలం? ఉచిత కన్సల్టేషన్ కూడా బుక్ చేసుకోవచ్చు.",
    },
    "hours": {
        "te-en": "Khammam branch 9 AM - 7 PM, anni rojulu open untundi andi. Dilsukhnagar timings kosam +91 81219 99243 ki call cheyandi. Meeru e branch ki vasthunnaru?",
        "hi-Latn": "Khammam branch 9 AM - 7 PM, har din open rehti hai. Dilsukhnagar ki timing ke liye +91 81219 99243 par call kijiye. Aap kaunsi branch aayenge?",
        "en": "Our Khammam branch is open 9 AM - 7 PM, all days. For Dilsukhnagar timings, please call "
              "+91 81219 99243. Which branch are you planning to visit?",
        "hi": "पूछने के लिए धन्यवाद! हमारी टीम आपकी पसंदीदा ब्रांच (खम्मम या दिलसुखनगर, हैदराबाद) का समय कन्फर्म करेगी। "
              "आप किस ब्रांच में आना चाहेंगे?",
        "te": "అడిగినందుకు ధన్యవాదాలు! మీకు నచ్చిన బ్రాంచ్ (ఖమ్మం లేదా దిల్‌సుఖ్‌నగర్, హైదరాబాద్) సమయాలను మా టీమ్ "
              "నిర్ధారిస్తుంది. మీరు ఏ బ్రాంచ్‌కు రావాలనుకుంటున్నారు?",
    },
    "handoff": {
        "te-en": "Cheppinanduku thanks andi. Mee message maa team ki share chesanu, maa team member twaralo ikkade mimmalni contact chestaru.",
        "hi-Latn": "Batane ke liye thank you. Maine aapka message hamari team ko share kar diya hai, hamari team ka member jaldi hi yahin aapse contact karega.",
        "en": "Thank you for letting us know. I have shared your message with our team, and a team member will "
              "get back to you here shortly.",
        "hi": "बताने के लिए धन्यवाद। मैंने आपका संदेश हमारी टीम को भेज दिया है, हमारी टीम का सदस्य जल्द ही यहीं आपसे संपर्क करेगा।",
        "te": "తెలియజేసినందుకు ధన్యవాదాలు. మీ సందేశాన్ని మా టీమ్‌కు పంపించాను, మా టీమ్ సభ్యులు త్వరలో ఇక్కడే మిమ్మల్ని "
              "సంప్రదిస్తారు.",
    },
    "non_text": {
        "te-en": "Thanks andi! Mee message maaku vachindi, maa team check chestundi. Emaina question unte ikkada type cheyandi.",
        "hi-Latn": "Thank you! Aapka message mil gaya hai, hamari team ise check karegi. Koi sawal ho to yahan type kijiye.",
        "en": "Thank you! We have received your message and our team will review it. If you have a question, "
              "please type it here and I'll be glad to help.",
        "hi": "धन्यवाद! हमें आपका संदेश मिल गया है, हमारी टीम इसे देखेगी। कोई सवाल हो तो कृपया यहाँ लिखें।",
        "te": "ధన్యవాదాలు! మీ సందేశం మాకు అందింది, మా టీమ్ దాన్ని చూస్తుంది. ఏదైనా ప్రశ్న ఉంటే ఇక్కడ టైప్ చేయండి.",
    },
    "chemo": {
        "en": "I'm really sorry your family is going through this. Hair 2 Hair Studio offers chemotherapy wigs, and "
              "our team can guide you gently through the options in a free consultation. For any medical questions, "
              "please follow the advice of the doctor. Which branch would suit you better, Khammam or Dilsukhnagar, "
              "Hyderabad?",
        "te-en": "Mee family ki idi kashtamaina samayam ani artham avutundi andi. Hair 2 Hair Studio lo chemotherapy wigs "
                 "unnayi, maa team free consultation lo options anni prema ga explain chestundi. Medical vishayalu "
                 "matram doctor salaha prakaram cheyandi. Meeku e branch convenient, Khammam or Dilsukhnagar, Hyderabad?",
        "te": "మీ కుటుంబానికి ఇది కష్టమైన సమయం అని అర్థం చేసుకుంటున్నాం. Hair 2 Hair Studio లో కీమోథెరపీ విగ్‌లు "
              "అందుబాటులో ఉన్నాయి, ఉచిత కన్సల్టేషన్‌లో మా టీమ్ ఆప్షన్లను జాగ్రత్తగా వివరిస్తుంది. వైద్య విషయాల్లో దయచేసి "
              "డాక్టర్ సలహా పాటించండి. మీకు ఏ బ్రాంచ్ అనుకూలం, ఖమ్మం లేదా దిల్‌సుఖ్‌నగర్, హైదరాబాద్?",
        "hi": "हमें बहुत दुख है कि आपका परिवार इस कठिन समय से गुजर रहा है। Hair 2 Hair Studio में कीमोथेरेपी विग उपलब्ध हैं, "
              "और फ्री कंसल्टेशन में हमारी टीम आपको विकल्प प्यार से समझाएगी। मेडिकल सवालों के लिए कृपया डॉक्टर की सलाह मानें। "
              "आपके लिए कौन सी ब्रांच सुविधाजनक है, खम्मम या दिलसुखनगर, हैदराबाद?",
        "hi-Latn": "Hume bahut dukh hai ki aapka parivaar is mushkil samay se guzar raha hai. Hair 2 Hair Studio mein "
                   "chemotherapy wigs available hain, aur free consultation mein hamari team aapko options pyaar se "
                   "samjhayegi. Medical sawaalon ke liye doctor ki salah maaniye. Kaunsi branch convenient hai, Khammam "
                   "ya Dilsukhnagar, Hyderabad?",
    },
    "medical_handoff": {
        "en": "Thank you for asking, and I'm sorry you're going through this. I can't advise on what is medically "
              "suitable, so I have passed your question to our team; a team member will personally get back to you "
              "here. Please also check with the doctor. A free consultation is available whenever you're ready.",
        "te-en": "Adiginanduku thanks andi, mee paristhiti artham avutundi. Medical ga edi suitable ani nenu cheppalenu, "
                 "so mee question maa team ki pampanu; maa team member personally ikkade reply istaru. Doctor tho kuda "
                 "okasari confirm cheskondi. Free consultation eppudaina available.",
        "te": "అడిగినందుకు ధన్యవాదాలు, మీ పరిస్థితి అర్థమవుతోంది. వైద్యపరంగా ఏది సరైనదో నేను చెప్పలేను, అందుకే మీ "
              "ప్రశ్నను మా టీమ్‌కు పంపాను; మా టీమ్ సభ్యులు ఇక్కడే మీకు స్వయంగా సమాధానం ఇస్తారు. దయచేసి డాక్టర్‌ను కూడా "
              "సంప్రదించండి. ఉచిత కన్సల్టేషన్ ఎప్పుడైనా అందుబాటులో ఉంది.",
        "hi": "पूछने के लिए धन्यवाद, हमें आपकी स्थिति का दुख है। मेडिकल रूप से क्या सही है, यह मैं नहीं बता सकता, इसलिए "
              "आपका सवाल हमारी टीम को भेज दिया है; हमारी टीम का सदस्य यहीं आपसे खुद बात करेगा। कृपया डॉक्टर से भी "
              "सलाह लें। फ्री कंसल्टेशन जब चाहें उपलब्ध है।",
        "hi-Latn": "Poochne ke liye thank you, aapki situation samajh sakte hain. Medical roop se kya suitable hai yeh main "
                   "nahi bata sakta, isliye aapka sawaal hamari team ko bhej diya hai; team member yahin aapse khud baat "
                   "karega. Doctor se bhi salah zaroor lijiye. Free consultation jab chahein available hai.",
    },
    "opt_out": {
        "te-en": "Hair 2 Hair Studio promotional messages nundi meeru unsubscribe ayyaru. Eppudaina maaku message cheyochu; malli subscribe avvadaniki START ani pampandi.",
        "hi-Latn": "Aapko Hair 2 Hair Studio ke promotional messages se unsubscribe kar diya gaya hai. Aap kabhi bhi message kar sakte hain; dobara subscribe karne ke liye START bhejiye.",
        "en": "You have been unsubscribed from Hair 2 Hair Studio promotional messages. You can still message us "
              "any time, and reply START to subscribe again.",
        "hi": "आपको Hair 2 Hair Studio के प्रमोशनल संदेशों से अनसब्सक्राइब कर दिया गया है। आप कभी भी हमें संदेश भेज सकते हैं; "
              "दोबारा सब्सक्राइब करने के लिए START लिखें।",
        "te": "Hair 2 Hair Studio ప్రమోషనల్ సందేశాల నుండి మీరు అన్‌సబ్‌స్క్రైబ్ అయ్యారు. మీరు ఎప్పుడైనా మాకు సందేశం "
              "పంపవచ్చు; మళ్లీ సబ్‌స్క్రైబ్ కావడానికి START అని పంపండి.",
    },
    "opt_in": {
        "te-en": "Thanks andi! Hair 2 Hair Studio updates ki meeru subscribe ayyaru. Eppudaina unsubscribe avvadaniki STOP pampandi.",
        "hi-Latn": "Thank you! Aap Hair 2 Hair Studio updates ke liye subscribe ho gaye hain. Unsubscribe karne ke liye kabhi bhi STOP bhejiye.",
        "en": "Thank you! You are subscribed to updates from Hair 2 Hair Studio. Reply STOP any time to unsubscribe.",
        "hi": "धन्यवाद! आप Hair 2 Hair Studio के अपडेट्स के लिए सब्सक्राइब हो गए हैं। अनसब्सक्राइब करने के लिए कभी भी STOP लिखें।",
        "te": "ధన్యవాదాలు! Hair 2 Hair Studio అప్‌డేట్స్‌కు మీరు సబ్‌స్క్రైబ్ అయ్యారు. అన్‌సబ్‌స్క్రైబ్ కావడానికి ఎప్పుడైనా STOP పంపండి.",
    },
}


_LANGUAGE_ALIASES = {"te-Latn": "te-en"}


def safe_message(kind: str, language: str | None = None) -> str:
    """Deterministic message in the reply language (default: Telugu-English mix)."""
    options = SAFE_MESSAGES.get(kind) or SAFE_MESSAGES["generic"]
    lang = _LANGUAGE_ALIASES.get(language or "te-en", language or "te-en")
    return options.get(lang) or options["te-en"]


LOCATION_INTRO = {
    "en": "Here are our branch details:",
    "te-en": "Maa branch details ivi andi:",
    "te": "మా బ్రాంచ్ వివరాలు ఇవి:",
    "hi": "हमारी ब्रांच की जानकारी:",
    "hi-Latn": "Hamari branch details yeh hain:",
}
LOCATION_OUTRO = {
    "en": "Please give us a quick call before you come. Consultation is free.",
    "te-en": "Vachhe mundu okasari call chesthe better andi. Consultation free.",
    "te": "రావడానికి ముందు ఒకసారి కాల్ చేయండి. కన్సల్టేషన్ ఉచితం.",
    "hi": "आने से पहले एक बार कॉल कर लीजिए। कंसल्टेशन फ्री है।",
    "hi-Latn": "Aane se pehle ek baar call kar lijiye. Consultation free hai.",
}


BRANCH_ALIASES = {
    "khammam": ("khammam", "kmm", "ఖమ్మం", "खम्मम"),
    "dilsukhnagar": ("dilsukhnagar", "dilshuknagar", "dsnr", "hyderabad", "hyd", "దిల్‌సుఖ్‌నగర్", "దిల్సుఖ్‌నగర్",
                     "హైదరాబాద్", "दिलसुखनगर", "हैदराबाद"),
}
NO_PHONE_NOTE = {
    "en": "You can message us here any time and our team will help.",
    "te-en": "Emaina doubt unte ikkade message cheyandi, maa team help chestundi.",
    "te": "ఈ బ్రాంచ్ ఫోన్ నంబర్ ఇంకా నిర్ధారించలేదు; మా టీమ్ ఇక్కడే వివరాలు పంపుతుంది.",
    "hi": "इस ब्रांच का फ़ोन नंबर अभी कन्फर्म नहीं है; हमारी टीम यहीं संपर्क जानकारी भेजेगी।",
    "hi-Latn": "Is branch ka phone number abhi confirm nahi hai; hamari team yahin contact details bhejegi.",
}


def location_fallback(language: str | None, branch_summaries: list[str], customer_text: str | None = None) -> str:
    """Deterministic location answer from verified/listed branch data (no LLM needed).

    If the customer names a branch, only that branch is described, so one branch's phone number is
    never offered for another branch.
    """
    lowered = (customer_text or "").lower()
    asked = [key for key, aliases in BRANCH_ALIASES.items() if any(a in lowered for a in aliases)]
    if asked:
        chosen = [s for s in branch_summaries if any(k in s.lower() for k in asked)]
        branch_summaries = chosen or branch_summaries
    lang = _LANGUAGE_ALIASES.get(language or "te-en", language or "te-en")
    if len(branch_summaries) == 1 and "phone:" not in branch_summaries[0].lower():
        branch_summaries = [branch_summaries[0] + ". " + NO_PHONE_NOTE.get(lang, NO_PHONE_NOTE["te-en"])]
    intro = LOCATION_INTRO.get(lang, LOCATION_INTRO["te-en"])
    outro = LOCATION_OUTRO.get(lang, LOCATION_OUTRO["te-en"])
    return intro + "\n\n" + "\n\n".join(branch_summaries) + "\n\n" + outro


def fallback_kind_for_intent(intent: Intent) -> str:
    if intent == Intent.PRICE_ENQUIRY:
        return "price"
    if intent == Intent.BUSINESS_HOURS_ENQUIRY:
        return "hours"
    if intent in (Intent.HUMAN_REQUEST, Intent.COMPLAINT, Intent.REFUND_OR_PAYMENT):
        return "handoff"
    if intent == Intent.CHEMOTHERAPY_WIG_ENQUIRY:
        return "chemo"
    return "generic"
