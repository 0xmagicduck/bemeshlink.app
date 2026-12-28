"""The read-only tools the model may call, over the published snapshot only.

Everything is read through ``api.Snapshot``, so what the site does not publish cannot reach the model.
Names in the results were broadcast by radio by anyone: they are cleaned, shortened and always sent as
JSON values. A repeater is given by the first characters of its key ("ref"), which the page turns back
into a link; the definitions below never change at run time, or the prompt cache would be lost.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from .. import history
from ..api import APIError, history_data, neighbours, reach_data
from ..geo import haversine_km
from ..pages import CHECKS, cause_text
from ..privacy import redact
from ..render import followed_out
from ..summary import silent_from

LIVE_NEAR = 0.55         # cosine similarity under which a card that shares no word with the question is noise
MAX_RESULT = 6000       # characters of one tool result
NAME = 48
AREAS = ("be", "be-bru", "be-vlg", "be-van", "be-vbr", "be-vov", "be-vwv", "be-vli",
         "be-wal", "be-wbr", "be-wht", "be-wlg", "be-wlx", "be-wna")
DOWN = ("down", "likely-down")
PLACES = json.loads(Path(__file__).with_name("places.json").read_text(encoding="utf-8"))
MARKUP = re.compile(r"[<>`\[\]{}|]")
AREA = {"type": "string", "enum": list(AREAS),
        "description": "be = whole country; be-bru Brussels; be-vlg Flanders (be-van Antwerp, be-vbr Flemish Brabant, be-vov East "
                       "Flanders, be-vwv West Flanders, be-vli Limburg); be-wal Wallonia (be-wbr Walloon Brabant, be-wht Hainaut, "
                       "be-wlg Liège, be-wlx Luxembourg, be-wna Namur)"}


def _tool(name, description, **properties):
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}}


TOOLS = [
    _tool("area_state", "Health score of the country, a region or a province: state today, how the network is built, followed repeaters in service, value and range of each pillar, evidence, alert. "
          "Use it for 'how is Flanders doing', 'why is the score low', 'compare provinces' (call it once with be: it lists every area).", area=AREA),
    _tool("incidents", "Followed repeaters out of service or quieter than usual now, the most important first, with how long each has been silent, what else was seen "
          "at that moment (seen), whom it cuts off and what its owner can check; or the outages of the last 7 days that ended. "
          "silent_h counts from the last sign of life, last_sign says what it was.", area=AREA,
          state={"type": "string", "enum": ["down", "quiet", "ended"], "description": "down = under way now; quiet = uncertain now; ended = over, the latest to return first"}),
    _tool("hour", "One past hour of the last 7 days: repeaters out then, outages that began, relays and transmitting time against the usual for that hour. "
          "Use it for 'what happened last night', 'was it down on Saturday at 20 h'.",
          at={"type": "string", "description": "Belgian local time, YYYY-MM-DD HH, counted back from analysis_of in the digest"}),
    _tool("find_relays", "Find repeaters by part of their name, by the first characters of their key, or near a Belgian municipality. Returns the ref the "
          "other tools need. Use it first whenever the user names a repeater or a place.",
          query={"type": "string", "description": "A name fragment (BE-NAM, Middelheim), a hexadecimal key prefix, a municipality (Liège, Gent) or a postcode"}),
    _tool("relay", "One repeater: state, silence, traffic, availability over 7 and 30 days, recent outages, clock, strongest neighbours, "
          "nodes it alone connects, and the community settings it does not follow.",
          ref={"type": "string", "description": "The ref returned by another tool, for example 845452b9"}),
    _tool("weak_points", "Where the network gets stuck or is fragile, and what would help most.",
          kind={"type": "string", "enum": ["single_points", "busy", "channel", "upgrades", "new_sites", "findings"],
                "description": "single_points = weak points, repeaters that alone hold others; busy = closest to the legal airtime; channel = how full the channel "
                               "is per province, and the worst hours of the week; upgrades = existing repeaters "
                               "where a better antenna helps most; new_sites = best places for a new repeater, or the best one in an area; findings = every finding of the analysis"},
          area=AREA),
    _tool("between_areas", "Do the messages of one province reach the others: share of the messages sent there that an observer of each other province received in 24 h, "
          "and the other way round. Needs a province or Brussels.", area=AREA),
    _tool("traffic", "Messages and relays of the last 24 hours, hour by hour, compared with usual, packet types, hops and path hash sizes."),
    _tool("reach", "Predicted chance that a radio at a place reaches the network, in the street, at a window and with a roof antenna, "
          "and the repeaters it would use.",
          place={"type": "string", "description": "A Belgian municipality, a postcode, or 'latitude,longitude' in degrees"}),
    _tool("tropo", "Tropo (tropospheric propagation, ducting: the air carries radio far beyond the usual range): index forecast for three days, strongest "
          "moment, each day of the last week, and the unusual links beyond 60 km heard. About 40 is normal air. A tendency; the coverage map does not use it.",
          place={"type": "string", "description": "A Belgian municipality, a postcode or 'latitude,longitude'; 'be' for the whole country"}),
    _tool("compare", "Score, pillars and areas now against an earlier moment, and availability figures of the week.",
          period={"type": "string", "enum": ["1h", "6h", "24h", "72h", "7d"]}),
    _tool("search_site", "Search the whole site by meaning. passages: its documents (method, glossary, every view and page, joining, radio settings, Home Assistant, API, "
          "privacy, changelog) and, with source meshcore, MeshCore's own documentation (app, firmware, radios; MeshCore CLI = repeater or room, companion CLI = the carried "
          "radio): for Belgian radio settings and regions the site's win. live: its current data as cards with today's figures: repeaters, "
          "observers, areas, findings, best sites, and the figures of the Radio, Validation, Wardriving, Packets, Quality and Planner views.",
          query={"type": "string", "description": "What to look for, in the user's language"}),
    _tool("offer_human", "Show the visitor your draft of a request to support, for them to read, correct and send. Sends nothing by itself. "
          "Use it when the visitor asks for support or a person, when the tools did not settle a question about the network or the site, or when only the owner can act.",
          category={"type": "string", "enum": ["help", "data", "privacy", "account", "security", "other"],
                    "description": "help = using the site or a radio; data = wrong or missing data about the network; privacy = personal data or legal "
                                   "request; account = volunteer machine, upload key or access; security = a vulnerability or abuse"},
          summary={"type": "string", "description": "The request in the visitor's own voice (first person) and language, two to four sentences: what they "
                                                    "want (a person, if they asked for one), what was already tried. Only facts of this conversation, no personal data they did not write"}),
]
# a status line per tool, shown while it runs (frontend/src/views/ask translates the keys)
NAMES = tuple(tool["name"] for tool in TOOLS)
CATEGORIES = tuple(TOOLS[-1]["input_schema"]["properties"]["category"]["enum"])       # of a support request
MAX_SUMMARY = 1000


def printable(text, instead=""):
    """Without what a reader cannot see: control, direction and format characters, invisible tags, lone surrogates."""
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") else instead for c in text)


def clean(value, limit=NAME):
    """Text that came from a radio: no control or direction characters, no markup, one line, short."""
    text = " ".join(MARKUP.sub(" ", printable(str(value or ""), " ")).split())
    return text[:limit - 1] + "…" if len(text) > limit else text


def fold(text):
    text = unicodedata.normalize("NFKD", str(text).casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def tokens(text):
    return re.findall(r"[a-z0-9]+", fold(text))


# town names in French, Dutch and English, then postcodes (Wikidata, CC0)
TOWNS = {}
for _names, _where in PLACES.items():
    for _name in _names.split("|"):
        TOWNS.setdefault(" ".join(tokens(_name)), (_names.split("|")[0], *_where))
AROUND = re.compile(r"^(?:(?:near|around|in|at|close to|province of|pres de|pres d|autour de|province de|province d|a|dans|bij|nabij|rond|in de buurt van|provincie) )+")


def locate(text):
    """(name, lat, lon) of a Belgian municipality, by name or postcode, or of written coordinates."""
    found = re.fullmatch(r"\s*(-?\d{1,2}(?:\.\d+)?)\s*[,; ]\s*(-?\d{1,3}(?:\.\d+)?)\s*", text)
    if found:
        return text.strip(), float(found[1]), float(found[2])
    wanted = " ".join(tokens(text))
    return TOWNS.get(wanted) or TOWNS.get(AROUND.sub("", wanted))


def comparable(score):
    """The score history computed as today's score is: an older method or other pillars gives figures one cannot compare."""
    rows = [h for h in score.get("history") or () if h.get("score") is not None]
    return [h for h in rows if (h.get("method"), set(h.get("pillars") or ())) == (rows[-1].get("method"), set(rows[-1].get("pillars") or ()))]


def _num(value, digits=1):
    return None if value is None else round(float(value), digits)


def tally(report, nodes):
    """The followed repeaters among ``nodes`` in the three groups every page counts, which add up (relays.ts, tally), and
    those heard too rarely to judge. Out of service means a declared outage: a new silence is still uncertain."""
    known = [n for n in nodes if n.get("status") != "retired"]
    followed = [n for n in known if n.get("measurable") is not False]
    out = {n["pk"] for n in outages(report)}
    down, up = sum(n["pk"] in out for n in followed), sum(n["status"] == "up" and n["pk"] not in out for n in followed)
    return {"followed": len(followed), "followed_up": up, "followed_down": down, "followed_uncertain": len(followed) - up - down,
            "heard_too_rarely_to_judge": len(known) - len(followed)}


def outages(report):
    """The repeaters counted out of service, as on every page (render.followed_out)."""
    return followed_out(report)


def counts(report):
    """How many repeaters are in each state. The site speaks of the followed ones: those heard often enough for an
    outage to show within a day (summary.py). A report made before that figure has none."""
    s = report.get("summary") or {}
    out = {"up": s.get("repeaters_up"), "in_service": s.get("repeaters_in_service"), "down_or_likely_down": s.get("repeaters_down"),
           "uncertain": s.get("repeaters_uncertain")}
    if s.get("repeaters_followed") is not None:
        # only these: totals with the rarely heard would contradict every page
        now, down = report["meta"]["generated"], outages(report)
        recent = sum(now - silent_from(n, now) < 86400 for n in down)
        out = {"followed": s["repeaters_followed"], "followed_up": s.get("repeaters_followed_up"), "followed_down": len(down),
               "followed_uncertain": max(0, s["repeaters_followed"] - (s.get("repeaters_followed_up") or 0) - len(down)),
               "heard_too_rarely_to_judge": s.get("repeaters_rarely_heard"), "down_silent_less_than_24h": recent, "down_silent_longer": len(down) - recent}
    return out


def part(score, key):
    """The score of the day's state ("now") or of how the network is built ("build")."""
    return (score.get(key) or {}).get("value")


def pace(node, window):
    """The relays per hour of the window, left out for a repeater silent all along: 0 is then no usual pace."""
    rate, gap = node.get("rate_h"), node.get("gap_h")
    return {} if rate is None or (gap is not None and gap >= window) else {"relays_per_hour_in_window": _num(rate, 2)}


class Tools:
    """The tools over one report. ``sources`` collects the links the page shows under the answer, ``handoff`` the request
    drafted for support; ``human``: requests are answered on this server."""

    def __init__(self, snapshot, docs=None, lang="en", human=False, live=None):
        """``live``: the index of the cards of this report (live.py)."""
        self.snapshot, self.docs, self.lang, self.live = snapshot, docs, lang, live
        self.report = snapshot.read()
        self.nodes = {n["pk"]: n for n in self.report.get("nodes") or ()}
        self.window = self.report["meta"].get("window_h") or 24
        self.sources, self.shown, self.hour, self.handoff, self.human = [], {}, None, None, human
        self.tz = history.zone((self.report.get("uptime") or {}).get("tz") or history.TZ)
        self.events = (self.report.get("incidents") or {}).get("items") or ()
        self.under_way = {i["pk"]: i for i in self.events if i["end"] is None}

    # --- naming ---

    @staticmethod
    def ref(pk):
        return pk[:8]

    def _who(self, pk, **more):
        node = self.nodes.get(pk) or {}
        return {"ref": self.ref(pk), "name": clean(node.get("name")) or "?", **more}

    def _region(self, area="be"):
        rows = [n for n in self.nodes.values() if n.get("region")]
        if area == "be" or area not in (self.report.get("areas") or {}):
            return rows
        areas = self.report["areas"]
        codes = {area} | {code for code, a in areas.items() if a.get("parent") == area}
        return [n for n in rows if n.get("area") in codes]

    def _ago(self, ts):
        return None if ts is None else _num(max(0.0, self.report["meta"]["generated"] - ts) / 3600)

    def _silence(self, n):
        """How long it gave no sign of life, and what the last sign was: its own advert is not a relay."""
        return {"silent_h": _num(n.get("gap_h")) if n.get("gap_h") is not None else self._ago(n.get("silent_since")),
                **({"last_sign": n["silent_basis"]} if n.get("silent_basis") else {}),
                **({"last_relay_h": self._ago(n["last_relay"])} if n.get("last_relay") else {}),
                **({"heard_too_rarely_to_judge": True} if n.get("measurable") is False else {})}

    def _area_name(self, code):
        a = (self.report.get("areas") or {}).get(code) or {}
        return a.get(f"name_{self.lang}") or a.get("name") or code

    def cite(self, href, label):
        if label not in (s["label"] for s in self.sources):
            self.sources.append({"href": href, "label": label})

    def actions(self):
        """The buttons the page may draw under the answer, at most three: only from what the tools really read."""
        out = []
        if (self.handoff or {}).get("category") == "privacy":
            own = ((self.report["meta"].get("region") or {}).get("node_page")) is True
            out += [{"do": "node"}] * own + [{"do": "privacy"}]
        if self.hour:
            out.append({"do": "hour", "at": self.hour})
        kinds = ("relay",) if len(self.shown) != 1 else ("relay", "incident", "watch") if any(self.ref(i["pk"]) in self.shown for i in self.events) else ("relay", "map", "watch")
        return (out + [{"do": kind, "ref": ref} for ref in self.shown for kind in kinds])[:3]

    # --- running ---

    def run(self, name, arguments):
        """The result as compact JSON text, never an exception: an error is told to the model."""
        try:
            if name not in NAMES or not isinstance(arguments, dict):
                raise ValueError("unknown tool")
            result = getattr(self, "do_" + name)(**arguments)
        except (APIError, ValueError, TypeError, KeyError) as exc:
            return json.dumps({"error": clean(exc, 200)}, ensure_ascii=False), True
        text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        while len(text) > MAX_RESULT:       # shorten the longest list rather than cut the JSON
            key = max((k for k, v in result.items() if isinstance(v, list) and v), key=lambda k: len(json.dumps(result[k])), default=None)
            if key is None:
                return json.dumps({"error": "result too large"}), True
            result[key] = result[key][:len(result[key]) * 3 // 4]
            result["shortened"] = True
            text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        return text, False

    # --- the tools ---

    def do_area_state(self, area):
        self.cite("#regions", "regions")
        areas, score = self.report.get("areas") or {}, self.report.get("score") or {}
        if area == "be":
            return {"area": "be", "score": score.get("value"), "range": score.get("ci"), "previous": score.get("prev"),
                    "state_today": part(score, "now"), "how_it_is_built": part(score, "build"), "repeaters": counts(self.report),
                    "pillars": [{"name": p["name"], "weight": p["weight"], "value": p["value"], "detail": p.get("detail")}
                                for p in score.get("pillars") or ()],
                    "areas": [{"area": code, "name": a["name"], "score": a["value"], "state_today": part(a, "now"), **tally(self.report, self._region(code)),
                               **({"alert": a["alert"]} if a.get("alert") else {})} for code, a in areas.items()]}
        a = areas.get(area)
        if a is None:
            raise ValueError("no such area in this snapshot")
        flow = ((self.report.get("traffic") or {}).get("areas") or {}).get(area) or {}
        return {"area": area, "name": a["name"], "parent": a.get("parent"), "score": a["value"], "range": a["ci"], "evidence": a.get("evidence"),
                "state_today": part(a, "now"), "how_it_is_built": part(a, "build"),
                "repeaters": tally(self.report, self._region(area)),
                **({"traffic_pct_of_usual": round(100 * flow["ratio"]), "traffic_low": bool(flow.get("low"))} if flow.get("ratio") is not None else {}),
                "alert": a.get("alert"),
                "pillars": {key: p.get("value") for key, p in (a.get("pillars") or {}).items()}, "country_score": score.get("value")}

    def _event(self, i):
        """What the record of an outage adds: what else was seen, whom it cuts off, what to check."""
        cause = i.get("cause") or {}
        return {**({"seen": cause_text(cause, "en")} if cause.get("code") not in (None, "unknown") else {}),
                **({"cuts_off": i["impact"]["n_cut"]} if (i.get("impact") or {}).get("n_cut") else {}),
                **({"to_check": CHECKS[i["action"]]["en"]} if i["end"] is None and i.get("action") in CHECKS else {})}

    def do_incidents(self, area, state):
        self.cite("#incidents" + ("" if area == "be" else "?area=" + area), "incidents")
        rows = self._region(area)
        if state == "ended":
            inside = {n["pk"] for n in rows}
            over = sorted((i for i in self.events if i["end"] is not None and i["pk"] in inside), key=lambda i: (-i["end"], i["pk"]))
            return {"area": area, "state": state, "total": len(over), "listed_by": "return", "repeaters": [
                self._who(i["pk"], ended_h_ago=self._ago(i["end"]), lasted_h=_num((i["end"] - (i["last"] or i["start"])) / 3600), area=i["area"], **self._event(i))
                for i in over[:20]]}
        out, order = {n["pk"] for n in outages(self.report)}, lambda n: (-(n.get("importance") or 0), n["pk"])
        followed = lambda n: n.get("measurable") is not False and n.get("status") != "retired" and (n["pk"] in out if state == "down" else n["pk"] not in out and n["status"] in (*DOWN, "uncertain"))
        found = sorted(filter(followed, rows), key=order)
        rare = [n for n in rows if n.get("measurable") is False and n.get("status") in (DOWN if state == "down" else ("uncertain",))]
        told = {"area": area, "state": state, "total": len(found), "listed_by": "importance",
                "repeaters": [self._who(n["pk"], status=n["status"], **self._silence(n), **pace(n, self.window), p_alive=_num(n.get("p_alive"), 2),
                                        importance=_num(n.get("importance"), 2), area=n.get("area"),
                                        **(self._event(self.under_way[n["pk"]]) if n["pk"] in self.under_way else {})) for n in found[:20]],
                "silent_but_heard_too_rarely_to_judge": len(rare)}
        groups = [g for g in (self.report.get("incidents") or {}).get("groups") or () if area in ("be", g["area"])]
        if groups and state == "down":
            told["fell_silent_together"] = [{"area": g["area"], "silent_h": self._ago(g["from"]), "repeaters": [self._who(pk) for pk in g["nodes"][:6]]} for g in groups[:4]]
        if area != "be":        # they could be in this area: the model may say so
            told["position_unknown"] = [self._who(n["pk"], **self._silence(n)) for n in self._region() if followed(n) and not n.get("area")][:8]
        return told

    def _local(self, ts):
        return datetime.fromtimestamp(ts, self.tz).strftime("%Y-%m-%d %H:%M")

    def do_hour(self, at):
        week = self.report.get("hours") or {}
        if not week.get("out"):
            raise ValueError("this analysis kept no record hour by hour")
        found = re.fullmatch(r"\s*(\d{4}-\d\d-\d\d)[ T](\d\d?)(?:[:h].*)?\s*", str(at))
        first, last = week["t0"], week["t0"] + (len(week["out"]) - 2) * 3600        # the hour under way is not over
        ts = int(datetime.strptime(f"{found[1]} {found[2]}", "%Y-%m-%d %H").replace(tzinfo=self.tz).timestamp()) if found else None
        if ts is None or not first <= ts <= last:
            raise ValueError(f"give an hour as YYYY-MM-DD HH, from {self._local(first)[:13]} to {self._local(last)[:13]}")
        k, self.hour = (ts - first) // 3600, ts
        self.cite(f"#incidents?at={ts}", "replay")
        air, usual = week["airtime_s"][k], ((self.report.get("bottlenecks") or {}).get("by_hour") or [None] * 24)[int(self._local(ts)[11:13])]
        if week["out"][k] is None:
            return {"hour": self._local(ts), "note": "nothing was collected during this hour: not measured, not zero"}
        out = sorted((i for i in self.events if (self.nodes.get(i["pk"]) or {}).get("measurable") is not False and (i["last"] or i["start"]) < ts + 3600 and (i["end"] is None or i["end"] > ts)),
                     key=lambda i: (-i["importance"], i["pk"]))
        return {"hour": self._local(ts), "followed_repeaters_with_a_record": week["known"][k], "out_of_service": week["out"][k], "outages_begun": week["started"][k],
                "relays": _num(week["relays"][k], 0), "packets": _num(week["packets"][k], 0),
                "airtime_vs_usual_at_that_hour": round(air / usual, 2) if air is not None and usual else None,
                "most_important_out": [self._who(i["pk"], area=i["area"], silent_since=self._local(i["last"] or i["start"]), back=i["end"] and self._local(i["end"])) for i in out[:8]]}

    def _brief(self, n, **more):
        return self._who(n["pk"], status=n.get("status"), area=n.get("area"), relays_24h=_num(n.get("relays_24h"), 0), **more)

    def do_find_relays(self, query):
        self.cite("#repeaters", "repeaters")
        query = str(query)[:80].strip()
        if not query:
            raise ValueError("empty query")
        wanted, parts = " ".join(tokens(query)), tokens(query)
        key = wanted.replace(" ", "").removeprefix("0x")

        def reduced(n):
            return " ".join(tokens(n.get("name") or ""))
        known = sorted((n for n in self.nodes.values() if n.get("type") in ("repeater", "room")),
                       key=lambda n: (not n.get("region"), n.get("status") == "retired", -(n.get("importance") or 0), n["pk"]))
        # separators and word order are not what a visitor remembers of a name; the name as written comes first
        named = [n for n in known if (parts and all(part in reduced(n) for part in parts)) or fold(query) in fold(n.get("name") or "")
                 or (len(key) >= 4 and n["pk"].startswith(key))]
        named.sort(key=lambda n: wanted not in reduced(n))
        out = {"query": clean(query), "matches": len(named), "repeaters": [self._brief(n) for n in named[:12]]}
        town = locate(query)
        if town:
            near = sorted(((haversine_km(town[1], town[2], n["lat"], n["lon"]), n) for n in known
                           if n.get("lat") is not None and n.get("lon") is not None and n.get("status") != "retired"), key=lambda t: (t[0], t[1]["pk"]))
            out["place"] = town[0]
            out["nearest"] = [self._brief(n, km=_num(km)) for km, n in near[:10]]
        elif not named:
            out["hint"] = "no repeater has this in its name, and it is not a Belgian municipality: ask for the spelling or the nearest town"
        return out

    def _resolve(self, ref):
        ref = str(ref).strip().lower()
        found = [pk for pk in self.nodes if pk.startswith(ref)] if re.fullmatch(r"[0-9a-f]{6,64}", ref) else []
        if len(found) != 1:
            raise ValueError("unknown ref: call find_relays first" if not found else "ambiguous ref: use more characters")
        return found[0]

    def do_relay(self, ref):
        pk = self._resolve(ref)
        n = self.nodes[pk]
        self.cite("#node=" + pk, clean(n.get("name")) or pk[:8])
        out = self._who(pk, type=n.get("type"), status=n.get("status"), area=n.get("area"), p_alive=_num(n.get("p_alive"), 2),
                        **self._silence(n), **pace(n, self.window), relays_1h=_num(n.get("relays_1h"), 0),
                        relays_24h=_num(n.get("relays_24h"), 0), observers=n.get("observers"), last_advert_h=_num(n.get("last_advert_h")),
                        importance=_num(n.get("importance"), 2), neighbours_count=n.get("degree"),
                        availability_7d_pct=_num(100 * n["up7"]) if n.get("up7") is not None else None,
                        availability_30d_pct=_num(100 * n["up30"]) if n.get("up30") is not None else None, outages_30d=n.get("incidents30"),
                        duty_cycle_24h_pct=_num(100 * n["duty_24h"], 2) if n.get("duty_24h") is not None else None,
                        range_even_chance_km=_num(n.get("range50_km")), handheld_range_km=_num(n.get("handheld50_km")))
        if n.get("outage_start"):
            out["outage_seen_h_ago"] = self._ago(n["outage_start"])
        if n.get("p_heard_24h") is not None:
            out["chance_heard_in_next_24h_pct"] = round(100 * n["p_heard_24h"])
        if pk in self.under_way:
            out.update({k: v for k, v in self._event(self.under_way[pk]).items() if k != "cuts_off"})
        out["cuts_off_if_down"] = [self._who(k) for k in (n.get("cuts_off") or ())[:8]]
        out["neighbours"] = [self._who(e["pk"], km=_num(e["d"]), snr_out=_num(e["snr_out"]), snr_in=_num(e["snr_in"]))
                             for e in neighbours(self.report, pk, 8)]
        clock = next((c for c in (self.report.get("clock") or {}).get("nodes", ()) if c.get("pk") == pk), None)
        if clock:
            out["clock"] = {"state": clock.get("category"), "reboots_7d": clock.get("reboots"), "last_reboot_h": clock.get("last_reboot_h")}
        checks = (((self.report.get("bemesh") or {}).get("nodes") or {}).get(pk) or {}).get("checks") or {}
        out["community_settings_to_fix"] = [name for name, (state, _) in checks.items() if state == "warn"]
        try:
            record = history_data(self.snapshot, pk)["data"]
        except APIError:
            record = None
        if record:
            now = self.report["meta"]["generated"]
            since = lambda i: i.get("last") or i["start"]       # an outage counts from the last sign of life
            out["recent_outages"] = [{"started_h_ago": self._ago(since(i)), "lasted_h": _num(((i.get("end") or now) - since(i)) / 3600), "over": bool(i.get("end"))}
                                     for i in (record.get("incidents") or ())[-6:]]
        if n.get("type") == "repeater":
            self.shown[self.ref(pk)] = True
        return out

    def do_weak_points(self, kind, area):
        rows, stuck = self._region(area), self.report.get("bottlenecks") or {}
        if kind == "single_points":
            self.cite("#map?fragile=1", "fragile")
            section = self.report.get("resilience") or {}
            impact = {pk: [] for pk in section.get("articulation_points") or ()} | (section.get("impact") or {})
            cut = sorted((n for n in rows if n["pk"] in impact), key=lambda n: (-len(impact[n["pk"]]), -(n.get("importance") or 0), n["pk"]))
            outside = sum(pk in self.nodes and not self.nodes[pk].get("region") for pk in impact)
            return {"area": area, "total": len(cut), **({"more_outside_the_country": outside} if area == "be" and outside else {}), "repeaters": [
                self._who(n["pk"], status=n["status"], cuts_off=len(impact[n["pk"]]), nodes=[clean(self.nodes.get(k, {}).get("name")) for k in impact[n["pk"]][:4]])
                for n in cut[:15]]}
        if kind == "busy":
            self.cite("#incidents?tab=stuck", "stuck")
            listed = [(b, self.nodes.get(b["pk"]) or {}) for b in stuck.get("busy") or ()] or [
                ({"pk": n["pk"], "duty_1h": n["duty_1h"], "duty_24h": n.get("duty_24h") or 0}, n) for n in sorted(rows, key=lambda n: (-(n.get("duty_1h") or 0), n["pk"])) if n.get("duty_1h")]
            inside = {n["pk"] for n in rows}
            return {"area": area, "legal_limit_pct": 10, "note": "observed lower bound; only the busiest are listed", "repeaters": [
                self._who(b["pk"], duty_24h_pct=_num(100 * b["duty_24h"]), duty_1h_pct=_num(100 * b["duty_1h"]), relays_1h=_num(n.get("relays_1h"), 0),
                          **({"alone_holds_others": True} if b.get("single") else {})) for b, n in listed if b["pk"] in inside][:12]}
        if kind == "channel":
            self.cite("#incidents?tab=stuck", "stuck")
            channel, codes = stuck.get("channel") or {}, {area} | {code for code, a in (self.report.get("areas") or {}).items() if a.get("parent") == area}
            if not channel:
                raise ValueError("the load of the channel is not measured in this analysis")
            return {"area": area, "note": "share of the time the channel is busy at the repeaters there, modelled from what the observers measure",
                    "median_load_pct": _num(100 * channel["median"]) if channel.get("median") is not None else None,
                    "provinces": [{"area": code, "load_pct": _num(100 * a["load"]) if a.get("load") is not None else None, "repeaters": a["repeaters"],
                                   **({"busiest_hour": self._local(a["peak"]["hour"]), "airtime_vs_median_hour": a["peak"]["ratio"]} if a.get("peak") else {})}
                                  for code, a in (channel.get("areas") or {}).items() if area == "be" or code in codes],
                    **({"worst_hours_of_the_week": [{"hour": self._local(h["t"]), "airtime_vs_median_hour": h["ratio"]} for h in stuck.get("worst_hours") or ()]} if area == "be" else {})}
        if kind == "findings":
            self.cite("#overview", "overview")
            return {"area": "be", "note": "whole country, not filtered by area", "findings": [{"severity": i.get("severity"), "title": clean(i.get("title"), 160), "detail": clean(i.get("detail"), 400)}
                                 for i in self.report.get("insights") or ()]}
        self.cite("#planner", "planner")
        plan, wanted = self.report.get("planner") or {}, {n["pk"] for n in rows}
        if kind == "upgrades":
            return {"area": area, "note": f"only the {len(plan.get('upgrades') or ())} best of the country are ranked: an empty list does not mean "
                                          "that nothing can be improved here", "repeaters": [
                self._who(u["pk"], residents_gained=u.get("coverage_people"), new_links=len(u.get("new_links") or ()), score=_num(u.get("score")))
                for u in plan.get("upgrades") or () if u["pk"] in wanted][:10]}
        # the planner lists the best sites of the whole country, and the best one of each province that has one
        codes = {area} | {code for code, a in (self.report.get("areas") or {}).items() if a.get("parent") == area}
        sites = (plan.get("greedy") or ())[:5] if area == "be" else [s for s in plan.get("provinces") or () if s.get("area") in codes]
        return {"area": area, "note": "best sites of the country" if area == "be" else "the best site of each province here; none when the planner finds none it can link",
                "sites": [{"lat": s["lat"], "lon": s["lon"], "residents_gained": s.get("coverage_people"), "links": s.get("n_links"), **({"area": s["area"]} if s.get("area") else {}),
                                         "near": self._who(s["links"][0][0], km=s["links"][0][2]) if s.get("links") else None}
                                        for s in sites]}

    def do_between_areas(self, area):
        reach = self.report.get("area_reach") or {}
        if not reach.get("pairs"):
            raise ValueError("nothing is measured between provinces in this analysis")
        if area not in reach["areas"]:
            raise ValueError("choose a province or Brussels, not a region or the country")
        self.cite(f"#incidents?tab=between&area={area}", "between")
        pairs = {(p["from"], p["to"]): p for p in reach["pairs"]}

        def way(sender, receiver):
            there = reach["areas"][receiver]
            if not there["measured"]:
                return {"not_measured": "its observers hear too little" if there["reason"] == "deaf" else "no observer there"}
            pair, told = pairs.get((sender, receiver)) or {}, {}
            for scope, name in (("unscoped", "without_region_pct"), ("scoped", "with_region_pct")):
                cell = (pair.get("text") or {}).get(scope)
                told[name] = ("not measured there" if scope not in there["scopes"] else "nothing was sent" if not (cell or {}).get("sent")
                              else "too few to say" if cell["share"] is None else round(100 * cell["share"]))
            trend = pair.get("trend")
            return {**told, **({"all_packets_days_before_then_last_day_pct": [round(100 * trend["before"]), round(100 * trend["now"])]} if trend else {})}
        others = [code for code in reach["areas"] if code != area]
        return {"area": area, "window_h": reach["window_h"], "note": "text messages; one arrives when at least one observer there received it. Not measured is not zero. "
                "A region scope keeps a message among the repeaters that carry that region",
                "itself": way(area, area), "its_messages_reach": [{"area": code, **way(area, code)} for code in others],
                "it_hears": [{"area": code, **way(code, area)} for code in others] if reach["areas"][area]["measured"] else way(area, area)}

    def do_traffic(self):
        self.cite("#traffic", "traffic")
        t = self.report.get("traffic") or {}
        series = t.get("series") or {}
        mix = sorted((t.get("type_mix") or {}).items(), key=lambda kv: -kv[1])[:8]
        return {"relays_by_hour_oldest_first": [round(v) for v in series.get("region_relays") or ()][-24:],
                "last_3h_relays": _num(t.get("last3h_region_relays"), 0), "usual_3h_relays": _num(t.get("baseline3h"), 0), "ratio_to_usual": t.get("flow_ratio"),
                "floods_relayed_pct": _num(100 * t["recent_relayed_share"]) if t.get("recent_relayed_share") is not None else None,
                "packet_types_24h": dict(mix), "median_hops": t.get("median_hops"), "p90_hops": t.get("p90_hops"), "path_hash_bytes": t.get("hash_size_mix")}

    def do_reach(self, place):
        town = locate(str(place)[:80])
        if town is None:
            raise ValueError("unknown place: ask for a Belgian municipality, a postcode or coordinates 'latitude,longitude'")
        name, lat, lon = town
        self.cite("#map?reach=1", "reach")
        data = reach_data(self.snapshot, {"lat": lat, "lon": lon, "device": "street"})["data"]
        return {"place": clean(name), "lat": lat, "lon": lon, "predicted_chance_pct": {k: round(100 * v) for k, v in data["by_device"].items()},
                "note": "model prediction at the centre of the town, not a measurement",
                "repeaters": [self._who(b["pk"], km=b["km"], direction=b["dir"], street_chance_pct=round(100 * b["p"])) for b in data["best"][:4]]}

    def do_tropo(self, place):
        try:
            doc = json.loads((self.snapshot.path.parent / "tropo.json").read_text(encoding="utf-8"))
            grid, times = doc["grid"], doc["times"]
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError("this site publishes no tropo forecast")
        when = lambda t: datetime.fromtimestamp(t, self.tz).strftime("%Y-%m-%d %H")
        series, name = doc["belgium"], "Belgium"
        if str(place).strip().lower() not in ("", "be", "belgium", "belgique", "belgie", "belgië"):
            town = locate(str(place)[:80])
            if town is None:
                raise ValueError("unknown place: ask for a Belgian municipality, a postcode, coordinates 'latitude,longitude', or 'be'")
            row = min(grid["rows"] - 1, max(0, round((town[1] - grid["south"]) / grid["step"])))
            col = min(grid["cols"] - 1, max(0, round((town[2] - grid["west"]) / grid["step"])))
            series, name = [values[row * grid["cols"] + col] for values in doc["values"]], clean(town[0])
        self.cite({"fr": "tropo.html", "nl": "tropo.nl.html"}.get(self.lang, "tropo.en.html"), "tropo")
        known = [(v, t) for v, t in zip(series, times) if v is not None]
        days, past = {}, doc.get("past") or {}
        for i, (index, links) in enumerate(zip(past.get("belgium") or (), past.get("far_links") or ())):
            day = days.setdefault(when(past["from"] + i * 3600)[:10], {"max_index": None, "most_unusual_links_in_an_hour": None})
            for key, value in (("max_index", index), ("most_unusual_links_in_an_hour", links)):
                if value is not None:
                    day[key] = max(day[key] or 0, round(value))
        return {"place": name, "computed": when(doc["generated"]), "local_time": "Belgian", "levels": dict(zip(("improved", "distant_links_likely", "wave_follows_the_earth"), doc["levels"])),
                "strongest": {"at": when(max(known)[1]), "index": max(known)[0]} if known else None,
                "forecast_every_3h": [{"at": when(t), "index": v} for v, t in zip(series, times)],
                "unusual_links_beyond_60km_last_24h": doc.get("far"),
                "belgium_past_days": [{"day": day, **found} for day, found in days.items()],
                "note": "the index is computed from a weather model (Open-Meteo); past days are for Belgium as a whole; null = not recorded"}

    def do_compare(self, period):
        self.cite("#overview", "overview")
        score, now = self.report.get("score") or {}, self.report["meta"]["generated"]
        history = comparable(score)
        hours = {"1h": 1, "6h": 6, "24h": 24, "72h": 72, "7d": 168}[period]
        if not history or now - history[0]["ts"] < hours * 3600 * 0.8:
            raise ValueError("the score has been computed this way for less time than that: try a shorter period")
        then, last = min(history, key=lambda h: abs(h["ts"] - (now - hours * 3600))), history[-1]
        span = [h["score"] for h in history if h["ts"] >= then["ts"]]
        up = self.report.get("uptime") or {}
        breaks = [ts for ts in up.get("breaks") or () if then["ts"] < ts <= now]

        def change(key):
            before, after = then.get(key) or {}, last.get(key) or {}
            return {k: [before[k], after[k]] for k in after if k in before and before[k] is not None}
        return {"hours_ago": _num((now - then["ts"]) / 3600), "score": [then["score"], last["score"]], "lowest": min(span), "highest": max(span),
                "pillars_then_now": change("pillars"), "areas_then_now": change("areas"),
                **({"note": f"the way a silence is judged changed {self._ago(breaks[-1])} h ago: part of a difference across it comes from the method"} if breaks else {}),
                "availability_7d_pct": _num(100 * up["mean_up7"]) if up.get("mean_up7") is not None else None,
                **({"left_out_heard_too_rarely": up["too_rare"]} if up.get("too_rare") else {}), "outages_7d": up.get("incidents_7d"),
                "hours_between_failures": up.get("mtbf_h"), "outages_under_way": up.get("open"),
                "median_hours_to_recover": up.get("mttr_median_h") or ("unknown: fewer than half are over" if up.get("open") and "mttr_median_h" in up else None)}

    def do_offer_human(self, category, summary):
        if not self.human:
            raise ValueError("no support on this server: give the contact address of the privacy page")
        summary = printable(str(summary)).strip()[:MAX_SUMMARY]
        if category not in CATEGORIES or not summary:
            raise ValueError("a known category and a summary are needed")
        self.handoff = {"category": category, "summary": summary}
        return {"draft": "shown below your answer", "sent": False}

    def _card(self, c):
        """A card as the model reads it: found by its vector, told from the report of the moment."""
        if c["kind"] == "repeater":
            node = self.nodes[c["pk"]]
            return {"kind": node["type"], **self._brief(node, **self._silence(node))}
        return {"kind": c["kind"], "title": c["title"], **c["data"]}

    def do_search_site(self, query):
        if self.docs is None:
            raise ValueError("documents unavailable")
        query = str(query)[:300]
        found = self.docs.search(query, self.lang)
        # a repeater hidden since the cards were made is no longer in the report
        live = [c for c in (self.live.search(query, self.lang, near=LIVE_NEAR) if self.live else ()) if c["kind"] != "repeater" or c["pk"] in self.nodes]
        for i, chunk in enumerate(found[:3]):
            if chunk["href"] and (i == 0 or chunk["match"] >= 0.5):      # a weak match may feed the model, not the visitor's sources
                self.cite(chunk["href"], chunk["title"])
        # the documents ship with the code and may quote a key as an example
        for c in live[:2]:
            if c["match"] >= 0.8:
                self.cite(c["href"], c["title"] if c["kind"] == "repeater" else c["href"][1:].partition("?")[0])
        passages = [{"source": c["source"], "title": c["title"], "text": c.get("whole") or c["text"], **({"address": c["href"]} if c["source"] == "meshcore" else {})} for c in found]
        return redact({"passages": passages, "live": [self._card(c) for c in live]}, self.snapshot.hidden())
