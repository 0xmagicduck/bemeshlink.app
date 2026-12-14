"""Radio command protocol of the BBS: MENU, NEWS, READ, POST, with confirmation, limits and dedup.

Replies are direct messages only. MeshCore firmware refuses a text over MAX_TEXT_LEN = 160 bytes
(10 cipher blocks, src/helpers/BaseChatMesh.h) and 158 after the third retry, so every reply is
cut to REPLY_BYTES of UTF-8.
"""
import logging
import time
from collections import defaultdict, deque

from .feeds import CITIES, FEEDS, key as city_key, weather_line

REPLY_BYTES = 150
CHUNK_BYTES = 128
PAGE = 3
STALE_S = 600          # a message older than this (queued while offline) gets no answer
CONFIRM_S = 300
SENDER_LIMIT = (6, 60)     # commands a sender may send per window (s)
GLOBAL_LIMIT = (40, 600)   # replies the BBS may send per window (s): airtime budget
MAX_PENDING = 3
MAX_PENDING_TOTAL = 50  # with open writing, a full queue stops new posts until moderation catches up
DAILY_POSTS = 10        # without moderation: radio posts a contact may publish per 24 h
DAILY_POSTS_TOTAL = 100
log = logging.getLogger("bbs")

MENU = ("BBS BeMeshLink. NEWS [p] messages, READ <n> [partie], POST <texte> (public), "
        "METEO [ville], RSS [source] [p]. {web}")
RSS_PAGE = 2


def cut(text, limit=REPLY_BYTES):
    data = text.encode()
    if len(data) <= limit:
        return text
    return data[:limit - 3].decode(errors="ignore") + "..."


def chunks(text, size=CHUNK_BYTES):
    data, out = text.encode(), []
    while data:
        piece = data[:size].decode(errors="ignore") or data[:4].decode(errors="ignore")
        out.append(piece)
        data = data[len(piece.encode()):]
    return out or [""]


def writer_match(sender, writers):
    """'*' opens writing to every contact; posts still need OUI and moderation."""
    return "*" in writers or any(len(w) >= 12 and w[:12] == sender[:12] for w in writers)


class Bbs:
    def __init__(self, store, writers=(), web="", replies_forced_off=False, clock=time.time, feeds=None, moderation=True):
        self.store = store
        self.moderation = moderation
        self.feeds = feeds
        self.writers = {w.strip().lower() for w in writers if w.strip()}
        self.web = web
        self.forced_off = replies_forced_off
        self.clock = clock
        # shortcut: rate windows live in memory and reset on restart; persist them if abuse appears.
        self.windows = defaultdict(deque)
        self.warned = set()

    def replies_on(self):
        return not self.forced_off and self.store.setting("radio_replies", "on") == "on"

    def _allow(self, key, limit, now):
        count, span = limit
        q = self.windows[key]
        while q and q[0] <= now - span:
            q.popleft()
        if len(q) >= count:
            return False
        q.append(now)
        return True

    def handle(self, sender, sender_ts, text, now=None):
        """Replies to send back to `sender` (a 6-byte public key prefix in hex) for one direct message."""
        now = now if now is not None else self.clock()
        sender = sender.lower()
        if not self.store.first_seen(f"{sender}:{sender_ts}:{text}", now):
            log.info("radio: duplicate ignored")
            return []
        if now - sender_ts > STALE_S:
            log.info("radio: stale message ignored")
            return []
        if not self.replies_on():
            log.info("radio: replies are off")
            return []
        replies = None
        if not self._allow(("sender", sender), SENDER_LIMIT, now):
            if sender in self.warned:
                return []
            self.warned.add(sender)
            replies = ["Trop de requêtes. Réessayez dans une minute."]
        else:
            self.warned.discard(sender)
        if not self._allow("global", GLOBAL_LIMIT, now):
            log.warning("radio: global reply budget reached")
            return []
        return [cut(r) for r in replies or self._command(sender, text.strip(), now)]

    def _command(self, sender, text, now):
        word, _, rest = text.partition(" ")
        word, rest = word.upper(), rest.strip()
        log.info("radio: command %s", word if word in {"MENU", "NEWS", "READ", "POST", "OUI", "NON", "METEO", "RSS"} else "?")
        if word in {"MENU", "AIDE", "HELP", "?"}:
            return [MENU.format(web=self.web)]
        if word == "NEWS":
            return [self._news(rest)]
        if word == "READ":
            return [self._read(rest)]
        if word == "POST":
            return [self._post(sender, rest, now)]
        if word in {"METEO", "MÉTÉO"}:
            return [self._weather(rest)]
        if word == "RSS":
            return [self._rss(rest)]
        if word == "OUI":
            return [self._confirm(sender, now)]
        if word == "NON":
            return ["Annulé." if self.store.take_draft(sender, CONFIRM_S, now) else "Rien à annuler."]
        return ["Commande inconnue. Envoyez MENU."]

    def _news(self, arg):
        page = int(arg) if arg.isdigit() and int(arg) > 0 else 1
        items = self.store.published(limit=PAGE + 1, offset=(page - 1) * PAGE)
        if not items:
            return "Aucun message." if page == 1 else "Plus rien. Envoyez NEWS."
        more = f" | NEWS {page + 1}" if len(items) > PAGE else ""
        width = (REPLY_BYTES - len(more.encode())) // min(len(items), PAGE) - 2
        lines = []
        for item in items[:PAGE]:
            mark = "!" if item["kind"] == "news" else ""
            flat = " ".join(item["body"].split())
            lines.append(cut(f"#{item['id']}{mark} {flat}", width))
        return " / ".join(lines) + more

    def _weather(self, arg):
        city = city_key(arg or "bruxelles")
        if not city:
            return "Ville inconnue. Villes : " + " ".join(CITIES)
        data = self.feeds.weather.get(city) if self.feeds else None
        return weather_line(city, data) if data else "Météo pas encore disponible, réessayez plus tard."

    def _rss(self, arg):
        words = arg.lower().split()
        sources = {name.lower(): name for name, _url in FEEDS}
        source = sources.get(words[0]) if words else None
        if source:
            words.pop(0)
        if len(words) > 1 or (words and not words[0].isdigit()):
            return "Usage : RSS [" + "|".join(sources) + "] [page]"
        page = int(words[0]) if words and int(words[0]) > 0 else 1
        items = [i for i in (self.feeds.items if self.feeds else []) if source in (None, i["source"])]
        items = items[(page - 1) * RSS_PAGE:page * RSS_PAGE + 1]
        command = "RSS " + (source.lower() + " " if source else "")
        if not items:
            return "Aucun titre." if page == 1 else f"Plus rien. Envoyez {command.strip()}."
        more = f" | {command}{page + 1}" if len(items) > RSS_PAGE else ""
        width = (REPLY_BYTES - len(more.encode())) // min(len(items), RSS_PAGE) - 2
        return " / ".join(cut(f"{i['source']}: {i['title']}", width) for i in items[:RSS_PAGE]) + more

    def _read(self, arg):
        parts = arg.split()
        if not parts or not parts[0].lstrip("#").isdigit():
            return "Usage : READ <n> [partie]"
        item = self.store.post(int(parts[0].lstrip("#")))
        if not item:
            return "Message introuvable."
        pieces = chunks(" ".join(item["body"].split()))
        part = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
        if not 1 <= part <= len(pieces):
            return f"Partie inconnue : 1 à {len(pieces)}."
        head = f"#{item['id']}" + (f" {part}/{len(pieces)}" if len(pieces) > 1 else "")
        return f"{head} {pieces[part - 1]}"

    def _post(self, sender, body, now):
        if not writer_match(sender, self.writers):
            log.info("radio: post refused, sender not authorized")
            return "Écriture réservée aux contacts autorisés."
        body = " ".join(body.split())
        if not body:
            return "Usage : POST <texte>"
        refused = self._full(sender, now)
        if refused:
            return refused
        self.store.set_draft(sender, body, now)
        when = "après modération" if self.moderation else "dès confirmation"
        return f"Attention : ce texte sera PUBLIC (web et radio) {when}. Répondez OUI pour confirmer ou NON pour annuler (5 min)."

    def _full(self, sender, now):
        if self.moderation:
            if self.store.pending_count(sender) >= MAX_PENDING:
                return f"Déjà {MAX_PENDING} messages en modération. Réessayez plus tard."
            if self.store.pending_count() >= MAX_PENDING_TOTAL:
                return "File de modération pleine. Réessayez plus tard."
            return None
        since = now - 86400
        if self.store.radio_posts_since(since, sender) >= DAILY_POSTS:
            return f"Limite de {DAILY_POSTS} messages par 24 h atteinte."
        if self.store.radio_posts_since(since) >= DAILY_POSTS_TOTAL:
            return "Limite du BBS atteinte pour aujourd'hui. Réessayez demain."
        return None

    def _confirm(self, sender, now):
        if not writer_match(sender, self.writers):
            return "Écriture réservée aux contacts autorisés."
        body = self.store.take_draft(sender, CONFIRM_S, now)
        if not body:
            return "Rien à confirmer. Envoyez POST <texte>."
        refused = self._full(sender, now)
        if refused:
            return refused
        if self.moderation:
            self.store.add_post("board", body, "radio", "pending", sender=sender, now=now)
            log.info("radio: post queued for moderation")
            return "Merci. Message reçu : il sera publié après modération."
        post_id = self.store.add_post("board", body, "radio", "published", sender=sender, now=now)
        log.info("radio: post published")
        return f"Publié : message #{post_id}. Lisez-le avec READ {post_id}."
