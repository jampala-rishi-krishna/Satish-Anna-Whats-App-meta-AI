from fastapi import APIRouter

from app.api.v1 import (
    admin,
    ai,
    auth,
    business,
    campaigns,
    conversations,
    customers,
    health,
    knowledge,
    leads,
    legal,
    notifications,
    webhooks,
)
from app.core.config import get_settings


def build_router() -> APIRouter:
    settings = get_settings()
    root = APIRouter()
    root.include_router(health.router)
    root.include_router(webhooks.router)  # exactly /webhooks/whatsapp (GET + POST)
    root.include_router(legal.router)  # /privacy, /terms, /data-deletion (Meta app settings)
    v1 = APIRouter(prefix=settings.api_v1_prefix)
    for module in (auth, conversations, notifications, customers, leads, business, knowledge, campaigns, ai,
                   admin):
        v1.include_router(module.router)
    root.include_router(v1)
    return root
