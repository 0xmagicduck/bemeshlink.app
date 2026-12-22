"""Questions about the network answered by Claude (Anthropic API), and short AI briefs of its state.

Off unless ``assistant.enabled`` is set and an API key is found on the host. Facts come from read-only
tools over the published snapshot (tools.py), explanations from a search in the site's own documents
(docs.py), and every request first passes the budget kept in the database (store.py). docs/assistant.md
is the owner's guide. The ``anthropic`` and ``fastembed`` packages are the optional extra "assistant":
nothing here imports them at module level.
"""
from __future__ import annotations

import os
from pathlib import Path

KEY_FILE = "/etc/brumesh/anthropic.key"
LANGS = {"fr": "French", "nl": "Dutch", "en": "English"}

# config.json, section "assistant"
DEFAULTS = {
    "enabled": False,
    "model": "opus-latest",        # newest Opus of the Models API; an exact id ("claude-opus-5-5") pins one
    "effort": "low",               # thinking effort for questions
    "insights_effort": "medium",
    "prices": {},                  # {"model id": {"input", "output", "cache_read", "write_5m", "write_1h"}}, USD per million tokens
    "daily_usd": 3.0,              # hard limits, checked before every call against the worst case of that call
    "monthly_usd": 40.0,
    "max_question": 500,           # characters
    "max_history": 6,              # earlier turns (question or answer) sent back
    "max_history_bytes": 1200,     # of each of them
    "max_rounds": 5,               # calls to the model for one question
    "max_tokens": 4000,            # output of one call, thinking included
    "max_streams": 4,              # questions answered at the same time
    "per_minute": 4,               # questions of one address
    "per_day": 10,                 # and never more than a tenth of the daily budget (service.ADDRESS_SHARE)
    "insights": True,              # daily brief and incident analysis
    "insights_per_day": 3,         # incident analyses at most
    "brief_hour": 7,               # local hour from which the daily brief is written
    "brief_batch": True,           # through the Batch API: half the price, ready at the next analysis
    "embedder": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
}


def settings(cfg):
    conf = {**DEFAULTS, **(cfg.get("assistant") or {})}
    unknown = set(conf) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"unknown assistant setting: {', '.join(sorted(unknown))}")
    for name in ("daily_usd", "monthly_usd", "max_question", "max_rounds", "max_tokens", "max_streams", "per_minute", "per_day"):
        if isinstance(conf[name], bool) or not isinstance(conf[name], (int, float)) or conf[name] <= 0:
            raise ValueError(f"assistant.{name} must be a positive number")
    return conf


def api_key():
    """The key from the environment or a file on the host, never from the configuration."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if key:
        return key
    try:
        return Path(os.environ.get("MESHINSIGHT_ANTHROPIC_KEY_FILE") or KEY_FILE).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def client(key=None):
    """The official client; ValueError when the extra or the key is missing."""
    key = key or api_key()
    if not key:
        raise ValueError(f"no Anthropic API key (ANTHROPIC_API_KEY or {KEY_FILE})")
    try:
        import anthropic
    except ImportError:
        raise ValueError("the anthropic package is missing: pip install 'meshinsight[assistant]'") from None
    return anthropic.Anthropic(api_key=key, timeout=60.0, max_retries=0)     # a silent second attempt would not be in the budget
