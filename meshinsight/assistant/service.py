"""POST /api/v1/ask: one question, answered as Server-Sent Events.

The loop with the model runs here, on a public and anonymous route, so everything the visitor sends is
bounded and rebuilt as plain text, and every call is reserved against the budget before it is made.
Events: ``status`` {tool}, ``text`` {t}, ``discard`` (what was written so far was not the answer),
``sources`` {items}, ``done`` {model, generated, cached, cut}, ``error`` {code}.
"""
from __future__ import annotations

import ipaddress
import json
import re
import sys
import time
from collections import OrderedDict
from threading import BoundedSemaphore, Event, Lock, Thread

from .. import database
from ..api import APIError, RateLimiter
from ..feedback import UNSAFE
from . import LANGS, client as make_client, models, prompt, settings
from .docs import Docs, Embedder
from .store import BudgetReached, Paused, Store
from .tools import Tools

PATH = "/api/v1/ask"
MAX_BODY = 32768
CACHE = 200             # answers kept in memory
CACHE_S = 2700          # an answer never outlives its analysis by much
DEADLINE = 120          # seconds for a whole question
HEADERS = {"Cache-Control": "no-store"}


class Refused(Exception):
    """The question gets no answer; ``code`` is what the page explains to the visitor."""

    def __init__(self, code, status=503, wait=None):
        super().__init__(code)
        self.code, self.status, self.wait = code, status, wait


def _text(value, limit):
    if not isinstance(value, str):
        raise Refused("invalid", 400)
    return UNSAFE.sub("", value.replace("\r\n", "\n")).strip()[:limit]


def parse(body, conf):
    """(question, language, history) of a request; only plain text of the two visible roles gets through."""
    if not isinstance(body, dict) or set(body) - {"question", "lang", "history"} or body.get("lang") not in LANGS:
        raise Refused("invalid", 400)
    question = _text(body.get("question"), conf["max_question"] + 1)
    if not question or len(question) > conf["max_question"]:
        raise Refused("too_long" if question else "invalid", 400)
    history = body.get("history") or []
    if not isinstance(history, list):
        raise Refused("invalid", 400)
    turns = []
    for turn in history[-conf["max_history"]:] if conf["max_history"] else []:
        if not isinstance(turn, dict) or turn.get("role") not in ("user", "assistant"):
            raise Refused("invalid", 400)
        text = _text(turn.get("text"), conf["max_history_chars"])
        if text:
            turns.append((turn["role"], text))
    return question, body["lang"], turns


def after_fallback(content):
    """The assistant turn to send back. When a fallback model took over in the middle, the tool calls and
    thinking of the model that declined are left out: only the last model's are answered."""
    last = max((i for i, block in enumerate(content) if block.type == "fallback"), default=-1)
    return [block for i, block in enumerate(content) if i > last or block.type not in ("thinking", "redacted_thinking", "tool_use")]


class Meter:
    """One paid call: reserve the worst case, then record the real cost, whatever happens in between."""

    def __init__(self, store, conf, route):
        self.store, self.conf, self.route = store, conf, route

    def call(self, client, info, body, options):
        """Stream one request; yields the SDK's events and returns the final message."""
        size = models.estimate_tokens(json.dumps(body, ensure_ascii=False, default=_plain))
        rid = self.store.reserve(models.worst_cost(size, options["max_tokens"], info["id"], self.conf), self.conf, time.time())
        bills, started = [], None
        try:
            with client.beta.messages.stream(**body, **options) as stream:
                for event in stream:
                    started = started or getattr(stream, "current_message_snapshot", None)
                    yield event
                message = stream.get_final_message()
            bills = models.bill(message.usage, message.model or info["id"], self.conf)
            return message
        except Exception:
            if started is not None:     # cut on the way: the input is known, count the whole output
                bills = models.bill(started.usage, info["id"], self.conf)
                bills[-1]["usd"] += options["max_tokens"] * models.price(info["id"], self.conf)["output"] / 1e6
            raise
        finally:
            self.store.settle(rid, self.route, bills, time.time())


def _plain(value):
    return value.model_dump() if hasattr(value, "model_dump") else str(value)


class Assistant:
    def __init__(self, snapshot, conf, store, client, docs=None):
        self.snapshot, self.conf, self.store, self.client = snapshot, conf, store, client
        self.docs = docs or Docs()
        self.models = models.Resolver(client, store, conf)
        self.minute = RateLimiter(conf["per_minute"])
        self.days, self.day = {}, None
        self.slots = BoundedSemaphore(conf["max_streams"])
        self.lock = Lock()
        self.answers, self.running = OrderedDict(), {}
        self.last_error = None

    @staticmethod
    def is_route(path):
        return path.rstrip("/") == PATH

    # --- one question ---

    def ask(self, question, lang, history=(), route="ask"):
        """Yield (event, data) until the answer is complete. Raises Refused, or an SDK error."""
        tools = Tools(self.snapshot, self.docs, lang)
        report = tools.report
        messages = prompt.conversation(question, lang, history)
        info = self.models.current()
        meter = Meter(self.store, self.conf, route)
        deadline, answered_by, cut = time.time() + DEADLINE, info["name"], False
        for turn in range(self.conf["max_rounds"]):
            final = turn == self.conf["max_rounds"] - 1 or time.time() > deadline - 40
            if time.time() > deadline:
                raise Refused("timeout")
            wrote = False
            message = None
            while message is None:
                body = prompt.request(report, messages, final)
                calls = meter.call(self.client, info, body, models.options(info, self.conf["effort"], self.conf["max_tokens"]))
                try:
                    while True:
                        event = next(calls)
                        if event.type == "text" and event.text:
                            wrote = True
                            yield "text", {"t": event.text}
                except StopIteration as stop:
                    message = stop.value
                except Exception as exc:
                    if getattr(exc, "status_code", None) not in (400, 404) or wrote:
                        raise
                    info = self.models.rejected(info, exc)      # a newly adopted model: back to the last good one
                    if info is None:
                        raise
                    answered_by = info["name"]
                    messages = prompt.conversation(question, lang, history)     # thinking blocks belong to their model
            self.models.worked(info)
            if message.model and message.model != info["id"]:
                answered_by = message.model
            reason = message.stop_reason
            if reason == "refusal":
                if wrote:
                    yield "discard", {}
                raise Refused("refusal")
            calls = [block for block in after_fallback(message.content) if block.type == "tool_use"]
            if reason == "tool_use" and calls and not final:
                if wrote:
                    yield "discard", {}
                messages.append({"role": "assistant", "content": after_fallback(message.content)})
                results = []
                for block in calls:
                    yield "status", {"tool": block.name}
                    text, failed = tools.run(block.name, block.input)
                    results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": failed,
                                    "content": [{"type": "text", "text": text}]})
                messages.append({"role": "user", "content": results})
                continue
            if reason == "pause_turn" and not final:
                messages.append({"role": "assistant", "content": message.content})      # sent back as is, it goes on
                continue
            if not wrote:       # nothing readable: thinking used the whole output, or an empty turn
                raise Refused("empty")
            cut = reason in ("max_tokens", "model_context_window_exceeded")
            break
        yield "sources", {"items": tools.sources[:6]}
        yield "done", {"model": answered_by, "generated": report["meta"]["generated"], "cached": False, "cut": cut}

    # --- the same question asked twice ---

    def _key(self, question, lang, history):
        if history:
            return None
        report = self.snapshot.read()
        words = " ".join(re.findall(r"\w+", question.casefold()))
        # the number of nodes too: a node hidden between two analyses must not live on in a kept answer
        return (words or question, lang, report["meta"]["generated"], len(report.get("nodes") or ())) if question else None

    def _kept(self, key):
        with self.lock:
            found = self.answers.get(key)
            if found and time.time() - found[0] < CACHE_S:
                return found[1]
        return None

    def answer(self, question, lang, history):
        """``ask`` behind the answer cache; a question already being answered is waited for, not paid twice."""
        key = self._key(question, lang, history)
        mine = None
        if key is not None:
            for _ in range(2):
                kept = self._kept(key)
                if kept:
                    self.store.count("cached", time.time())
                    yield from kept
                    return
                with self.lock:
                    other = self.running.get(key)
                    if other is None:
                        mine = self.running[key] = Event()
                        break
                yield "status", {"tool": "wait"}
                other.wait(DEADLINE)
        try:
            if not self.slots.acquire(blocking=False):
                raise Refused("busy", wait=15)
            try:
                text, tail = [], []
                for event, data in self.ask(question, lang, history):
                    if event == "text":
                        text.append(data["t"])
                    elif event == "discard":
                        text.clear()
                    elif event in ("sources", "done"):
                        tail.append((event, data))
                    yield event, data
            finally:
                self.slots.release()
            self.store.count("answered", time.time())
            if key is not None and not tail[-1][1]["cut"]:
                kept = [("text", {"t": "".join(text)}), tail[0], ("done", {**tail[-1][1], "cached": True})]
                with self.lock:
                    self.answers[key] = (time.time(), kept)
                    while len(self.answers) > CACHE:
                        self.answers.popitem(last=False)
        finally:
            if mine is not None:
                with self.lock:
                    self.running.pop(key, None)
                mine.set()

    # --- HTTP ---

    def _admit(self, handler):
        """Limits per address, in memory only. An IPv6 visitor is counted by its /64 network."""
        address = handler._client()
        if ":" in address:
            try:
                address = str(ipaddress.ip_network(address + "/64", strict=False))
            except ValueError:
                pass
        wait = self.minute.allow(address)
        if wait:
            raise Refused("rate", 429, wait)
        today = int(time.time() // 86400)
        with self.lock:
            if self.day != today or len(self.days) > 50000:
                self.day, self.days = today, {}
            if self.days.get(address, 0) >= self.conf["per_day"]:
                raise Refused("daily", 429, 86400 - int(time.time() % 86400))
            self.days[address] = self.days.get(address, 0) + 1

    def _question(self, handler):
        origin, site = handler.headers.get("Origin"), handler.headers.get("Sec-Fetch-Site")
        if site not in (None, "same-origin") or (origin and origin.split("://")[-1] != handler.headers.get("Host")):
            raise Refused("origin", 403)
        try:
            size = int(handler.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        if not 0 < size <= MAX_BODY or handler.headers.get_content_type() != "application/json":
            raise Refused("invalid", 413 if size > MAX_BODY else 400)
        try:
            body = json.loads(handler.rfile.read(size))
        except (ValueError, RecursionError):
            raise Refused("invalid", 400) from None
        return parse(body, self.conf)

    def serve(self, handler, path, head=False):
        def refuse(exc):
            handler._respond(exc.status, {"error": "The assistant cannot answer", "code": exc.code}, head,
                             headers={**HEADERS, **({"Retry-After": str(exc.wait)} if exc.wait else {})})
        if handler.command != "POST":
            handler._respond(405, {"error": "Only POST is supported"}, head, allow="POST", headers=HEADERS)
            return
        try:
            question, lang, history = self._question(handler)
            self._admit(handler)
        except Refused as exc:
            refuse(exc)
            return
        events = self.answer(question, lang, history)
        first = self._next(events)
        if first[0] == "error":             # refused before anything was written: a plain HTTP status
            refuse(Refused(first[1]["code"], 503, 60))
            return
        handler.close_connection = True
        handler.send_response(200)
        for name, value in (("Content-Type", "text/event-stream; charset=utf-8"), ("Cache-Control", "no-store, no-transform"),
                            ("X-Content-Type-Options", "nosniff"), ("X-Accel-Buffering", "no")):
            handler.send_header(name, value)
        handler.end_headers()
        listening = True
        while first is not None:
            if listening:
                try:
                    handler.wfile.write(f"event: {first[0]}\ndata: {json.dumps(first[1], ensure_ascii=False)}\n\n".encode())
                    handler.wfile.flush()
                except OSError:
                    # The visitor left. The call under way is already paid: let it end, so that its real cost is
                    # recorded (and the answer kept), but start no other one.
                    listening = False
            elif first[0] == "status":
                events.close()
                return
            first = self._next(events)

    def _next(self, events):
        """The next event, errors turned into one ``error`` event; None at the end."""
        try:
            return next(events, None)
        except Refused as exc:
            code = exc.code
        except BudgetReached:
            code = "budget"
        except Paused:
            code = "paused"
        except APIError:
            code = "unavailable"
        except database.errors():
            code = "unavailable"
        except Exception as exc:            # the SDK's typed errors, told apart by their HTTP status
            status = getattr(exc, "status_code", None)
            code = "busy" if status in (429, 529) else "unavailable"
            # never the message: it could quote the visitor's question
            self.last_error = {"at": time.time(), "error": type(exc).__name__, "type": getattr(exc, "type", None), "status": status}
            print(f"Assistant: {type(exc).__name__} {getattr(exc, 'type', None)} status={status} request={getattr(exc, 'request_id', None)}", file=sys.stderr, flush=True)
        try:
            self.store.count("no_" + code, time.time())
        except database.errors():
            pass
        return "error", {"code": code}

    # --- owner ---

    def status(self):
        now = time.time()
        day, month = self.store.spent(now)
        model = (self.store.get("model") or {}).get("model") or models.START_INFO
        return {"paused": bool(self.store.get("paused")), "usd_today": round(day, 3), "usd_month": round(month, 2),
                "daily_usd": self.conf["daily_usd"], "monthly_usd": self.conf["monthly_usd"], "model": model["id"],
                "price_known": models.priced(model["id"], self.conf), "vectors": self.docs.embed is not None, "last_error": self.last_error}

    def warm(self):
        """Vectors in the background: until they are ready, or without the extra, the search uses words alone."""
        try:
            added = self.docs.index(self.store, Embedder(self.conf["embedder"]))
            print(f"Assistant: {len(self.docs.chunks)} passages, {added} embedded again", file=sys.stderr, flush=True)
        except Exception as exc:
            print(f"Assistant: no vector search, words only ({type(exc).__name__}: {str(exc)[:200]})", file=sys.stderr, flush=True)


def from_config(snapshot, path, cfg):
    """The assistant behind ``serve --assistant-db``; None when the configuration leaves it off."""
    conf = settings(cfg)
    if not conf["enabled"]:
        return None
    assistant = Assistant(snapshot, conf, Store(path), make_client())
    Thread(target=assistant.warm, daemon=True).start()
    return assistant
