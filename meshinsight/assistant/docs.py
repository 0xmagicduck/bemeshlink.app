"""Search in the whole site: its documents (method, glossary, how-tos, the texts of every view and page, API, privacy, README
and guides of docs/, model notes, changelog), MeshCore's own (the folder meshcore/, unchanged copies with their licence), the answers the owner wrote
to visitors and approved (support.py), and in a second index the cards of its current data (live.py).

Hybrid of BM25 (pure Python, always there) and embedding similarity (the optional fastembed runtime, a small
multilingual model run on this machine), merged by reciprocal rank. Only the vectors are stored, in the project's
database, keyed by the hash of what they embed: a new version or analysis embeds what changed only.
The search is exact, in memory: about 2300 chunks today, and still a few milliseconds at tens of thousands.
"""
from __future__ import annotations

import html
import json
import math
import re
import sys
import unicodedata
from array import array
from collections import Counter
from hashlib import sha256
from os import environ
from pathlib import Path
from threading import Lock

from ..config import DEFAULT_CONFIG
from ..render import FLASH_PAGES, LANGUAGES, PRIVACY_PAGES, SOLAR_PAGES, TROPO_PAGES, WEB, _content, node_erasure, node_repeater, privacy_values, repeater_scanner
from .tools import fold

ROOT = Path(__file__).resolve().parent.parent.parent
CHUNK = 480         # characters: about the 128 tokens the embedding model reads
WHOLE = 2500        # characters of a section of MeshCore's documents that is given whole: a procedure without its first steps is no help
ALL = ("fr", "nl", "en")
WEIGHT = {"changelog": 0.5, "api": 0.8, "model": 0.8, "view": 0.9, "meshcore": 0.75}      # seldom what the reader asks, or written for the whole world
FRENCH_ONLY = {"readme": 0.6, "model": 0.6}                # for a reader of another language
NEWS = "Nouveautés du site, dernière version · Nieuw op de site, laatste versie · What is new on the site, last version"
# the guides of docs/ for visitors, contributors and operators. Out of the search: the studies, and the owner's own guides
GUIDES = ("installation", "tableau-de-bord", "methode", "score", "validation", "wardriving", "terrain", "performances", "api", "licences-tierces")
REPOSITORY = "https://github.com/0xmagicduck/bemeshlink.app/blob/main/"
# docs/ of github.com/meshcore-dev/MeshCore at commit 0ec908371c9e (10 December 2026), without what is for developers
MESHCORE = {"faq": "MeshCore FAQ", "cli_commands": "MeshCore CLI", "companion_cli": "MeshCore companion CLI"}
# Dutch writes as one word what the texts say in two, or in English (the method has no Dutch version); MeshCore's documents are in English only
ENGLISH = {"nl": {"gezondheidsscore": "score health", "netwerkscore": "score health", "dekkingskaart": "dekking kaart coverage map", "berekend": "computed",
                  "berekening": "computed", "betrouwbaarheid": "reliability", "veerkracht": "resilience", "dekking": "coverage", "uitgevallen": "down",
                  "bereik": "range coverage", "verkeer": "traffic", "stilte": "silence", "bijwerken": "update", "updaten": "update", "draadloos": "over the air OTA",
                  "via de radio": "over the air OTA", "klok": "clock", "zendkracht": "transmit power", "zendvermogen": "transmit power", "doof": "deaf"},
           "fr": {"mettre à jour": "update", "mise à jour": "update", "sans fil": "over the air OTA", "par radio": "over the air OTA", "horloge": "clock", "l’heure": "clock",
                  "l'heure": "clock", "puissance": "transmit power", "sourd": "deaf"}}


LINKED = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
CODE = re.compile(r"(^[ \t]*```.*?^[ \t]*```|`[^`\n]+`)", re.M | re.S)
FENCE = re.compile(r"^[ \t]*```.*$", re.M)


def _split(text):
    """Pieces of at most CHUNK characters, cut between sentences."""
    pieces, current = [], ""
    for sentence in re.split(r"(?<=[.!?;:])\s+|\n+", text):
        while len(sentence) > CHUNK:
            cut = sentence.rfind(" ", 0, CHUNK)
            cut = cut if cut > 0 else CHUNK
            pieces += [current] if current else []
            current, sentence = sentence[:cut], sentence[cut:].strip()
        if len(current) + len(sentence) + 1 > CHUNK:
            pieces.append(current)
            current = ""
        current = f"{current} {sentence}".strip()
    return [p for p in (*pieces, current) if len(p) > 20]


def _chunks(source, title, text, href, langs):
    text = re.sub(r"[ \t]+", " ", text).strip()
    return [{"source": source, "title": title, "text": piece, "href": href, "langs": langs,
             "hash": sha256(f"{title}\n{piece}".encode()).hexdigest()} for piece in _split(text)]


def _anchor(title):
    """The anchor GitHub gives a heading."""
    return "#" + re.sub(r"[^\w\- ]", "", title.strip().lower()).replace(" ", "-")


def _slug(title):
    """The anchor docs.meshcore.io gives a heading (python-markdown)."""
    title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    return re.sub(r"[-\s]+", "-", re.sub(r"[^\w\s-]", "", title).strip().lower())


def _sections(text):
    """[heading, body] of each part of a Markdown text. A line of code that begins with # is no heading."""
    out, code = [], False
    for line in text.splitlines(keepends=True):
        code ^= line.lstrip().startswith("```")
        if not code and re.match(r"#{1,4} ", line):
            out.append([re.sub(r"[`*]|^#+ |\n", "", LINKED.sub(r"\1", line)), ""])
        elif out:
            out[-1][1] += line
    return out


def _prose(body):
    """Without the marks of Markdown, but with every character of the code: a command is copied as it is written."""
    out = []
    for i, part in enumerate(CODE.split(LINKED.sub(r"\1", re.sub(r"(?m)^\s*- \[[^\]]*\]\(#.*$", "", body)))):        # without the table of contents
        out.append(FENCE.sub("", part) if i % 2 else re.sub(r"(?m)^[ \t|:-]*-{3}[ \t|:-]*$|[*|]|^#+ ", " ", part))
    return "".join(out)


def _read(path):
    try:
        return _sections(path.read_text(encoding="utf-8"))
    except OSError:
        return []       # an installed package ships neither README, docs/ nor changelog


def _markdown(source, path, name=""):
    """``name``: of the document, where its headings do not say what they are about."""
    return [chunk for head, body in _read(path)
            for chunk in _chunks(source, name + head, _prose(body), REPOSITORY + path.relative_to(ROOT).as_posix() + _anchor(head), ALL)]


def _meshcore():
    out = []
    for name, title in MESHCORE.items():
        for head, body in _read(Path(__file__).with_name("meshcore") / f"{name}.md"):
            chunks = _chunks("meshcore", f"{title}: {re.sub(r'^[0-9.]+ (Q: )?', '', head)}", _prose(body), f"https://docs.meshcore.io/{name}/#{_slug(head)}", ALL)
            whole = re.sub(r"[ \t]+", " ", _prose(body)).strip()
            out += [{**chunk, "whole": whole} for chunk in chunks] if len(whole) <= WHOLE else chunks
    return out


def _strip(fragment):
    fragment = re.sub(r"</(?:p|li|dd|dt|h\d|ul|dl)>", "\n", fragment)
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def _html(source, page, href, langs):
    """One group of chunks per heading; a heading with an id gives the link its anchor."""
    out = []
    for part in re.split(r"(?=<h[23])", page)[1:]:
        head = re.match(r'<h[23](?: id="([\w-]+)")?[^>]*>(.*?)</h[23]>', part, re.S)
        if head:
            anchor = f"#{head[1]}" if head[1] and not href.startswith("#") else ""
            out += _chunks(source, _strip(head[2]).strip(), _strip(part[head.end():]), href + anchor, langs)
    return out


def corpus(cfg=None):
    """Every passage; the privacy page is read as this site publishes it, with the periods and contacts of ``cfg``."""
    def read(name):
        return (WEB / name).read_text(encoding="utf-8")
    out = _html("method", read("method.fr.html"), "#method", ("fr",)) + _html("method", read("method.en.html"), "#method", ("en", "nl"))
    pages = json.loads(Path(__file__).with_name("pages.json").read_text(encoding="utf-8"))
    from .. import team
    from ..support import active as support_active, settings as support_settings
    cfg = cfg or DEFAULT_CONFIG
    views = json.loads(Path(__file__).with_name("views.json").read_text(encoding="utf-8"))
    from .. import channels, feedback, images, mynode, repeaters
    secondary = {"flash": (FLASH_PAGES, True), "solar": (SOLAR_PAGES, True), "tropo": (TROPO_PAGES, cfg["tropo"]["enabled"] is True), "node": (mynode.PAGES, cfg["privacy"]["self_service"] is True),
                 "channels": (channels.PAGES, cfg["channels"]["enabled"] is True),
                 "feedback": ({lang: path for path, lang in feedback.PAGES.items()}, environ.get("BEMESH_FEEDBACK") == "1"),
                 "images": ({lang: path for path, lang in images.PAGES.items()}, environ.get("BEMESH_IMAGES") == "1"),
                 "repeater": ({lang: path for path, lang in repeaters.PAGES.items()}, repeaters.active(cfg))}
    phone = team.active(cfg) and team.settings(cfg)["phone"]["number"]
    served = {None: True, "node": cfg["privacy"]["self_service"] is True, "repeater": repeaters.active(cfg),
              "support": support_active(cfg) and not team.active(cfg), "team": team.active(cfg), "phone": bool(phone)}      # who answers there
    for lang in LANGUAGES:
        words = {} if lang == "en" else json.loads(read(f"{lang}.json"))
        def tr(text, words=words):
            return words.get(text, text)
        for _, title, texts in pages["help"]:
            out += _chunks("glossary", tr(title), " ".join(map(tr, texts)), "#help", (lang,))
        for title, texts in pages["join"]:
            out += _chunks("join", tr(title), " ".join(map(tr, texts)), "#join", (lang,))
        out += _chunks("join", tr("Radio settings used in the region"), f"{pages['radio']}.", "#join", (lang,))
        out += _chunks("join", tr("#BEmesh repeater settings"), " · ".join(pages["commands"]), "#join", (lang,))
        for page in pages["support"]:
            if served[page.get("if")]:
                out += _chunks("howto", *page[lang], (lang,))
        for view, texts in views.items():
            title = tr(texts[0])
            for text in texts[1:]:
                out += _chunks("view", title, tr(text), "#" + view, (lang,))
        for name, (addresses, on) in secondary.items():
            if on:
                title, lead, content = _content(name, lang, {"__ERASE__": node_erasure(lang, cfg), "__REPEATER__": node_repeater(lang, cfg), "__SCANNER__": repeater_scanner(lang, cfg), "__DAYS__": f"{cfg['channels']['days']:g}"})
                out += _chunks("page", title, lead + "\n" + _strip(re.sub(r"<(script|style)\b.*?</\1>", "", content, flags=re.S)), addresses[lang], (lang,))
        values = privacy_values(lang, cfg)
        out += _html("privacy", re.sub(r"\{\{(\w+)\}\}", lambda m, values=values: values[m[1]], read(f"privacy.{lang}.html")), PRIVACY_PAGES[lang], (lang,))
    from ..api import openapi
    french = json.loads(read("api.fr.json"))
    for path, methods in openapi()["paths"].items():
        title = methods["get"]["summary"]
        out += _chunks("api", f"GET {path}", french.get(title, title), "api.html", ("fr",))
        out += _chunks("api", f"GET {path}", title, "api.en.html", ("en", "nl"))
    # what this server does not have is not spoken of: each passage about it says its name
    silent = [word for word, on in (("igne téléphonique", phone), ("Telegram", support_active(cfg) and support_settings(cfg)["telegram"]),
                                  ("ecrétariat", support_active(cfg) and support_settings(cfg)["telegram"] and support_settings(cfg)["secretary"] and team.active(cfg)),
                                  *((word, team.active(cfg) and team.workspace(cfg)) for word in ("endez-vous avec l’éditeur", "quipe IA dans Google Workspace"))) if not on]
    def told(chunks):
        return [c for c in chunks if not any(word in c["title"] + c["text"] for word in silent)]
    changelog = told(_markdown("changelog", ROOT / "CHANGELOG.md"))
    latest = next((c["title"] for c in changelog if c["title"][:1].isdigit()), None)
    # the last version is asked for by the words of a visitor, not by its number
    out += [{**c, "source": "news", "hash": sha256(f"{NEWS}\n{c['text']}".encode()).hexdigest(), "title": NEWS} for c in changelog if c["title"] == latest][:4]
    guides = [chunk for path in (ROOT / "README.md", *(ROOT / "docs" / f"{name}.md" for name in GUIDES)) for chunk in _markdown("readme", path)]
    return (out + told(guides) + _markdown("readme", ROOT / "docs" / "home-assistant.md", "Home Assistant : ")
            + _markdown("model", ROOT / "docs" / "modele-production.md") + _meshcore() + changelog)


def answer_chunks(rows):
    """The known answers of support.py. Without a link, and found from the three languages."""
    return [chunk for row in rows for chunk in _chunks("answer", row["question"], row["answer"], "", ALL)]


STOP = set("a au aux avec ce ces dans de des du elle en est et il je la le les leur mais me mon ne nous on ou par pas pour qu que qui sa se "
           "ses son sur un une vous comment quel quelle quoi the an and are as at be by do does for from how i in is it my of on or that "
           "this to combien temps beaucoup much many hoeveel veel what when where which why with you your een het van op te dat die voor met niet hoe wat waar mijn ik zijn aan of".split())


def words(text):
    # shortcut: cutting words at 7 letters stands in for a stemmer in three languages; use a real one if recall suffers
    return [w[:7] for w in re.findall(r"[a-z0-9]+", fold(text)) if w not in STOP and len(w) > 1]


class Embedder:
    """fastembed, from its local cache only: production never downloads a model on its own."""

    def __init__(self, name, download=False):
        from fastembed import TextEmbedding
        self.name = name
        self.model = TextEmbedding(model_name=name, cache_dir=environ.get("MESHINSIGHT_EMBED_CACHE") or None,
                                   local_files_only=not download, threads=2)
        self.lock = Lock()

    def __call__(self, texts):
        with self.lock:
            found = [[float(v) for v in vector] for vector in self.model.embed(texts, batch_size=32)]
        out = []
        for vector in found:
            size = math.sqrt(sum(v * v for v in vector)) or 1.0
            out.append(array("f", (v / size for v in vector)))
        return out


class Docs:
    def __init__(self, chunks=None, cfg=None, answers=()):
        self.chunks = corpus(cfg) + answer_chunks(answers) if chunks is None else chunks
        counts = [Counter(words(c["title"] + " " + c["title"] + " " + c["text"])) for c in self.chunks]
        self.lengths = [sum(c.values()) for c in counts]
        self.mean = sum(self.lengths) / max(1, len(counts))
        self.postings = {}
        for i, found in enumerate(counts):
            for word, n in found.items():
                self.postings.setdefault(word, []).append((i, n))
        self.embed, self.matrix = None, None

    def index(self, store, embed, shelf=""):
        """Load the stored vectors, embed what changed, and switch the hybrid search on. Returns how many were new.
        ``shelf`` keeps two indexes apart in the store: each drops the vectors it no longer uses."""
        kept = {c["hash"] for c in self.chunks}
        known = store.vectors(embed.name + shelf)
        missing = {c["hash"]: f"{c['title']}. {c['text']}" for c in self.chunks if c["hash"] not in known}
        fresh = dict(zip(missing, embed(list(missing.values())))) if missing else {}
        store.save_vectors(embed.name + shelf, fresh, kept)
        known.update(fresh)
        rows = [known[c["hash"]] for c in self.chunks]
        try:
            import numpy
            self.matrix = numpy.array([numpy.frombuffer(row, dtype="f") for row in rows])
        except ImportError:
            self.matrix = rows
        self.embed = embed
        return len(fresh)

    def _bm25(self, query):
        scores = Counter()
        for word in set(words(query)):
            rows = self.postings.get(word, ())
            idf = math.log(1 + (len(self.chunks) - len(rows) + 0.5) / (len(rows) + 0.5))
            for i, n in rows:
                scores[i] += idf * n * 2.2 / (n + 1.2 * (0.25 + 0.75 * self.lengths[i] / self.mean))
        return scores

    def _similar(self, query):
        vector = self.embed([query])[0]
        if isinstance(self.matrix, list):
            return {i: sum(a * b for a, b in zip(row, vector)) for i, row in enumerate(self.matrix)}
        import numpy
        return dict(enumerate((self.matrix @ numpy.frombuffer(vector, dtype="f")).tolist()))

    def search(self, query, lang="en", limit=5, near=0.0):
        """The best passages; ``match`` is how well the words of one match, against the best of them. ``near``: the least
        similarity that counts for the vectors."""
        query += "".join(" " + english for said, english in ENGLISH.get(lang, {}).items() if re.search(rf"\b{said}\b", query, re.I))
        rankings = [self._bm25(query)]
        if self.embed is not None:
            try:
                rankings.append(self._similar(query))
            except Exception as exc:        # the search must answer: BM25 alone is the fallback
                print(f"Assistant: embedding search failed, words only ({type(exc).__name__})", file=sys.stderr)
        merged = Counter()
        for scores, least in zip(rankings, (0, near)):
            allowed = [i for i in scores if lang in self.chunks[i]["langs"] and scores[i] > least]
            for rank, i in enumerate(sorted(allowed, key=lambda i: (-scores[i], i))[:40]):
                source = self.chunks[i]["source"]
                merged[i] += WEIGHT.get(source, 1.0 if lang == "fr" else FRENCH_ONLY.get(source, 1.0)) / (20 + rank)
        first = {}      # a section that is given whole counts once
        for i, _ in sorted(merged.items(), key=lambda kv: (-kv[1], kv[0])):
            first.setdefault(self.chunks[i].get("whole", i), i)
        found = list(first.values())[:limit]
        best = max((rankings[0][i] for i in found), default=0) or 1.0
        return [{**self.chunks[i], "match": rankings[0][i] / best} for i in found]
