"""Import every model so Base.metadata is complete (Alembic, create_all)."""

from app.models.ai_log import AIInteractionLog
from app.models.base import Base
from app.models.branch import Branch
from app.models.business import Business, ProductService
from app.models.campaign import Campaign, CampaignRecipient
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.models.lead import Lead
from app.models.message import Message
from app.models.notification import NotificationType, StaffNotification
from app.models.staff import AppSetting, AuditLog, StaffUser
from app.models.takeover_log import HumanTakeoverLog
from app.models.webhook_event import WebhookEvent

__all__ = [
    "AIInteractionLog",
    "AppSetting",
    "AuditLog",
    "Base",
    "Branch",
    "Business",
    "Campaign",
    "CampaignRecipient",
    "Conversation",
    "Customer",
    "HumanTakeoverLog",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "Lead",
    "Message",
    "NotificationType",
    "ProductService",
    "StaffNotification",
    "StaffUser",
    "WebhookEvent",
]
