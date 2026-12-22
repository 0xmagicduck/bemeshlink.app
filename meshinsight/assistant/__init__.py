"""Merle: questions about the network answered by Claude (Anthropic API), and short AI briefs of its state.

On by default, and silent until an API key is found on the host. Facts come from read-only
tools over the published snapshot (tools.py), explanations from a search in the site's own documents
(docs.py), and every request first passes the budget kept in the database (store.py). docs/assistant.md
is the owner's guide. The ``anthropic`` and ``fastembed`` packages are the optional extra "assistant":
nothing here imports them at module level.
"""
from __future__ import annotations

import os
import sys
from functools import cache
from importlib.util import find_spec
from pathlib import Path

NAME = "Merle"          # of the assistant, wherever the page writes it
KEY_FILE = "/etc/brumesh/anthropic.key"
LANGS = {"fr": "French", "nl": "Dutch", "en": "English"}

# config.json, section "assistant"
DEFAULTS = {
    "enabled": True,
    "explicit": False,             # config.load_config: whether the file itself says "enabled": true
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


def api_key(conf):
    """The key from the host, never from the configuration. The dedicated file always counts; the generic variable of
    the environment, which a developer or a volunteer may have for something else, only when the file asks for it."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if key and conf["explicit"] is True:
        return key
    path = os.environ.get("MESHINSIGHT_ANTHROPIC_KEY_FILE") or KEY_FILE
    try:
        return Path(path).read_text(encoding="utf-8").strip() or None
    except FileNotFoundError:
        return None
    except OSError as exc:
        _unreadable(path, exc.strerror)
        return None


@cache
def _unreadable(path, reason):
    """Said once per process: the owner did put a key there, and Merle would otherwise stay off without a word."""
    print(f"Assistant: the key file {path} exists but cannot be read ({reason}), Merle stays off", file=sys.stderr, flush=True)


def installed():
    return find_spec("anthropic") is not None


def active(cfg):
    """Whether Merle really answers on this server: what the page, the privacy pages and the jobs go by."""
    try:
        conf = settings(cfg)
    except ValueError:      # the service refuses it too, and says why
        return False
    return conf["enabled"] is True and installed() and bool(api_key(conf))


def client(conf):
    """The official client; ValueError when the extra or the key is missing."""
    key = api_key(conf)
    if not key:
        raise ValueError(f'no Anthropic API key ({KEY_FILE}; ANTHROPIC_API_KEY counts only with "enabled": true in the configuration file)')
    try:
        import anthropic
    except ImportError:
        raise ValueError("the anthropic package is missing: pip install 'meshinsight[assistant]'") from None
    return anthropic.Anthropic(api_key=key, timeout=60.0, max_retries=0)     # a silent second attempt would not be in the budget
