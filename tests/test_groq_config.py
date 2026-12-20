"""Groq provider config: reasoning_effort is sent only when GROQ_REASONING_EFFORT is set."""

from app.core.config import Settings
from app.services.ai.groq_client import provider_config


def _settings(**kw):
    return Settings(llm_provider="groq", groq_api_key="k", groq_model="openai/gpt-oss-120b", **kw)


def test_groq_reasoning_effort_sent_when_set():
    cfg = provider_config(_settings(groq_reasoning_effort="low"))
    assert dict(cfg.extra_body) == {"reasoning_effort": "low"}


def test_groq_reasoning_effort_omitted_by_default():
    assert dict(provider_config(_settings()).extra_body) == {}
