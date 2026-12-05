"""Typed AI decision schemas. Every provider output is validated against these."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field

from app.core.constants import Intent


class IntentDecision(BaseModel):
    intent: Intent = Intent.OTHER
    confidence: float = Field(default=0.0, ge=0, le=1)
    probabilities: dict[str, float] = Field(default_factory=dict)
    provider: str = "fallback"


class LeadScoreDecision(BaseModel):
    """0-100 lead score. See ARCHITECTURE.md 'Lead scoring scale'."""

    score: int = Field(default=0, ge=0, le=100)
    band: str = "COLD"  # COLD 0-29, WARM 30-59, HOT 60-100
    purchase_intent: str = "LOW"  # LOW / MEDIUM / HIGH
    components: dict[str, float] = Field(default_factory=dict)
    provider: str = "fallback"


class EscalationDecision(BaseModel):
    escalate: bool = False
    reasons: list[str] = Field(default_factory=list)
    suppress_reply: bool = False
    needs_attention: bool = False
    probabilities: dict[str, float] = Field(default_factory=dict)
    provider: str = "fallback"


class SafetyDecision(BaseModel):
    spam: float = 0.0
    abuse: float = 0.0
    sensitive_info: float = 0.0
    medical: float = 0.0
    unsupported_claim_request: float = 0.0
    unsafe_instruction: float = 0.0
    provider: str = "fallback"

    def flags(self, threshold: float) -> list[str]:
        return [
            name
            for name in (
                "spam",
                "abuse",
                "sensitive_info",
                "medical",
                "unsupported_claim_request",
                "unsafe_instruction",
            )
            if getattr(self, name) >= threshold
        ]


class DecisionBundle(BaseModel):
    intent: IntentDecision
    lead: LeadScoreDecision
    escalation: EscalationDecision
    safety: SafetyDecision
    latency_ms: int = 0
    provider: str = "fallback"
    error: str | None = None


class GeneratedReply(BaseModel):
    text: str = Field(min_length=1, max_length=4096)
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int = 0
    provider: str = "groq"


class StructuredLeadSummary(BaseModel):
    """Schema used with Groq JSON mode for conversation summaries."""

    summary: str = Field(max_length=1500)
    service_interest: str | None = None
    preferred_branch: str | None = None
    open_questions: list[str] = Field(default_factory=list)


class OrchestrationResult(BaseModel):
    action: str  # replied / escalated / skipped_<reason> / opted_out / ...
    reply_text: str | None = None
    decisions: DecisionBundle | None = None
    validation_issues: list[str] = Field(default_factory=list)
    outbound_message_id: uuid.UUID | None = None
    knowledge_sources: list[str] = Field(default_factory=list)
    prompt_version: str | None = None


class AITestRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=20)
    language: str | None = None


class AIReprocessRequest(BaseModel):
    send: bool = Field(default=False, description="Actually send the reply (idempotent)")


class AISettingsUpdate(BaseModel):
    ai_auto_reply_enabled: bool | None = None
    intent_confidence_threshold: float | None = Field(default=None, ge=0, le=1)
    escalation_probability_threshold: float | None = Field(default=None, ge=0, le=1)
    safety_block_threshold: float | None = Field(default=None, ge=0, le=1)
    takeover_on_business_app_reply: bool | None = None
    human_takeover_auto_release_minutes: int | None = Field(default=None, ge=0, le=10_080)


class AISettingsRead(BaseModel):
    values: dict[str, Any]
