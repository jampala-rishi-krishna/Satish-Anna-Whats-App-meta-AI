"""Domain enumerations shared across models, schemas and services."""

from enum import StrEnum


class VerificationStatus(StrEnum):
    VERIFIED_OFFICIAL = "VERIFIED_OFFICIAL"
    VERIFIED_BY_OWNER = "VERIFIED_BY_OWNER"
    THIRD_PARTY_REPORTED = "THIRD_PARTY_REPORTED"
    UNCONFIRMED = "UNCONFIRMED"
    OUTDATED = "OUTDATED"

    @property
    def is_verified(self) -> bool:
        return self in (VerificationStatus.VERIFIED_OFFICIAL, VerificationStatus.VERIFIED_BY_OWNER)


VERIFIED_STATUSES = {VerificationStatus.VERIFIED_OFFICIAL, VerificationStatus.VERIFIED_BY_OWNER}


class AutomationMode(StrEnum):
    AI_ACTIVE = "AI_ACTIVE"
    HUMAN_ACTIVE = "HUMAN_ACTIVE"
    PAUSED = "PAUSED"
    CLOSED = "CLOSED"


class ConversationStatus(StrEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class TakeoverAction(StrEnum):
    TAKEOVER = "TAKEOVER"
    RELEASE = "RELEASE"
    PAUSE = "PAUSE"
    RESUME = "RESUME"
    CLOSE = "CLOSE"
    REOPEN = "REOPEN"
    AUTO_ESCALATION = "AUTO_ESCALATION"
    BUSINESS_APP_REPLY = "BUSINESS_APP_REPLY"
    AUTO_RELEASE = "AUTO_RELEASE"


class MessageDirection(StrEnum):
    INBOUND = "INBOUND"
    OUTBOUND = "OUTBOUND"


class SenderType(StrEnum):
    CUSTOMER = "CUSTOMER"
    AI = "AI"
    STAFF = "STAFF"  # sent by staff through this backend (Cloud API)
    BUSINESS_APP = "BUSINESS_APP"  # sent from the WhatsApp Business mobile app (Coexistence echo)
    SYSTEM = "SYSTEM"  # automated non-AI messages (opt-out confirmations, campaigns)


class DeliveryStatus(StrEnum):
    RECEIVED = "RECEIVED"
    PENDING = "PENDING"
    SENT = "SENT"
    DELIVERED = "DELIVERED"
    READ = "READ"
    PLAYED = "PLAYED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


DELIVERY_STATUS_RANK = {
    DeliveryStatus.PENDING: 0,
    DeliveryStatus.SENT: 1,
    DeliveryStatus.DELIVERED: 2,
    DeliveryStatus.READ: 3,
    DeliveryStatus.PLAYED: 4,
}


class ConsentStatus(StrEnum):
    UNKNOWN = "UNKNOWN"
    OPTED_IN = "OPTED_IN"
    OPTED_OUT = "OPTED_OUT"


class LeadStatus(StrEnum):
    NEW = "NEW"
    CONTACTED = "CONTACTED"
    QUALIFIED = "QUALIFIED"
    CONSULTATION_BOOKED = "CONSULTATION_BOOKED"
    CONVERTED = "CONVERTED"
    LOST = "LOST"


class WebhookProcessingStatus(StrEnum):
    RECEIVED = "RECEIVED"
    PROCESSING = "PROCESSING"
    PROCESSED = "PROCESSED"
    IGNORED = "IGNORED"
    FAILED = "FAILED"
    DEAD = "DEAD"  # exceeded retry budget -> dead-letter


class WebhookEventType(StrEnum):
    MESSAGE = "MESSAGE"
    STATUS = "STATUS"
    MESSAGE_ECHO = "MESSAGE_ECHO"
    ACCOUNT_UPDATE = "ACCOUNT_UPDATE"
    TEMPLATE_STATUS = "TEMPLATE_STATUS"
    HISTORY = "HISTORY"
    APP_STATE_SYNC = "APP_STATE_SYNC"
    ERROR = "ERROR"
    UNKNOWN = "UNKNOWN"


class CampaignStatus(StrEnum):
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class CampaignRecipientStatus(StrEnum):
    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"
    SKIPPED_OPT_OUT = "SKIPPED_OPT_OUT"
    SKIPPED_NO_CONSENT = "SKIPPED_NO_CONSENT"


class TemplateCategory(StrEnum):
    MARKETING = "MARKETING"
    UTILITY = "UTILITY"
    AUTHENTICATION = "AUTHENTICATION"


class StaffRole(StrEnum):
    ADMIN = "ADMIN"
    STAFF = "STAFF"


class Intent(StrEnum):
    GREETING = "GREETING"
    SERVICE_ENQUIRY = "SERVICE_ENQUIRY"
    PRICE_ENQUIRY = "PRICE_ENQUIRY"
    HAIR_PATCH_ENQUIRY = "HAIR_PATCH_ENQUIRY"
    WIG_ENQUIRY = "WIG_ENQUIRY"
    EXTENSION_ENQUIRY = "EXTENSION_ENQUIRY"
    HAIR_BONDING_ENQUIRY = "HAIR_BONDING_ENQUIRY"
    HAIR_WEAVING_ENQUIRY = "HAIR_WEAVING_ENQUIRY"
    CHEMOTHERAPY_WIG_ENQUIRY = "CHEMOTHERAPY_WIG_ENQUIRY"
    CONSULTATION_REQUEST = "CONSULTATION_REQUEST"
    APPOINTMENT_REQUEST = "APPOINTMENT_REQUEST"
    LOCATION_ENQUIRY = "LOCATION_ENQUIRY"
    BUSINESS_HOURS_ENQUIRY = "BUSINESS_HOURS_ENQUIRY"
    WHOLESALE_ENQUIRY = "WHOLESALE_ENQUIRY"
    ORDER_ENQUIRY = "ORDER_ENQUIRY"
    COMPLAINT = "COMPLAINT"
    REFUND_OR_PAYMENT = "REFUND_OR_PAYMENT"
    HUMAN_REQUEST = "HUMAN_REQUEST"
    FOLLOW_UP = "FOLLOW_UP"
    OTHER = "OTHER"


INTENT_DESCRIPTIONS: dict[Intent, str] = {
    Intent.GREETING: "Greeting or small talk with no specific request",
    Intent.SERVICE_ENQUIRY: "General question about services offered",
    Intent.PRICE_ENQUIRY: "Asks about price, cost, rate or charges",
    Intent.HAIR_PATCH_ENQUIRY: "Asks about hair patches / non-surgical hair replacement systems",
    Intent.WIG_ENQUIRY: "Asks about wigs for men or women (not chemotherapy specific)",
    Intent.EXTENSION_ENQUIRY: "Asks about hair extensions (I-tip, clip-in)",
    Intent.HAIR_BONDING_ENQUIRY: "Asks about hair bonding",
    Intent.HAIR_WEAVING_ENQUIRY: "Asks about hair weaving",
    Intent.CHEMOTHERAPY_WIG_ENQUIRY: "Asks about wigs for chemotherapy / cancer / medical hair loss",
    Intent.CONSULTATION_REQUEST: "Wants a consultation",
    Intent.APPOINTMENT_REQUEST: "Wants to book, change or confirm an appointment or visit",
    Intent.LOCATION_ENQUIRY: "Asks for address, directions or branch location",
    Intent.BUSINESS_HOURS_ENQUIRY: "Asks for opening hours or timings",
    Intent.WHOLESALE_ENQUIRY: "Asks about wholesale / bulk / dealer purchase",
    Intent.ORDER_ENQUIRY: "Asks about an existing order, delivery or product purchase",
    Intent.COMPLAINT: "Complains or is unhappy with a service or product",
    Intent.REFUND_OR_PAYMENT: "Asks about refund, payment, invoice or money issue",
    Intent.HUMAN_REQUEST: "Explicitly asks to talk to a person, staff, owner or a call",
    Intent.FOLLOW_UP: "Follows up on an earlier conversation or request",
    Intent.OTHER: "Anything else",
}

# Intents that indicate a sales lead worth capturing.
LEAD_INTENTS = {
    Intent.SERVICE_ENQUIRY,
    Intent.PRICE_ENQUIRY,
    Intent.HAIR_PATCH_ENQUIRY,
    Intent.WIG_ENQUIRY,
    Intent.EXTENSION_ENQUIRY,
    Intent.HAIR_BONDING_ENQUIRY,
    Intent.HAIR_WEAVING_ENQUIRY,
    Intent.CHEMOTHERAPY_WIG_ENQUIRY,
    Intent.CONSULTATION_REQUEST,
    Intent.APPOINTMENT_REQUEST,
    Intent.WHOLESALE_ENQUIRY,
}

# Intent -> service interest label recorded on a lead.
INTENT_SERVICE_INTEREST: dict[Intent, str] = {
    Intent.HAIR_PATCH_ENQUIRY: "Hair patches",
    Intent.WIG_ENQUIRY: "Wigs",
    Intent.EXTENSION_ENQUIRY: "Hair extensions",
    Intent.HAIR_BONDING_ENQUIRY: "Hair bonding",
    Intent.HAIR_WEAVING_ENQUIRY: "Hair weaving",
    Intent.CHEMOTHERAPY_WIG_ENQUIRY: "Chemotherapy wigs",
    Intent.CONSULTATION_REQUEST: "Free consultation",
    Intent.WHOLESALE_ENQUIRY: "Wholesale hair products",
}

OPT_OUT_KEYWORDS = {"stop", "unsubscribe", "stop all", "opt out", "optout"}
OPT_IN_KEYWORDS = {"start", "subscribe", "opt in", "optin"}
