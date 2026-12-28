"""Search in the whole site: its documents (method, glossary, how-tos, the texts of every view and page, API, privacy, README,
model notes, changelog), the answers the owner wrote to visitors and approved (support.py), and in a second index the cards
of its current data (live.py).

Hybrid of BM25 (pure Python, always there) and embedding similarity (the optional fastembed runtime, a small
multilingual model run on this machine), merged by reciprocal rank. Only the vectors are stored, in the project's
database, keyed by the hash of what they embed: a new version or analysis embeds what changed only.
The search is exact, in memory: about 2500 chunks today, and still a few milliseconds at tens of thousands.
"""
from __future__ import annotations

import html
import json
import math
import re
import sys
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
ALL = ("fr", "nl", "en")
WEIGHT = {"changelog": 0.5, "api": 0.8, "model": 0.8, "view": 0.9}      # seldom what the reader asks
FRENCH_ONLY = {"readme": 0.6, "model": 0.6}                # for a reader of another language
NEWS = "Nouveautés du site, dernière version · Nieuw op de site, laatste versie · What is new on the site, last version"
REPOSITORY = "https://github.com/0xmagicduck/bemeshlink.app/blob/main/"
# Dutch writes as one word what the texts say in two, or in English (the method has no Dutch version)
DUTCH = {"gezondheidsscore": "score health", "netwerkscore": "score health", "dekkingskaart": "dekking kaart coverage map", "berekend": "computed",
         "berekening": "computed", "betrouwbaarheid": "reliability", "veerkracht": "resilience", "dekking": "coverage", "uitgevallen": "down",
         "bereik": "range coverage", "verkeer": "traffic", "stilte": "silence"}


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


def _markdown(source, path):
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []       # an installed package ships neither README nor changelog
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    out = []
    for part in re.split(r"^(?=#{1,4} )", text, flags=re.M):
        head, _, body = part.partition("\n")
        if head.startswith("#") and body.strip():
            out += _chunks(source, head.lstrip("# ").replace("`", ""), re.sub(r"[*`|]|^#+ ", " ", body, flags=re.M),
                           REPOSITORY + path.relative_to(ROOT).as_posix() + _anchor(head.lstrip("#")), ALL)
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
    from ..support import active as support_active
    cfg = cfg or DEFAULT_CONFIG
    views = json.loads(Path(__file__).with_name("views.json").read_text(encoding="utf-8"))
    from .. import channels, feedback, images, mynode, repeaters
    secondary = {"flash": (FLASH_PAGES, True), "solar": (SOLAR_PAGES, True), "tropo": (TROPO_PAGES, cfg["tropo"]["enabled"] is True), "node": (mynode.PAGES, cfg["privacy"]["self_service"] is True),
                 "channels": (channels.PAGES, cfg["channels"]["enabled"] is True),
                 "feedback": ({lang: path for path, lang in feedback.PAGES.items()}, environ.get("BEMESH_FEEDBACK") == "1"),
                 "images": ({lang: path for path, lang in images.PAGES.items()}, environ.get("BEMESH_IMAGES") == "1"),
                 "repeater": ({lang: path for path, lang in repeaters.PAGES.items()}, repeaters.active(cfg))}
    served = {None: True, "node": cfg["privacy"]["self_service"] is True, "repeater": repeaters.active(cfg), "support": support_active(cfg)}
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
    changelog = _markdown("changelog", ROOT / "CHANGELOG.md")
    latest = next((c["title"] for c in changelog if c["title"][:1].isdigit()), None)
    # the last version is asked for by the words of a visitor, not by its number
    out += [{**c, "source": "news", "hash": sha256(f"{NEWS}\n{c['text']}".encode()).hexdigest(), "title": NEWS} for c in changelog if c["title"] == latest][:4]
    return out + _markdown("readme", ROOT / "README.md") + _markdown("model", ROOT / "docs" / "modele-production.md") + changelog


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
        if lang == "nl":
            query += "".join(" " + DUTCH[w] for w in re.findall(r"\w+", query.casefold()) if w in DUTCH)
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
        found = [i for i, _ in sorted(merged.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]
        best = max((rankings[0][i] for i in found), default=0) or 1.0
        return [{**self.chunks[i], "match": rankings[0][i] / best} for i in found]
