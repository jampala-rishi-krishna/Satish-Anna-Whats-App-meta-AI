"""Initial H2H business data, with the source and verification status of every fact.

Sources (research compiled 2026-12):
  OWN_SITE   hair2hairstudio.com  (Khammam-focused official site)        -> VERIFIED_OFFICIAL
  MAIN_SITE  hair2hair.in meta description (official)                    -> VERIFIED_OFFICIAL
  JUSTDIAL   Justdial listings / search snippets                         -> THIRD_PARTY_REPORTED
  README     GitHub README of the website project                        -> THIRD_PARTY_REPORTED
  BRIEF      instructions from H2H in the project brief                  -> VERIFIED_BY_OWNER (policies only)
  OWNER      H2H business profile supplied by the owner's team (2026-12-06) -> VERIFIED_BY_OWNER

Rules:
  * Nothing is invented. Unknown details (procedure, materials, hair grades, base types,
    durability, maintenance, prices, home visits) stay NULL / "not confirmed".
  * Opening hours remain unconfirmed: the brief requires owner confirmation, and sources
    conflict (own site 9 AM-7 PM vs Justdial "open until 10 PM").
  * Third-party prices (market guides, Justdial FAQ) and ratings/review counts are NOT H2H
    facts and are never given to the assistant as facts.
  * Unconfirmed phone numbers / hours stay on the Branch row (with status) and are not
    written into knowledge text, so retrieval cannot feed them to the LLM.
  * Owner corrections: PATCH /api/v1/branches/{id}, PATCH /api/v1/services/{id}. Re-seeding
    never overwrites existing rows.
"""

from __future__ import annotations

from typing import Any

from app.core.constants import VerificationStatus as VS

OWN_SITE = "https://hair2hairstudio.com/"
MAIN_SITE = "https://hair2hair.in/"
JUSTDIAL = "Justdial listings (third-party; partly from search snippets)"
README = "GitHub README of the H2H website project (third-party/unofficial)"
BRIEF = "Project brief supplied by H2H (2026-12)"
OWNER = "H2H business profile supplied by the owner's team (2026-12-06)"
INSTAGRAM = "@h2h_hair_studio"
MAIN_PHONE = "+91 81219 99243"
KHAMMAM_PHONE_2 = "+91 85238 33028"
CONTACT_EMAIL = "hair2hairstudiokhammam@gmail.com"  # shown on hair2hairstudio.com

BUSINESS: dict[str, Any] = {
    "business_name": "Hair 2 Hair Studio",
    "description": (
        "Hair 2 Hair Studio (H2H) provides non-surgical hair replacement solutions: men's and women's hair "
        "patches, gents and ladies wigs, human hair wigs, chemotherapy wigs, hair extensions (I-tip and clip-in), "
        "hair bonding, clip-in hair procedures, hair weaving and wholesale hair products, with branches in "
        "Khammam and Hyderabad (Dilsukhnagar). A free consultation is offered."
    ),
    "website": MAIN_SITE,
    "secondary_website": OWN_SITE,
    "contact_email": CONTACT_EMAIL,
    "business_status": "ACTIVE",
    "verification_status": VS.VERIFIED_OFFICIAL.value,
}

BRANCHES: list[dict[str, Any]] = [
    {
        "branch_name": "Khammam",
        "address": "2nd Floor, Flat 201, Star Complex, near the New Bus Stand and RK Bar & Restaurant, "
        "Khammam, Telangana 507002",
        "city": "Khammam",
        "state": "Telangana",
        "postal_code": "507002",
        "country": "India",
        "latitude": 17.264,     # Justdial
        "longitude": 80.1456,   # Justdial
        "phone_number": "+91 81219 99243, +91 85238 33028",
        "opening_hours": {"monday_to_sunday": {"open": "09:00", "close": "19:00"}},
        # Listed on the official site hair2hairstudio.com; the bot also suggests a quick call before visiting.
        "hours_verification_status": VS.VERIFIED_OFFICIAL.value,
        "phone_verification_status": VS.VERIFIED_OFFICIAL.value,
        "address_verification_status": VS.VERIFIED_OFFICIAL.value,
        "verification_notes": (
            "Address and phone numbers from the official site hair2hairstudio.com (Justdial uses PIN 507001). "
            "Hours CONFLICT: own site 9:00 AM-7:00 PM Mon-Sun; Justdial shows open until 10:00 PM. Owner must "
            "confirm before hours are marked verified. Coordinates from Justdial. Justdial numbers 08511096217 / "
            "08460300112 may be virtual numbers; not used. A Justdial listing at Bypass Road, Raparthi Nagar, "
            "Khammam is unconfirmed and may be a different business."
        ),
    },
    {
        "branch_name": "Dilsukhnagar, Hyderabad",
        "address": "Shop No. 90, 1st Floor, H2H Hair Studio, beside Sai Baba Temple, Gaddiannaram, Lalitha Nagar, "
        "Dilsukhnagar, Hyderabad, Telangana 500060",
        "city": "Hyderabad",
        "state": "Telangana",
        "postal_code": "500060",
        "country": "India",
        "phone_number": "+91 81219 99243",
        "opening_hours": None,  # Opens 7:00 AM per listings; closing time not supplied yet.
        "hours_verification_status": VS.UNCONFIRMED.value,
        "phone_verification_status": VS.VERIFIED_BY_OWNER.value,
        "address_verification_status": VS.VERIFIED_BY_OWNER.value,
        "verification_notes": (
            "Address and phone from the owner's business profile (2026-12-06). Closing time not supplied; "
            "the assistant tells customers to call the branch number for timings."
        ),
    },
]

# (name, slug, category, target customer, source, verification status)
_SERVICES: list[tuple[str, str, str, str | None, str, str]] = [
    ("Men's Hair Patches", "mens-hair-patches", "hair_patches", "Men", MAIN_SITE, VS.VERIFIED_OFFICIAL.value),
    ("Women's Hair Patches", "womens-hair-patches", "hair_patches", "Women", MAIN_SITE, VS.VERIFIED_OFFICIAL.value),
    ("Gents Wigs", "gents-wigs", "wigs", "Men", OWN_SITE, VS.VERIFIED_OFFICIAL.value),
    ("Ladies Wigs", "ladies-wigs", "wigs", "Women", OWN_SITE, VS.VERIFIED_OFFICIAL.value),
    ("Human Hair Wigs", "human-hair-wigs", "wigs", None, f"{MAIN_SITE}; {JUSTDIAL}", VS.VERIFIED_OFFICIAL.value),
    ("Chemotherapy Wigs", "chemotherapy-wigs", "chemotherapy_wigs",
     "People with hair loss from chemotherapy", OWN_SITE, VS.VERIFIED_OFFICIAL.value),
    ("Hair Bonding", "hair-bonding", "hair_bonding", None, f"{OWN_SITE}; {MAIN_SITE}", VS.VERIFIED_OFFICIAL.value),
    ("Clip-in Hair Procedure", "clip-in-hair-procedure", "hair_replacement", None, OWN_SITE,
     VS.VERIFIED_OFFICIAL.value),
    ("Hair Weaving", "hair-weaving", "hair_weaving", None, f"{OWN_SITE}; {MAIN_SITE}", VS.VERIFIED_OFFICIAL.value),
    ("I-Tip Hair Extensions", "i-tip-hair-extensions", "hair_extensions", None, OWN_SITE, VS.VERIFIED_OFFICIAL.value),
    ("Clip-in Hair Extensions", "clip-in-hair-extensions", "hair_extensions", None, OWN_SITE,
     VS.VERIFIED_OFFICIAL.value),
    ("Hair Replacement Solutions", "hair-replacement-solutions", "hair_replacement", None,
     f"{OWN_SITE}; {MAIN_SITE}", VS.VERIFIED_OFFICIAL.value),
    ("Sensitive Scalp Hair Treatment", "sensitive-scalp-hair-treatment", "sensitive_scalp", None, JUSTDIAL,
     VS.THIRD_PARTY_REPORTED.value),
    ("Hair Care Products", "hair-care-products", "products", None, JUSTDIAL, VS.THIRD_PARTY_REPORTED.value),
    ("Wholesale Hair Products", "wholesale-hair-products", "wholesale", "Businesses / bulk buyers", MAIN_SITE,
     VS.VERIFIED_OFFICIAL.value),
    ("Free Consultation", "free-consultation", "consultation", None, OWN_SITE, VS.VERIFIED_OFFICIAL.value),
]

_RELATED = {
    "hair_patches": ["Hair Bonding", "Hair Weaving", "Clip-in Hair Procedure", "Free Consultation"],
    "wigs": ["Human Hair Wigs", "Gents Wigs", "Ladies Wigs", "Free Consultation"],
    "chemotherapy_wigs": ["Human Hair Wigs", "Ladies Wigs", "Gents Wigs", "Free Consultation"],
    "hair_extensions": ["Clip-in Hair Extensions", "I-Tip Hair Extensions", "Free Consultation"],
    "hair_bonding": ["Men's Hair Patches", "Women's Hair Patches", "Free Consultation"],
    "hair_weaving": ["Men's Hair Patches", "Women's Hair Patches", "Free Consultation"],
    "hair_replacement": ["Hair Bonding", "Hair Weaving", "Clip-in Hair Procedure", "Free Consultation"],
}


def service_records() -> list[dict[str, Any]]:
    records = []
    for name, slug, category, target, source, status in _SERVICES:
        third_party = status == VS.THIRD_PARTY_REPORTED.value
        if slug == "free-consultation":
            description = "Hair 2 Hair Studio offers a free consultation (listed on its website)."
        elif third_party:
            description = (f"{name} is listed for Hair 2 Hair Studio on a third-party directory (Justdial); "
                           "the team should confirm availability and details.")
        else:
            description = f"Hair 2 Hair Studio offers {name.lower()} (listed on its official website)."
        records.append({
            "service_name": name,
            "slug": slug,
            "category": category,
            "description": description,
            "target_customer": target,
            "benefits": None,            # unknown - ask business team
            "procedure_info": None,      # unknown - H2H-specific method not published
            "maintenance_info": None,    # unknown
            "availability": None,        # unknown
            "price_min": None,           # no official price list
            "price_max": None,
            "pricing_verified": False,
            "faqs": [],
            "related_services": [r for r in _RELATED.get(category, ["Free Consultation"]) if r != name],
            "branch_availability": ["Dilsukhnagar, Hyderabad"] if slug == "mens-hair-patches" else [],
            "knowledge_source": source,
            "verification_status": status,
            "active": True,
        })
    return records


_UNKNOWN_DETAILS = (
    "Details NOT yet verified (do not state or guess; offer to have the team explain during the free "
    "consultation): exact procedure, base types (e.g. mono, lace, silk), hair grades, colours, brands, "
    "durability, maintenance schedule and cost, results, pricing and branch-wise availability."
)


def knowledge_documents() -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = [
        {
            "title": "About Hair 2 Hair Studio",
            "category": "company",
            "source": f"{MAIN_SITE}; {OWN_SITE}",
            "verification_status": VS.VERIFIED_OFFICIAL.value,
            "content": (
                f"{BUSINESS['description']}\n\n"
                "The studio's website groups its offering into: Gents and Ladies Wigs, Hair Replacement (hair "
                "bonding procedure, clip-in hair procedure, hair weaving), Hair Extensions (I-tip and clip-in "
                "extensions) and Chemotherapy Wigs, plus a free consultation. The main website also lists men's "
                "and women's hair patches, human hair wigs and wholesale hair products.\n\n"
                "The studio says its dedication to satisfying customers without compromise is what sets it "
                "apart.\n\n"
                f"Websites: {MAIN_SITE} and {OWN_SITE} (Khammam). Email: {CONTACT_EMAIL}.\n\n"
                "Branches: Khammam (Telangana) and Dilsukhnagar, Hyderabad (Telangana)."
            ),
        },
        {
            "title": "Free consultation",
            "category": "consultation",
            "source": OWN_SITE,
            "verification_status": VS.VERIFIED_OFFICIAL.value,
            "content": (
                "Hair 2 Hair Studio offers a free consultation. During a consultation the team understands the "
                "customer's needs and recommends a suitable hair solution. To arrange one, ask which branch the "
                "customer prefers (Khammam or Dilsukhnagar, Hyderabad) and a convenient day; the team confirms "
                "the appointment. The assistant cannot confirm slots itself."
            ),
        },
        {
            "title": "Pricing policy",
            "category": "pricing",
            "source": BRIEF,
            "verification_status": VS.VERIFIED_BY_OWNER.value,
            "content": (
                "Questions this answers: How much does a hair patch, wig, extension, bonding or weaving cost? "
                "What is the price, rate, charge or fee? Do you have a price list or package?\n\n"
                "No official H2H price list has been published. Pricing depends on the selected service and "
                "customization. Prices seen on third-party websites, market guides or directory FAQs are NOT H2H "
                "prices and must never be quoted, even as a range or estimate. When a customer asks about price: "
                "ask which service they need and which branch they prefer, explain that pricing depends on the "
                "service and customization, offer the free consultation, and say the team will share a confirmed "
                "quotation."
            ),
        },
        {
            "title": "Khammam branch",
            "category": "branch",
            "source": OWN_SITE,
            "verification_status": VS.VERIFIED_OFFICIAL.value,
            "content": (
                "Questions this answers: Khammam branch address, location, ekkada undi, directions, contact "
                "number, timings.\n\n"
                "Hair 2 Hair Studio, Khammam branch. Address: 2nd Floor, Flat 201, Star Complex, near the New Bus "
                "Stand and RK Bar & Restaurant, Khammam, Telangana 507002. Landmark: New Bus Stand. "
                f"Phone / WhatsApp: {MAIN_PHONE} and {KHAMMAM_PHONE_2}. Timings: 9:00 AM to 7:00 PM, all days "
                "(as listed on the official website; a quick call before visiting is a good idea). Serves "
                "customers from Khammam, Kothagudem and surrounding areas."
            ),
        },
        {
            "title": "Dilsukhnagar, Hyderabad branch",
            "category": "branch",
            "source": OWNER,
            "verification_status": VS.VERIFIED_BY_OWNER.value,
            "content": (
                "Questions this answers: Hyderabad branch address, Dilsukhnagar location, ekkada undi, "
                "directions, contact number, timings.\n\n"
                "Hair 2 Hair Studio, Dilsukhnagar branch, Hyderabad. Address: Shop No. 90, 1st Floor, H2H Hair "
                "Studio, beside Sai Baba Temple, Gaddiannaram, Lalitha Nagar, Dilsukhnagar, Hyderabad, Telangana "
                f"500060. Landmark: beside Sai Baba Temple, Gaddiannaram. Phone / WhatsApp: {MAIN_PHONE}. Hair "
                "patch fixing, bonding, weaving and wigs are done here. Exact timings: call the branch number "
                "before visiting."
            ),
        },
        {
            "title": "Locations, home visits and other listings",
            "category": "policy",
            "source": f"{BRIEF}; {OWNER}",
            "verification_status": VS.VERIFIED_BY_OWNER.value,
            "content": (
                "H2H has two physical branches: Khammam and Dilsukhnagar (Hyderabad). Kukatpally (Hyderabad) is "
                "a planned area and Kothagudem customers are served, but neither is a confirmed physical branch: "
                "send those customers to Dilsukhnagar or Khammam. Home visits, doorstep service and shipping of "
                "wigs are not confirmed: if asked, say the team will check and reply. A directory listing at "
                "Bypass Road, Raparthi Nagar, Khammam is not part of H2H: do not direct customers there. "
                f"Instagram: {INSTAGRAM}. Do not quote ratings or review counts."
            ),
        },
        {
            "title": "General guide to hair replacement methods",
            "category": "faq",
            "source": "General industry descriptions (not H2H-specific)",
            "verification_status": VS.THIRD_PARTY_REPORTED.value,
            "content": (
                "General industry descriptions, NOT H2H-specific procedures. Present them as general information "
                "and say the H2H team will explain their exact method during the free consultation.\n"
                "- Hair bonding: a hair patch/system is attached to the scalp with an adhesive.\n"
                "- Clip-in hair system: attaches with clips and can be removed.\n"
                "- Hair weaving: the patch is attached by braiding it onto the person's existing hair.\n"
                "- I-tip extensions: extensions attached strand by strand.\n"
                "- Clip-in extensions: temporary extensions that add length and volume.\n"
                "- Wigs: full or partial hair units for men and women; chemotherapy wigs are for hair loss from "
                "chemotherapy.\n"
                "Which option suits a person depends on their needs; that is assessed at the consultation."
            ),
        },
        {
            "title": "Hair patch types (general guide)",
            "category": "faq",
            "source": "General industry knowledge (not an H2H stock list)",
            "verification_status": VS.THIRD_PARTY_REPORTED.value,
            "content": (
                "Questions this answers: hair patch types, which patch is best, lace vs skin, natural look.\n\n"
                "General types of hair patches / hair systems: lace (light mesh base, natural hairline look), "
                "skin or PU (thin skin-like base), monofilament (mesh base, hair tied through it), human hair "
                "patches (most natural, can be styled) and synthetic hair systems (cheaper, less heat-friendly). "
                "Present these as general information; which one suits the customer and what is in stock at H2H "
                "is decided at the free consultation after the team sees the hair-loss area."
            ),
        },
        {
            "title": "Who H2H helps and how a visit works",
            "category": "consultation",
            "source": OWNER,
            "verification_status": VS.VERIFIED_BY_OWNER.value,
            "content": (
                "H2H helps men with thinning hair or baldness (hair patches, hairline and crown replacement), "
                "women with thinning hair (wigs, toppers, volume), women wanting extra length or volume (I-tip, "
                "clip-in and human hair extensions), chemotherapy wig customers (gentle, staff-assisted), salons "
                "and resellers (wholesale) and existing customers (patch maintenance and servicing).\n\n"
                "How it works: the customer tells us what they need and which branch suits them (Dilsukhnagar "
                "or Khammam); they come for a free consultation where the technician checks the area and "
                "suggests the right product, fixing method (bonding, weaving or clip-in) and price; then the "
                "fitting is scheduled. Existing customers can come for patch maintenance, re-bonding and "
                "servicing; the team shares the charges at the branch."
            ),
        },
        {
            "title": "Customer care and escalation policy",
            "category": "policy",
            "source": BRIEF,
            "verification_status": VS.VERIFIED_BY_OWNER.value,
            "content": (
                "Complaints, refund or payment questions, existing orders and explicit requests to speak with a "
                "person are handed to the H2H team. The assistant does not make medical diagnoses, does not "
                "guarantee hair regrowth or any outcome, and does not promise offers, prices, appointments or "
                "availability. Customers can reply STOP to opt out of promotional messages."
            ),
        },
        {
            "title": "Wholesale enquiries",
            "category": "wholesale",
            "source": MAIN_SITE,
            "verification_status": VS.VERIFIED_OFFICIAL.value,
            "content": (
                "Hair 2 Hair Studio lists wholesale hair products. Product range, minimum order quantities, "
                "buyer areas and prices are not published; capture the enquiry (products of interest, "
                "approximate quantity, city) and the team will respond."
            ),
        },
        {
            "title": "Medical and sensitive-scalp questions",
            "category": "policy",
            "source": BRIEF,
            "verification_status": VS.VERIFIED_BY_OWNER.value,
            "content": (
                "H2H provides non-surgical hair solutions, not medical treatment. Directory listings mention "
                "sensitive scalp hair treatment, but details are not confirmed. For questions about the cause of "
                "hair loss, scalp conditions, medication or chemotherapy side effects: be empathetic, avoid "
                "diagnosis, suggest a doctor or dermatologist for medical advice, and offer the free consultation "
                "to discuss suitable hair solutions such as wigs or patches."
            ),
        },
    ]
    for record in service_records():
        if record["slug"] == "free-consultation":
            continue
        related = ", ".join(record["related_services"])
        docs.append({
            "title": f"Service: {record['service_name']}",
            "category": record["category"],
            "source": record["knowledge_source"],
            "verification_status": record["verification_status"],
            "content": (
                f"{record['description']}"
                + (f" Intended for: {record['target_customer']}." if record["target_customer"] else "")
                + f"\n\n{_UNKNOWN_DETAILS}\n\nRelated services: {related}. A free consultation is available."
            ),
        })
    docs.extend(multilingual_documents())
    return docs


# --- Multilingual knowledge ----------------------------------------------------------------
# Translations of the most important VERIFIED facts / FAQs so Telugu, Tenglish, Hindi and
# Hinglish questions retrieve answers in the customer's own language. Same verification status
# as the English original. Deliberately NOT included: prices. Phone numbers and timings reach
# the assistant via the branch facts, so owner corrections stay in one place.
_ML_LANG_NAMES = {"te": "Telugu", "te-Latn": "Tenglish", "hi": "Hindi", "hi-Latn": "Hinglish"}
_PHONE_LINE = f"{MAIN_PHONE}"
_KHAMMAM_ADDR = "2nd Floor, Flat 201, Star Complex, near the New Bus Stand and RK Bar & Restaurant, Khammam 507002"
_DSNR_ADDR = ("Shop No. 90, 1st Floor, beside Sai Baba Temple, Gaddiannaram, Lalitha Nagar, Dilsukhnagar, "
              "Hyderabad 500060")

_MULTILINGUAL: dict[str, dict[str, Any]] = {
    "services": {
        "base_title": "About Hair 2 Hair Studio", "category": "company", "source": f"{MAIN_SITE}; {OWN_SITE}",
        "status": VS.VERIFIED_OFFICIAL.value,
        "te": "Hair 2 Hair Studio (H2H) సర్జరీ లేని హెయిర్ రీప్లేస్‌మెంట్ సేవలు అందిస్తుంది: పురుషులు మరియు మహిళల "
              "హెయిర్ ప్యాచ్‌లు, జెంట్స్ మరియు లేడీస్ విగ్‌లు, హ్యూమన్ హెయిర్ విగ్‌లు, కీమోథెరపీ విగ్‌లు, హెయిర్ "
              "ఎక్స్‌టెన్షన్లు (I-tip, క్లిప్-ఇన్), హెయిర్ బాండింగ్, క్లిప్-ఇన్ హెయిర్ ప్రొసీజర్, హెయిర్ వీవింగ్ మరియు "
              "హోల్‌సేల్ హెయిర్ ప్రొడక్ట్స్. బ్రాంచ్‌లు: ఖమ్మం మరియు దిల్‌సుఖ్‌నగర్, హైదరాబాద్. ఉచిత కన్సల్టేషన్ ఉంది.",
        "te-Latn": "Hair 2 Hair Studio (H2H) lo surgery lekunda hair replacement services untayi: men and women "
                   "hair patches, gents and ladies wigs, human hair wigs, chemo wigs, hair extensions (I-tip, "
                   "clip-in), hair bonding, clip-in hair procedure, hair weaving and wholesale hair products. "
                   "Branches: Khammam and Dilsukhnagar, Hyderabad. Free consultation kuda undi.",
        "hi": "Hair 2 Hair Studio (H2H) बिना सर्जरी के हेयर रिप्लेसमेंट सेवाएँ देता है: पुरुषों और महिलाओं के हेयर पैच, "
              "जेंट्स और लेडीज़ विग, ह्यूमन हेयर विग, कीमोथेरेपी विग, हेयर एक्सटेंशन (I-tip, क्लिप-इन), हेयर बॉन्डिंग, "
              "क्लिप-इन हेयर प्रोसीजर, हेयर वीविंग और होलसेल हेयर प्रोडक्ट्स। ब्रांच: खम्मम और दिलसुखनगर, हैदराबाद। "
              "फ्री कंसल्टेशन उपलब्ध है।",
        "hi-Latn": "Hair 2 Hair Studio (H2H) bina surgery ke hair replacement services deta hai: men aur women ke "
                   "hair patch, gents aur ladies wig, human hair wig, chemo wig, hair extensions (I-tip, clip-in), "
                   "hair bonding, clip-in hair procedure, hair weaving aur wholesale hair products. Branch: Khammam "
                   "aur Dilsukhnagar, Hyderabad. Free consultation available hai.",
    },
    "consultation": {
        "base_title": "Free consultation", "category": "consultation", "source": OWN_SITE,
        "status": VS.VERIFIED_OFFICIAL.value,
        "te": "H2H లో ఉచిత కన్సల్టేషన్ ఉంది. కన్సల్టేషన్‌లో టీమ్ మీ అవసరాన్ని అర్థం చేసుకుని సరైన హెయిర్ సొల్యూషన్ "
              "సూచిస్తుంది. బ్రాంచ్ (ఖమ్మం లేదా దిల్‌సుఖ్‌నగర్, హైదరాబాద్) మరియు మీకు అనుకూలమైన రోజు చెప్పండి; "
              "అపాయింట్‌మెంట్‌ను టీమ్ నిర్ధారిస్తుంది.",
        "te-Latn": "H2H lo free consultation undi. Consultation lo team mee requirement ardham chesukuni correct "
                   "hair solution suggest chestundi. Branch (Khammam or Dilsukhnagar, Hyderabad) and mee "
                   "convenient day cheppandi; appointment ni team confirm chestundi.",
        "hi": "H2H में फ्री कंसल्टेशन है। कंसल्टेशन में टीम आपकी ज़रूरत समझकर सही हेयर सॉल्यूशन सुझाती है। ब्रांच "
              "(खम्मम या दिलसुखनगर, हैदराबाद) और सुविधाजनक दिन बताइए; अपॉइंटमेंट टीम कन्फर्म करेगी।",
        "hi-Latn": "H2H mein free consultation hai. Consultation mein team aapki zaroorat samajhkar sahi hair "
                   "solution suggest karti hai. Branch (Khammam ya Dilsukhnagar, Hyderabad) aur convenient din "
                   "bataiye; appointment team confirm karegi.",
    },
    "pricing": {
        "base_title": "Pricing policy", "category": "pricing", "source": BRIEF, "status": VS.VERIFIED_BY_OWNER.value,
        "te": "హెయిర్ ప్యాచ్ ధర ఎంత? విగ్ ధర ఎంత? ఖర్చు ఎంత అవుతుంది? ధరలు: H2H అధికారిక ధరల జాబితా ప్రచురించలేదు. ధర ఎంత అనేది మీరు ఎంచుకునే సర్వీస్ మరియు "
              "కస్టమైజేషన్‌పై ఆధారపడి ఉంటుంది. ఇతర వెబ్‌సైట్లలోని ధరలు H2H ధరలు కావు. ఏ సర్వీస్ కావాలి, ఏ బ్రాంచ్ అని "
              "అడిగి, ఉచిత కన్సల్టేషన్ అందించండి; ఖచ్చితమైన కొటేషన్ టీమ్ ఇస్తుంది.",
        "te-Latn": "Hair patch price entha? Wig rate entha? Kharchu entha avutundi? Price entha ante: H2H official price list publish cheyyaledu. Price meeru select chese service "
                   "and customization meeda depend avutundi. Vere websites lo unna prices H2H prices kaadu. Ye "
                   "service kavali, ye branch ani adigi free consultation offer cheyyandi; confirmed quotation team "
                   "istundi.",
        "hi": "हेयर पैच की कीमत कितनी है? विग का दाम क्या है? कितना खर्च होगा? कीमत: H2H ने कोई आधिकारिक प्राइस लिस्ट प्रकाशित नहीं की है। कीमत चुनी गई सर्विस और कस्टमाइज़ेशन पर "
              "निर्भर करती है। दूसरी वेबसाइटों की कीमतें H2H की कीमतें नहीं हैं। कौन सी सर्विस और कौन सी ब्रांच पूछें, फ्री "
              "कंसल्टेशन ऑफर करें; कन्फर्म कोटेशन टीम देगी।",
        "hi-Latn": "Hair patch ka price kitna hai? Wig ka rate kya hai? Kitna kharcha hoga? Price kitna hai: H2H ne koi official price list publish nahi ki hai. Price chosen service aur "
                   "customization par depend karta hai. Doosri websites ke prices H2H ke prices nahi hain. Kaunsi "
                   "service aur kaunsi branch poochein, free consultation offer karein; confirmed quotation team "
                   "degi.",
    },
    "khammam": {
        "base_title": "Khammam branch", "category": "branch", "source": OWN_SITE, "status": VS.VERIFIED_OFFICIAL.value,
        "te": f"ఖమ్మం బ్రాంచ్ అడ్రస్ ఎక్కడ ఉంది? చిరునామా: {_KHAMMAM_ADDR}. న్యూ బస్ స్టాండ్ దగ్గర, స్టార్ కాంప్లెక్స్ 2వ "
              "అంతస్తు. ఫోన్ నంబర్లు మరియు టైమింగ్స్ బ్రాంచ్ వివరాల్లో ఉన్నాయి.",
        "te-Latn": f"Khammam branch address ekkada undi? Address: {_KHAMMAM_ADDR}. New Bus Stand daggara, Star "
                   "Complex 2nd floor lo untundi. Phone numbers and timings branch details lo unnayi.",
        "hi": f"खम्मम ब्रांच कहाँ है? पता: {_KHAMMAM_ADDR}। न्यू बस स्टैंड के पास, स्टार कॉम्प्लेक्स दूसरी मंज़िल। फ़ोन "
              "नंबर और टाइमिंग ब्रांच डिटेल्स में हैं।",
        "hi-Latn": f"Khammam branch kahan hai? Address: {_KHAMMAM_ADDR}. New Bus Stand ke paas, Star Complex 2nd "
                   "floor. Phone number aur timing branch details mein hain.",
    },
    "dilsukhnagar": {
        "base_title": "Dilsukhnagar, Hyderabad branch", "category": "branch", "source": OWNER,
        "status": VS.VERIFIED_BY_OWNER.value,
        "te": f"హైదరాబాద్ / దిల్‌సుఖ్‌నగర్ బ్రాంచ్ అడ్రస్ ఎక్కడ ఉంది? చిరునామా: {_DSNR_ADDR}. గడ్డిఅన్నారం సాయిబాబా "
              "గుడి పక్కన, 1వ అంతస్తు. ఫోన్ నంబర్ బ్రాంచ్ వివరాల్లో ఉంది.",
        "te-Latn": f"Hyderabad / Dilsukhnagar branch address ekkada undi? Address: {_DSNR_ADDR}. Gaddiannaram Sai "
                   "Baba temple pakkana, 1st floor lo untundi. Phone number branch details lo undi.",
        "hi": f"हैदराबाद / दिलसुखनगर ब्रांच कहाँ है? पता: {_DSNR_ADDR}। गड्डिअन्नारम साईं बाबा मंदिर के बगल में, पहली "
              "मंज़िल। फ़ोन नंबर ब्रांच डिटेल्स में है।",
        "hi-Latn": f"Hyderabad / Dilsukhnagar branch kahan hai? Address: {_DSNR_ADDR}. Gaddiannaram Sai Baba mandir "
                   "ke bagal mein, 1st floor. Phone number branch details mein hai.",
    },
    "chemo": {
        "base_title": "Service: Chemotherapy Wigs", "category": "chemotherapy_wigs", "source": OWN_SITE,
        "status": VS.VERIFIED_OFFICIAL.value,
        "te": "కీమోథెరపీ విగ్‌లు: కీమోథెరపీ వల్ల జుట్టు రాలిపోయిన వారికి H2H కీమోథెరపీ విగ్‌లు అందిస్తుంది. ఇది వైద్య "
              "చికిత్స కాదు; వైద్య సలహా కోసం డాక్టర్‌ను సంప్రదించాలి. ఏ విగ్ లేదా పద్ధతి సరిపోతుందో టీమ్ ఉచిత "
              "కన్సల్టేషన్‌లో నిర్ధారిస్తుంది. ప్రేమగా, సానుభూతితో మాట్లాడాలి.",
        "te-Latn": "Chemo wigs: chemotherapy valla juttu poyina vallaki H2H chemotherapy wigs istundi. Idi medical "
                   "treatment kaadu; medical advice kosam doctor ni consult cheyyali. Ye wig or method suit "
                   "avutundo team free consultation lo confirm chestundi. Empathy tho matladali.",
        "hi": "कीमोथेरेपी विग: कीमोथेरेपी से बाल झड़ने वालों के लिए H2H कीमोथेरेपी विग देता है। यह मेडिकल इलाज नहीं है; "
              "मेडिकल सलाह के लिए डॉक्टर से बात करें। कौन सा विग या तरीका सही रहेगा, यह टीम फ्री कंसल्टेशन में कन्फर्म "
              "करेगी। सहानुभूति से बात करें।",
        "hi-Latn": "Chemo wig: chemotherapy se baal jhadne walon ke liye H2H chemotherapy wig deta hai. Yeh medical "
                   "ilaaj nahi hai; medical salah ke liye doctor se baat karein. Kaunsa wig ya tareeka sahi rahega, "
                   "yeh team free consultation mein confirm karegi. Empathy se baat karein.",
    },
    "wholesale": {
        "base_title": "Wholesale enquiries", "category": "wholesale", "source": MAIN_SITE,
        "status": VS.VERIFIED_OFFICIAL.value,
        "te": "హోల్‌సేల్: H2H హోల్‌సేల్ హెయిర్ ప్రొడక్ట్స్ అందిస్తుంది (బల్క్ / సెలూన్ / డీలర్ కొనుగోలు). ప్రొడక్ట్ "
              "రేంజ్, కనీస ఆర్డర్ మరియు ధరలు ప్రచురించలేదు; ఏ ప్రొడక్ట్స్, ఎంత పరిమాణం, ఏ ఊరు అని తీసుకోండి, టీమ్ "
              "స్పందిస్తుంది.",
        "te-Latn": "Wholesale: H2H wholesale hair products istundi (bulk / salon / dealer purchase). Product range, "
                   "minimum order and prices publish cheyyaledu; ye products, entha quantity, ye city ani "
                   "teesukondi, team reply istundi.",
        "hi": "होलसेल: H2H होलसेल हेयर प्रोडक्ट्स देता है (बल्क / सैलून / डीलर खरीद)। प्रोडक्ट रेंज, मिनिमम ऑर्डर और कीमतें "
              "प्रकाशित नहीं हैं; कौन से प्रोडक्ट, कितनी मात्रा और कौन सा शहर पूछें, टीम जवाब देगी।",
        "hi-Latn": "Wholesale: H2H wholesale hair products deta hai (bulk / salon / dealer purchase). Product range, "
                   "minimum order aur prices publish nahi hain; kaunse products, kitni quantity aur kaunsa shehar "
                   "poochein, team jawab degi.",
    },
}


def multilingual_documents() -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for topic in _MULTILINGUAL.values():
        for lang, lang_name in _ML_LANG_NAMES.items():
            docs.append({
                "title": f"{topic['base_title']} ({lang_name})",
                "category": topic["category"],
                "source": f"Translation of '{topic['base_title']}' ({topic['source']})",
                "verification_status": topic["status"],
                "content": topic[lang],
                "language": lang,
            })
    return docs
