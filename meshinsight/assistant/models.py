"""Which Opus answers, what it costs and which request options it takes.

``assistant.model`` = "opus-latest" follows the Models API: once a day the newest model of the
claude-opus family is read. It is adopted between two questions, and rolled back to the last model
that worked when it rejects our requests; adoption is tried again a day later. A pinned model is read too:
what it accepts is never assumed.
"""
from __future__ import annotations

import re
import sys
import time
from threading import Lock

LATEST = "opus-latest"
START = "claude-opus-5-5"       # until the model list has been read once
FAMILY = "claude-opus-"
REFRESH = 86400
TRIAL = 7 * 86400               # how long a model that has worked can still be taken back
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# USD per million tokens (platform.claude.com, December 2026)
_OPUS_5 = {"input": 5.0, "output": 25.0, "cache_read": 0.5, "write_5m": 6.25, "write_1h": 10.0}
PRICES = {
    "claude-opus-5-6": {"input": 4.0, "output": 20.0, "cache_read": 0.2, "write_5m": 5.0, "write_1h": 8.0},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.2, "write_5m": 5.0, "write_1h": 8.0},
    "claude-opus-5": _OPUS_5,
    "claude-opus-4-8": _OPUS_5,
}
SEARCH = 0.01                   # USD of a web search that Anthropic runs, beside the tokens it brings
FOUND = 15000                   # tokens that one search brings, at most (9,000 to 12,000 measured), read again at each turn of the server
# a newer Opus whose price is not known yet is counted at the highest price an Opus ever had
FALLBACKS = ("claude-opus-5-6", "claude-opus-5-5", "claude-opus-5")    # take the "fallbacks" parameter, if the Models API does not say
PRUDENT = {"input": 15.0, "output": 75.0, "cache_read": 1.5, "write_5m": 18.75, "write_1h": 30.0}


def price(model, conf):
    known = conf["prices"].get(model) or PRICES.get(model)
    return {**PRUDENT, **known} if known else PRUDENT


def priced(model, conf):
    return model in conf["prices"] or model in PRICES


def _cost(tokens, model, conf, factor=1.0):
    rate = price(model, conf)
    return sum(tokens[key] * rate[key] for key in rate) / 1e6 * factor


def bill(usage, model, conf, factor=1.0):
    """One entry per model attempt of a response: a declined request may have been served by a fallback model."""
    entries = []
    for part in getattr(usage, "iterations", None) or [usage]:
        by_ttl = getattr(part, "cache_creation", None)
        written = getattr(part, "cache_creation_input_tokens", 0) or 0
        hour = (getattr(by_ttl, "ephemeral_1h_input_tokens", 0) or 0) if by_ttl else 0
        tokens = {"input": part.input_tokens or 0, "output": part.output_tokens or 0, "write_5m": max(0, written - hour),
                  "write_1h": hour, "cache_read": getattr(part, "cache_read_input_tokens", 0) or 0}
        name = getattr(part, "model", None) or model
        entries.append({"model": name, **tokens, "usd": _cost(tokens, name, conf, factor)})
    entries[-1]["usd"] += SEARCH * (getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0)
    return entries


def unknown_bill(model, usd):
    """A call that broke without telling its cost counts for all that was held for it."""
    return [{"model": model, "input": 0, "output": 0, "write_5m": 0, "write_1h": 0, "cache_read": 0, "usd": usd}]


def refused(exc):
    """Whether an error proves that the API ran nothing: it answered with an error, or was never reached."""
    return ((getattr(exc, "status_code", None) or 0) >= 400 or overloaded(exc)
            or type(exc.__cause__).__name__ in ("ConnectError", "ConnectTimeout"))


def overloaded(exc):
    """Too many requests, also when the API says it inside a stream already opened with a status 200."""
    return getattr(exc, "status_code", None) in (429, 529) or getattr(exc, "type", None) in ("overloaded_error", "rate_limit_error")


def unpaid(exc):
    """Whether the account behind the key is what is wrong, no credit left or its own limit reached: said with a status 402, or with the 400 of a
    bad request, which only its message tells apart."""
    status = getattr(exc, "status_code", None)
    return status == 402 or status == 400 and re.search(r"credit balance|usage limits?|spend limit|billing", str(exc), re.I) is not None


def what(exc):
    """An API error for the log and the owner; never its message, which could quote a visitor's question."""
    return " ".join(str(part) for part in (type(exc).__name__, getattr(exc, "type", None), getattr(exc, "status_code", None),
                                           getattr(exc, "request_id", None)) if part)


def estimate_tokens(text):
    """Rough count without calling the API: about 3 bytes a token for French prose and compact JSON."""
    return len(text.encode("utf-8")) // 3 + 1


def worst_cost(size, max_tokens, model, conf, factor=1.0):
    """The most a call can cost: half again the estimated input written to the 1 h cache, the whole output, and
    the same once more on a fallback model when the first declines."""
    worst = {"input": 0, "output": max_tokens, "write_5m": 0, "write_1h": size * 1.5, "cache_read": 0}
    fallback = _cost(worst, "claude-opus-5", conf) if factor == 1.0 else 0
    return _cost(worst, model, conf, factor) + fallback


def searching(body, model, conf):
    """The most that the web searches allowed by a request add to its cost."""
    n = sum(tool.get("max_uses", 0) for tool in body.get("tools", ()) if tool["name"] == "web_search")
    return n * SEARCH + _cost({"input": FOUND * n * (n + 1) / 2, "output": 0, "write_5m": 0, "write_1h": 0, "cache_read": 0}, model, conf)


def _supported(value, *names):
    """A capability of the Models API, given as an object or as a dict; None when the API says nothing."""
    for name in names:
        value = value.get(name) if isinstance(value, dict) else getattr(value, name, None)
        if value is None:
            return None
    return bool(value.get("supported") if isinstance(value, dict) else getattr(value, "supported", None))


def describe(info):
    caps = getattr(info, "capabilities", None)
    targets = getattr(info, "allowed_fallback_models", None)
    return {"id": info.id, "name": getattr(info, "display_name", None) or info.id,
            "effort": [level for level in ("low", "medium", "high") if _supported(caps, "effort", level) is not False],
            "schema": _supported(caps, "structured_outputs") is not False,
            "batch": _supported(caps, "batch") is not False,
            "max_tokens": getattr(info, "max_tokens", None),
            "fallbacks": bool(targets) if targets is not None else info.id in FALLBACKS}


START_INFO = {"id": START, "name": "Claude Opus 5.5", "effort": ["low", "medium", "high"], "schema": True, "batch": True,
              "max_tokens": 128000, "fallbacks": True}


def options(info, effort, max_tokens, schema=None, batch=False):
    """The per-model part of a request. Thinking is left to the model's default and sampling is never set."""
    out = {"model": info["id"], "max_tokens": min(max_tokens, info["max_tokens"] or max_tokens)}
    config = {}
    if effort in info["effort"]:
        config["effort"] = effort
    if schema:
        config["format"] = {"type": "json_schema", "schema": schema}
    if config:
        out["output_config"] = config
    if info["fallbacks"] and not batch:
        out.update(fallbacks="default", betas=[FALLBACK_BETA])
    return out


def _log(message):
    print(f"Assistant: {message}", file=sys.stderr, flush=True)


class Resolver:
    """The model of the next question. State "model": {model, good, previous, promoted, checked,
    rejected: {id: {until, tries, error}}}; state "pinned": {info, until}."""

    def __init__(self, client, store, conf, known=False):
        """``known``: adopt only a model whose price is known. Counted at PRUDENT, a call of the team would leave no room for its tools."""
        self.client, self.store, self.conf, self.known, self.lock = client, store, conf, known, Lock()

    def _state(self):
        return self.store.get("model") or {"model": START_INFO, "good": START_INFO, "checked": 0, "rejected": {}}

    def current(self, now=None):
        now = time.time() if now is None else now
        with self.lock:
            if self.conf["model"] != LATEST:
                return self._pinned(self.conf["model"], now)
            state = self._state()
            if now - state["checked"] < REFRESH:
                return state["model"]
            state["checked"] = now
            try:
                found = self._newest(state, now)
            except Exception as exc:    # the list is a convenience: whatever fails, the last known model answers
                state["checked"] = now - REFRESH + 900      # and it is read again in a quarter of an hour
                _log(f"model list unavailable ({what(exc)}), staying on {state['model']['id']}")
            else:
                if found and found["id"] != state["model"]["id"]:
                    _log(f"adopting {found['id']} after {state['model']['id']}")
                    if not priced(found["id"], self.conf):
                        _log(f"price of {found['id']} unknown: counted at ${PRUDENT['input']:g}/${PRUDENT['output']:g} per million "
                             "tokens until assistant.prices gives it")
                if found:
                    state["model"] = found
            self.store.put("model", state)
            return state["model"]

    def _pinned(self, name, now):
        known = self.store.get("pinned")
        if not known or known["info"]["id"] != name or known["until"] <= now:
            try:
                info, until = {**describe(self.client.beta.models.retrieve(name, betas=[FALLBACK_BETA])), "id": name}, now + REFRESH
            except Exception as exc:
                info, until = {**START_INFO, "id": name, "name": name, "fallbacks": name in FALLBACKS}, now + 900
                _log(f"capabilities of {name} unavailable ({what(exc)})")
            known = {"info": info, "until": until}
            self.store.put("pinned", known)
        return known["info"]

    def _newest(self, state, now):
        opus = [m for m in self.client.beta.models.list(betas=[FALLBACK_BETA])
                if m.id.startswith(FAMILY) and getattr(m, "lifecycle", "active") != "retired"
                and state["rejected"].get(m.id, {}).get("until", 0) <= now]
        if self.known:
            if skipped := [m.id for m in opus if not priced(m.id, self.conf)]:
                _log(f"price of {', '.join(skipped)} unknown: not adopted until assistant.prices gives it")
            opus = [m for m in opus if m.id not in skipped]
        return describe(max(opus, key=lambda m: m.created_at)) if opus else None

    def worked(self, info, now=None):
        """The model answered a question with tools from end to end: every shape of our requests passed."""
        now = time.time() if now is None else now
        with self.lock:
            state = self._state()
            if state["good"]["id"] == info["id"] or self.conf["model"] != LATEST:
                return
            state.update(previous=state["good"], promoted=now, good=info)
            state["rejected"].pop(info["id"], None)
            self.store.put("model", state)

    def rejected(self, info, error, now=None):
        """The model refused the shape of our request: the last one that worked, or None when it is this one, or when the account is at fault."""
        if unpaid(error):
            return None
        now = time.time() if now is None else now
        with self.lock:
            state = self._state()
            if self.conf["model"] != LATEST:
                return None
            if state["good"]["id"] == info["id"]:
                if not state.get("previous") or now - state["promoted"] > TRIAL:
                    return None
                state.update(good=state["previous"], previous=None)
            tries = state["rejected"].get(info["id"], {}).get("tries", 0) + 1
            state["rejected"][info["id"]] = {"until": now + REFRESH, "tries": tries, "error": what(error), "at": now}
            state["model"] = state["good"]
            state["checked"] = now
            self.store.put("model", state)
            _log(f"{info['id']} rejected our request, back to {state['good']['id']}, next try in 24 h: {what(error)}")
            return state["good"]
