"""Packet-level analysis pipeline: store -> evidence -> metrics -> report dict."""
from __future__ import annotations

from . import database
from .parallel import ordered_map
from .resolve import solve_job

import bisect
import json
import math
import multiprocessing
import os
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import partial

from .belgium import contains as belgian_region_contains
from .belgium import outline as belgian_outline
from .belgium import province as belgian_province
from .belgium import REGIONS, leaves, subareas
from . import __version__
from . import accel as ACC
from . import areareach as AR
from . import bemesh as BM
from . import clock as CK
from . import coverage as COV
from . import forecast as FC
from . import graph as G
from . import health as H
from . import history as HI
from . import incidents as IN
from . import landscape as LS
from . import learn as LR
from . import localization as LOC
from . import placement as PM
from . import planner as PL
from . import population as POP
from . import privacy as PV
from . import packets as PK
from . import prefixes as PX
from . import radio as RM
from . import signal as S
from . import summary as SUM
from . import wardrive as WD
from .config import enabled_sources, source_label
from .decoder import ADV_TYPES, PAYLOAD_NAMES, PT_ADVERT, PT_CONTROL, PT_TRACE, decode, parse_radio
from .geo import SNR_FLOOR, haversine_km, lora_airtime_ms
from .resolve import DIST_EDGES, LinkPrior, NodeInfo, Resolver
from .clutter import Clutter
from . import terrain as TR
from .terrain import OBSERVER_HEIGHT_M, REPEATER_HEIGHT_M, Terrain
from .sources import meshcore_map as MAP
from .store import Store, text_to_path


def community_map():
    """The community workers' share of the coverage map (compute/coordinator.py), when the owner opened it."""
    from .compute.coordinator import from_environment
    return from_environment()


STANDALONE_BRU = re.compile(r"(?<![A-Z0-9])BRU(?![A-Z0-9])")
CONF_CERTAIN = 0.6        # posterior needed to call a hop "this node"
MEMORY_HALF_LIFE_S = 7 * 86400.0   # link memory: a confident link counts half as much a week later
MEMORY_MIN_JOINT = 0.9    # pair posterior a link needs (memory-free pass) to enter the memory
VALIDATION_MAX = 400      # packets of the built-in validation (2-3 byte hops truncated to 1 byte)
EDGE_MIN_W = 2.0          # expected packets for a link to count in topology
# Two located ends farther apart than this are not one radio hop: a declared position is wrong or
# the hop was given to the wrong repeater. On 21 December 2026 the links relayed most reached
# 125 km; past 140 km six were left, 208 to 324 km, each held by two to five packets.
MAX_LINK_KM = 160.0
PATH_MEMORY_S = 7 * 86400.0   # the path count also takes a link last seen this long ago at most
STREET_OFFSET_SE_DB = 4.0  # error of a street offset no ping has checked: the pings moved the national one by 3.8 dB


def street_offset_error(cal: dict | None) -> tuple[float, str]:
    """(standard error in dB, basis) of the street handheld's offset behind the coverage map.
    "fitted": the pings' correction is applied, with its own error. "checked": a correction was
    fitted and left aside (it does not predict the squares left out better), so the assumed
    offset is off by that shift, itself known to its error: on 18 December 2026 in production,
    +1.3 dB +- 1.6, where the pillar still published the 4 dB of an offset nobody had checked.
    "assumed": no fit, or one that says less than the assumption."""
    cal = cal or {}
    se = cal.get("se_db")
    if se and cal.get("applied"):
        return se, "fitted"
    if se and cal.get("shift_db") is not None and (off := math.hypot(cal["shift_db"], se)) < STREET_OFFSET_SE_DB:
        return off, "checked"
    return STREET_OFFSET_SE_DB, "assumed"
CHANNEL_KM = 15.0         # without a channel model, a repeater takes the load heard by an observer this near
CHANNEL_MIN_R = 0.7       # the model stands in for that rule only when it follows the measures this well
# Error of the modelled channel load of one province, beside the scale every area shares, as a
# share of the error the model makes on a site it has not seen (the fit's "local": 0.4 in log
# ratio on 18 December 2026); the relays of a province average part of that. Across halves of the
# observers (ten provinces) the congestion pillar of a province moved 1.76 times its published
# standard error without this term (Limburg 3.4, Brussels 2.9, Liege 2.6), 0.85 times with it.
CHANNEL_LOCAL_SHARE = 0.5
AREA_FLOW_DAYS = 14       # days a province's traffic is compared with, at the same hours
AREA_FLOW_MIN_DAYS = 3
AREA_FLOW_MIN = 30.0      # relays expected in those hours below which a ratio is noise
AREA_FLOW_LOST = 0.1      # share of a province's relays heard by observers now deaf that voids the comparison
AREA_FLOW_LOW = 0.35
EVIDENCE_MIN_P = 0.2      # a rarer link still joins the planner's relay graph when the radio model gives it this much
FAILURES_PER_DAY = 1 / 30.0  # prior outage rate of a repeater: a failure must have happened *during* the silence,
                             # so P(down) grows with its wall-clock length instead of being a flat 3 % at every run
SETTLE_S = 300.0          # late observations keep arriving: judge silences up to 5 min before data end
HIST_MIN_ACTIVE = 6       # stored active hours a repeater needs before its history judges a silence
RETIRE_S = 7 * 86400.0    # silent this long (no relay, no advert): retired, and off the published pages
IMPORTANCE_S = 30 * 86400.0      # runs whose importance a repeater that is not up keeps
REPLACED_KM = 1.0         # the same name this near with another key: one repeater, reinstalled
OBSERVER_KEEP_S = 30 * 86400.0   # an observer silent this long leaves the list
OBSERVER_SILENT_H = 2.0   # an observer is called silent after two hours without a packet...
OBSERVER_NEWS_H = 7 * 24.0   # a finding of the overview this long, then only a line of the list
OBSERVER_MISSED = 50.0    # ... in which it usually hears this many: some log fewer than 50 a day
MIN_SILENCE_S = 900.0     # never downgrade a repeater on a silence shorter than this: the dashboard refreshes
                          # every 15-30 min, and very regular busy nodes otherwise flap on a few quiet minutes


def _clip(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def _median(xs, default=None):
    return statistics.median(xs) if xs else default


def _pct(xs, q):
    if not xs:
        return None
    s = sorted(xs)
    k = (len(s) - 1) * q
    f = math.floor(k)
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


class Analyzer:
    hidden: dict = {}       # keys of the block list and their anonymous aliases (privacy.py)
    aliases: dict = {}
    nodes: dict = {}
    gone: frozenset = frozenset()     # relays the published report leaves out (gone_relays)
    stored_hours = None     # window_hours() before run() cuts the stray relays: what persist() keeps
    resolver_base = None    # candidates of each prefix, once the hops are resolved
    sure_relays: dict = {}  # {node: packets it relayed for sure}, a part of relay_events

    def __init__(self, store: Store, cfg: dict, now: float | None = None):
        self.store = store
        self.cfg = cfg
        self.now = time.time() if now is None else now
        self.wardrive = None
        self.learned = None
        self.W = float(cfg.get("window_hours", 24.0))
        if not math.isfinite(self.W) or self.W <= 0:
            raise ValueError("window_hours must be a positive finite number")
        self.t0 = self.now - self.W * 3600
        self._hist = self._heard = self._observers_seen = None
        self.identified: set[str] = set()
        r = cfg["radio"]
        self.sf, self.bw, self.cr = int(r["sf"]), float(r["bw_khz"]), int(r["cr"])
        self.floor = SNR_FLOOR.get(self.sf, -10.0)
        self._toa_cache: dict[int, float] = {}
        self._distances: dict[tuple[str, str], float | None] = {}
        self._obs_clock_arrays = {}
        self.link_memory, self.link_seen = {}, {}   # confident links of the past weeks (resolve_all)
        self.persist_out: dict = {}      # learned state for persist(): the analysis itself never writes
        self.timings: dict[str, float] = {}
        self.compute: dict = {"backend": "python"}

    def toa(self, nbytes: int) -> float:
        v = self._toa_cache.get(nbytes)
        if v is None:
            v = self._toa_cache[nbytes] = lora_airtime_ms(nbytes, self.sf, self.bw, self.cr) / 1000.0
        return v

    # ------------------------------------------------------------------ load
    def load(self):
        c = self.store.conn
        self._distances.clear()
        self._calibration = None
        self._rf_past = None
        self._obs_clock_arrays.clear()
        self.locations = {}
        self._location_training_blocks = set()
        self._wardrive_data = None
        self._wardrive_views = {}
        self._topo = None
        self.nodes: dict[str, NodeInfo] = {}
        self.node_meta: dict[str, dict] = {}
        self.hidden = PV.blocked(c)
        for row in c.execute("SELECT * FROM nodes"):
            d = dict(row)
            if d["pubkey"] in self.hidden:
                continue
            self.nodes[d["pubkey"]] = NodeInfo(d["pubkey"], d["name"], d["adv_type"], d["lat"], d["lon"])
            self.node_meta[d["pubkey"]] = d
        # a hidden relay still carries other people's packets: it stays a candidate, without name or place, or
        # its hops would be given to a neighbour that shares the prefix
        self.aliases = {key: PV.alias(key) for key in self.hidden}
        for key, adv_type in self.hidden.items():
            pk = self.aliases[key]
            self.nodes[pk] = NodeInfo(pk, None, adv_type, None, None)
        self.observers: dict[str, dict] = {}
        for row in c.execute("SELECT * FROM observers"):
            d = dict(row)
            if d["id"] in self.hidden:
                continue
            nd = self.nodes.get(d["id"])
            if nd and nd.loc:
                d["lat"], d["lon"] = nd.lat, nd.lon   # prefer the location signed in its own advert
            self.observers[d["id"]] = d
        # {observer: {source: its last reception there}} over the window: who supplies whom
        self.observer_sources: dict[str, dict[str, float]] = defaultdict(dict)
        for oid, source, last in self.store.sources_since(self.t0):
            if oid not in self.hidden:
                self.observer_sources[oid][source] = last
        # observers that are also nodes but unknown to the directory: add them (they are repeaters/rooms)
        for oid, o in self.observers.items():
            if oid not in self.nodes and len(oid) == 64:
                self.nodes[oid] = NodeInfo(oid, o.get("name"), None, o.get("lat"), o.get("lon"))
                self.node_meta[oid] = {"pubkey": oid, "name": o.get("name"), "source": "observer"}
        reg = self.cfg["region"]
        self.region_center = (reg["lat"], reg["lon"])
        self.region_radius = float(reg["radius_km"])
        self.terrain = None
        self.terrain_status = "no-grid"
        if path := self.cfg.get("terrain_file"):
            try:
                self.terrain = Terrain.load(path, self.region_center)
                self.terrain_status = "available"
            except FileNotFoundError:
                pass
            except (OSError, ValueError, KeyError, TypeError):
                self.terrain_status = "invalid-grid"
        self.clutter = None
        self.clutter_status = "no-grid"
        if path := self.cfg.get("clutter_file"):
            try:
                self.clutter = Clutter.load(path, self.region_center)
                self.clutter_status = "available"
            except FileNotFoundError:
                pass
            except (OSError, ValueError, KeyError, TypeError):
                self.clutter_status = "invalid-grid"
        # the Belgian landscape grid (landscape.py): the whole country for the radio links and the
        # learned layer, a crop around the region for the planner, coverage and the report, unless
        # a regional grid was given
        self.terrain_links, self.clutter_links = self.terrain, self.clutter
        # with a GPU the full grid keeps the landscape's own 250 m and profiles four times as long
        # (every 125 m up to 40 km): the radio links, the learned layer and the coverage map read it
        B = ACC.backend()
        fine = B is not None and B.gpu
        self.compute = {"backend": B.name if B is not None else "python"}
        if land := self.cfg.get("landscape_file"):
            step = float(self.cfg.get("landscape_terrain_m") or (250.0 if fine else 500.0))
            samples = self.cfg.get("terrain_max_samples") or (320 if fine else None)
            self.compute.update(terrain_step_m=step, terrain_max_samples=samples or TR.MAX_SAMPLES)
            try:
                got = LS.grids(land, self.region_center, self.region_radius, terrain_step_m=step, max_samples=samples)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print(f"[landscape] unusable: {exc!r}", file=sys.stderr)
                got = None
            if got:
                self.terrain_links, self.clutter_links, crop_t, crop_c = got
                if self.terrain is None:
                    self.terrain, self.terrain_status = crop_t, "available"
                if self.clutter is None:
                    self.clutter, self.clutter_status = crop_c, "available"
        self.region_nodes = {pk for pk, n in self.nodes.items() if self._in_region(n.name, n.loc)}
        self.region_relays = {pk for pk in self.region_nodes if self.nodes[pk].adv_type in (2, 3, None)}
        self.region_observers = {oid for oid, o in self.observers.items()
                                 if self._in_region(o.get("name"), (o["lat"], o["lon"]) if o.get("lat") is not None else None)}
        rows = c.execute(
            """SELECT o.hash, o.observer, o.ts, o.snr, o.rssi, o.path, o.radio, o.direction,
                      p.route_type, p.payload_type, p.payload_len, p.transport,
                      CASE WHEN a.sig_ok = 0 THEN NULL ELSE p.origin END AS origin,
                      a.sig_ok, p.fields_json, p.first_seen
               FROM observations o JOIN packets p ON p.hash = o.hash
               LEFT JOIN adverts a ON a.hash = p.hash
               WHERE o.ts >= ? AND o.ts <= ? ORDER BY o.ts""", (self.t0, self.now + 300)).fetchall()
        # Regional instances read every reception, as the Brussels one always did. Keeping only
        # local observers and locally sent packets dropped the relays of regional repeaters heard
        # across the border (one Flemish Brabant repeater shown down, another with 77 relays a day
        # instead of 3,239) and every counted attempt of the observers that log each copy: the
        # radio model then saw decoded links only and its ranges and margins came out several
        # times too large.
        self.band, self.off_band = self._filter_radio(rows)
        self.preset = self._exact_preset(rows)
        if self.band:
            self.bw, self.sf, self.cr = self.band["bw_khz"], self.band["sf"], self.band["cr"]
            self.floor = SNR_FLOOR.get(self.sf, -10.0)
            self._toa_cache.clear()
            for grid in (self.terrain, self.terrain_links):
                if grid:
                    grid.mhz = self.band["mhz"]
        self.n_excluded = {"off_preset": 0, "tx": 0}
        self.packets: dict[str, dict] = {}
        dropped = set()                    # packets that name a hidden key
        for r in rows:
            if r["observer"] in self.hidden or r["hash"] in dropped:
                continue
            reason = self._excluded_radio(r)
            if reason:
                self.n_excluded[reason] += 1
                continue
            p = self.packets.get(r["hash"])
            if p is None:
                fields = json.loads(r["fields_json"] or "{}")
                if self.hidden:
                    if PV.names(fields, self.hidden):
                        dropped.add(r["hash"])
                        continue
                    if fields.get("trace_hops"):
                        fields["trace_hops"] = PV.shorten(fields["trace_hops"], self.hidden)
                p = self.packets[r["hash"]] = {
                    "hash": r["hash"], "route": r["route_type"], "type": r["payload_type"],
                    "payload_len": r["payload_len"], "transport": r["transport"], "origin": r["origin"],
                    "signed": r["sig_ok"] == 1, "fields": fields,
                    "first_seen": r["first_seen"], "obs": [],
                }
            p["obs"].append((r["observer"], r["ts"], r["snr"], r["rssi"], text_to_path(r["path"])))
        self.n_obs = sum(len(p["obs"]) for p in self.packets.values())

    def _aliased(self, links: dict, join) -> dict:
        """Stored links with their hidden ends renamed; ``join`` merges two rows that become one."""
        out = {}
        for pair, value in links.items():
            pair = tuple(sorted(self.aliases.get(pk, pk) for pk in pair))
            out[pair] = join(out[pair], value) if pair in out else value
        return out

    def _filter_radio(self, rows):
        self._presets = {}
        self._observer_presets = {oid: self._preset(o.get("radio")) for oid, o in self.observers.items()}
        votes = Counter()
        for r in rows:
            if r["direction"] != "tx":
                preset = self._preset(r["radio"]) or self._observer_presets.get(r["observer"])
                if preset:
                    votes[preset] += 1
        matching = {p: n for p, n in votes.items() if p[1:] == (self.bw, self.sf, self.cr)}
        self._target_preset = max(matching or votes, key=(matching or votes).get) if votes else None
        target = self._target_preset
        band = dict(zip(("mhz", "bw_khz", "sf", "cr"), target)) if target else None
        off = {oid for oid, preset in self._observer_presets.items() if self._off_preset(preset)}
        return band, off

    def _exact_preset(self, rows):
        """The radio profile as people configure it: the median raw frequency of receptions on the
        selected profile (to the kHz, where the band filter rounds to 100 kHz) and the share of
        them on the dominant coding rate."""
        if not self.band:
            return None
        freqs, crs, cache = Counter(), Counter(), {}

        def parsed(radio):
            if radio not in cache:
                p = parse_radio(radio)
                cache[radio] = p if p and all(math.isfinite(v) for v in p) else None
            return cache[radio]

        for r in rows:
            if r["direction"] == "tx":
                continue
            p = parsed(r["radio"]) or parsed(self.observers.get(r["observer"], {}).get("radio"))
            if p and abs(p[0] - self.band["mhz"]) <= 0.1 and p[1:3] == (self.band["bw_khz"], self.band["sf"]):
                freqs[p[0]] += 1
                crs[p[3]] += 1
        if not freqs:
            return {**self.band, "cr_share": None}
        cr, n = crs.most_common(1)[0]
        half, acc, mhz = sum(freqs.values()) / 2.0, 0, None
        for f in sorted(freqs):
            acc += freqs[f]
            if acc >= half:
                mhz = f
                break
        return {"mhz": round(mhz, 3), "bw_khz": self.band["bw_khz"], "sf": self.band["sf"],
                "cr": cr, "cr_share": round(n / sum(crs.values()), 3)}

    def _preset(self, radio):
        if radio not in self._presets:
            p = parse_radio(radio)
            self._presets[radio] = (round(p[0], 1), *p[1:]) if p and all(math.isfinite(v) for v in p) else None
        return self._presets[radio]

    def _off_preset(self, preset):
        target = self._target_preset
        return bool(target and preset and (abs(target[0] - preset[0]) > 0.1 or target[1:] != preset[1:]))

    def _excluded_radio(self, row):
        if row["direction"] == "tx":
            return "tx"
        if self._off_preset(self._preset(row["radio"]) or self._observer_presets.get(row["observer"])):
            return "off_preset"
        return None

    def _in_region(self, name: str | None, loc) -> bool:
        nm = (name or "").upper().strip()
        reg = self.cfg["region"]
        if code := reg.get("code"):
            return belgian_region_contains(code, nm, loc)
        if any(nm.startswith(x) for x in reg["exclude_prefixes"]):
            return False
        if loc and loc[0] is not None and (abs(loc[0]) > 1e-6 or abs(loc[1]) > 1e-6):
            return haversine_km(self.region_center[0], self.region_center[1], loc[0], loc[1]) <= self.region_radius
        return any(t in nm for t in reg["name_tokens"]) or bool(STANDALONE_BRU.search(nm))

    def loc_of(self, pk: str | None):
        if not pk:
            return None
        n = self.nodes.get(pk)
        if n and n.loc:
            return n.loc
        o = self.observers.get(pk)
        if o and o.get("lat") is not None:
            return (o["lat"], o["lon"])
        return None

    ROUNDED_TYPES = (1, 4)      # companions and sensors: carried by a person, or at their home

    def public_loc(self, pk: str | None) -> tuple[float | None, float | None]:
        """The position the report may show, (None, None) without one: the position the node declares,
        never one estimated here, and to about 1 km (two decimals) for a companion or a sensor. Every
        published position goes through here; the analysis itself works on ``loc_of``."""
        n = self.nodes.get(pk)
        loc = self.locations.get(pk) or {}
        if loc.get("applied"):
            return loc["reported"]["lat"], loc["reported"]["lon"]
        at = self.loc_of(pk)
        if not at:
            return None, None
        return (round(at[0], 2), round(at[1], 2)) if n and n.adv_type in self.ROUNDED_TYPES else (at[0], at[1])

    def public_dist(self, a: str, b: str):
        """The length the report may show: from the rounded position of a companion or a sensor, and from the
        declared position of a repeater estimated elsewhere: exact lengths to known repeaters would give
        the place back to a few tens of metres."""
        if not any(n and n.adv_type in self.ROUNDED_TYPES for n in map(self.nodes.get, (a, b))) \
                and not any((self.locations.get(pk) or {}).get("applied") for pk in (a, b)):
            return self.dist(a, b)
        la, lb = self.public_loc(a), self.public_loc(b)
        return None if la[0] is None or lb[0] is None else haversine_km(*la, *lb)

    def dist(self, a: str | None, b: str | None):
        if not a or not b:
            return None
        key = (a, b) if a <= b else (b, a)
        if key not in self._distances:
            la, lb = self.loc_of(a), self.loc_of(b)
            self._distances[key] = haversine_km(*la, *lb) if la and lb else None
        return self._distances[key]

    def too_far(self, a: str, b: str) -> bool:
        d = self.dist(a, b)
        return d is not None and d > MAX_LINK_KM

    MOVE_KM = 2.0              # two declared positions farther apart than this are a move, not a correction
    MOVE_DAYS = 30.0
    misplaced: dict = {}       # position_status, known after the topology
    locations: dict = {}       # localize
    DOUBTFUL_KM = 30.0         # every one of its links (DOUBTFUL_LINKS at least) longer than this: misplaced
    DOUBTFUL_LINKS = 5

    def position_status(self, topo) -> dict[str, str]:
        """{pk: "mobile" | "doubtful"}: the relays whose declared position the radio model must not
        use. Mobile: at least two moves in MOVE_DAYS of signed adverts (one is a repeater put in
        its final place: 27 of the 31 that moved in the export of 18 December 2026). Doubtful: no
        close neighbour at all. One travelling repeater left 65 km from its last advert took the
        largest transmit effect of the country (+24 dB) and carried the coverage of a province."""
        rows = self.store.conn.execute(
            "SELECT a.pubkey, p.fields_json FROM adverts a JOIN packets p ON p.hash = a.hash "
            "WHERE a.first_seen >= ? AND a.first_seen <= ? AND (a.sig_ok IS NULL OR a.sig_ok = 1) "
            "ORDER BY a.pubkey, a.first_seen, a.hash", (self.now - self.MOVE_DAYS * 86400, self.now + 300))
        last, moves = {}, Counter()
        for pk, text in rows:
            n = self.nodes.get(pk)
            if n is None or n.adv_type not in (2, 3, None):
                continue
            f = json.loads(text) if text else {}
            loc = (f.get("lat"), f.get("lon"))
            if None in loc or not LOC.valid_location(loc):
                continue
            if pk in last and haversine_km(*last[pk], *loc) > self.MOVE_KM:
                moves[pk] += 1
            last[pk] = loc
        out = {pk: "mobile" for pk, k in moves.items() if k >= 2}
        far = topo["far"]
        for pk in topo["live_adj"].keys() | far.keys():
            vs = topo["live_adj"].get(pk, set()) | far.get(pk, set())
            ds = [d for v in vs if (d := self.dist(pk, v)) is not None]
            if len(ds) >= self.DOUBTFUL_LINKS and min(ds) > self.DOUBTFUL_KM:
                out.setdefault(pk, "doubtful")
        return out

    def model_loc_of(self, pk: str | None):
        """loc_of for the radio model and what rests on it (planner, coverage, areas): None for a
        relay that is not where it says (position_status)."""
        return None if pk in self.misplaced else self.loc_of(pk)

    def model_dist(self, a: str | None, b: str | None):
        return None if a in self.misplaced or b in self.misplaced else self.dist(a, b)

    def localize(self):
        opts = {**LOC.DEFAULTS, **self.cfg.get("localization", {})}
        if not opts["enabled"]:
            return
        stations = {rx: (o.get("lat"), o.get("lon")) for rx, o in self.observers.items()}
        stations = {rx: pos for rx, pos in stations.items() if LOC.valid_location(pos)}
        radius = float(opts["max_radius_km"])
        if not math.isfinite(radius) or radius <= 0:
            raise ValueError("localization.max_radius_km must be a positive finite number")
        links = []
        if len(stations) >= 3:
            cal, _, _, _, _, sat = self.receiver_calibration()
            links = LOC.direct_links(self.packets.values(), self.nodes, stations, cal, sat)
        project = PL.Proj(*self.region_center)
        street, kept = {}, []
        if opts["wardrive"] and (samples := self._wardrive_samples()):
            band = (self.band["mhz"] if self.band else None, self.bw, self.sf)
            margin = float(self.cfg.get("wardrive", {}).get("margin_km", WD.DEFAULTS["margin_km"]))
            kept, _ = WD.kept_samples(samples, self.region_center, self.region_radius, band, margin)
            street = LOC.street_observations(kept, self.nodes, project)
        self.locations, used_blocks = LOC.locate(links, self.nodes, stations, radius, self.bw,
                                                  street=street, project=project)
        if opts["links"]:
            self._place_by_links(opts, stations, kept, project, used_blocks)
        for pk in self.aliases.values():     # a hidden node is not looked for
            self.locations.pop(pk, None)
        for pk, loc in self.locations.items():
            n = self.nodes[pk]
            declared = LOC.valid_location(n.loc)
            loc["applied"] = bool(opts["apply"] and loc["status"] == "accepted" and declared
                                  and (loc["method"] != "links" or opts["links_apply"]))
            if not loc["applied"]:
                if not declared:
                    if loc["status"] == "accepted":
                        loc["reason"] = "undeclared"    # its owner chose not to say where it is
                    for key in LOC.PRIVATE:
                        loc.pop(key, None)
                continue
            self._location_training_blocks.update(used_blocks.get(pk, ()))
            loc["reported"] = {"lat": n.lat, "lon": n.lon}
            n.lat, n.lon = loc["lat"], loc["lon"]
            if self._in_region(n.name, n.loc):
                self.region_nodes.add(pk)
                self.region_relays.add(pk)
            else:
                self.region_nodes.discard(pk)
                self.region_relays.discard(pk)
        self._distances.clear()

    def link_evidence(self, days: float) -> PM.Evidence:
        """Who relayed whom over the last ``days`` of the store, by unique prefix (placement.py): the
        window of the report sees too few packets for a quiet repeater. A day at a time, to bound memory."""
        relays = [pk for pk, n in self.nodes.items() if n.adv_type not in (1, 4)]
        out = PM.Evidence(LOC._unique_prefixes(relays, (4, 6, 8)))
        end = self.now + 300
        while end > self.now - days * 86400:
            start = max(end - 86400, self.now - days * 86400)
            packets = {}
            for r in self.store.conn.execute(
                    """SELECT o.hash, o.observer, o.path, o.radio, o.direction, CASE WHEN a.sig_ok = 1 THEN a.pubkey END AS origin
                       FROM observations o JOIN packets p ON p.hash = o.hash LEFT JOIN adverts a ON a.hash = p.hash
                       WHERE o.ts > ? AND o.ts <= ? AND p.route_type IN (0, 1) AND p.payload_type <> ?""", (start, end, PT_TRACE)):
                if r["observer"] not in self.hidden and not self._excluded_radio(r):
                    packets.setdefault(r["hash"], (r["origin"], []))[1].append((r["observer"], r["path"] or ""))
            for origin, copies in packets.values():
                n = self.nodes.get(origin)
                out.add(copies, origin if n and n.adv_type not in (1, 4) else None)
            end = start
        return out

    def placement_model(self, opts, stations, samples, project):
        """The fitted model of placement.py, or None when there is too much to do without NumPy."""
        B = ACC.backend()
        positions = {pk: n.loc for pk, n in self.nodes.items() if n.adv_type not in (1, 4) and LOC.valid_location(n.loc)}
        for rx, at in stations.items():
            positions.setdefault(rx, at)
        evidence = self.link_evidence(float(opts["links_days"]))
        if B is None and len(positions.keys() & evidence.active.keys()) > PM.PURE_MAX:
            print("[localization] links between repeaters skipped: too many repeaters without NumPy", file=sys.stderr)
            return None
        cells = PM.street_cells(samples, project, evidence.unique, lambda lat, lon: WD.fold_of(project, lat, lon) == 0)
        return PM.Model(evidence, positions, cells, np=B and B.np)

    def _place_by_links(self, opts, stations, samples, project, used_blocks):
        """Add to ``locations`` what the links between repeaters say (placement.py). An estimate already
        there keeps its verdict and gains the zones; an undeclared repeater is counted, never placed."""
        model = self.placement_model(opts, stations, samples, project)
        if model is None:
            return
        targets = {pk: n.loc for pk, n in self.nodes.items() if n.adv_type == 2 and pk not in stations}
        found = self._stage("localization", PM.locate_all, model, {pk: loc for pk, loc in targets.items() if LOC.valid_location(loc)})
        for pk, sources in model.evidence.sources(model.index, model.cells).items():
            if pk not in targets:
                continue
            loc, facts = targets[pk], {"sources": sorted(sources)}
            old = self.locations.get(pk)
            if pk in found:
                got = found[pk]
                facts.update((k, got[k]) for k in ("radius50_km", "radius80_km", "anchors", "modes", "declared_rank", "places"))
                if old is None:
                    facts.update(got, method="links", stations=sources.get("observers", 0))
                elif old["status"] == "accepted" and got["declared_rank"] <= 0.8:
                    facts["status"] = "retain-reported"     # nothing moves a position its links agree with
                    used_blocks[pk] = {LOC.street_block(project, c[0], c[1]) for c in model.cells if pk in c[3]}
            elif old is None:
                status = "insufficient-stations" if LOC.valid_location(loc) else "undeclared"
                facts.update(status=status, method="links", stations=sources.get("observers", 0), anchors=sum(sources.values()))
                if status == "undeclared":
                    facts["reason"] = status
            self.locations[pk] = {**(old or {}), **facts}

    # --------------------------------------------------------------- resolve
    def _origin(self, p):
        if p["type"] == PT_ADVERT and p["origin"]:
            return p["origin"]
        f = p["fields"]
        if p["type"] == PT_CONTROL and f.get("ctrl") == "DISCOVER_RESP" and len(f.get("pubkey", "")) == 64:
            return f["pubkey"]
        return None

    def _tree_jobs(self, p):
        """Build the resolution problem for one packet.
        flood : prefix tree of all observed paths, observers anchor the transmission they heard
        direct: the longest observed route (paths shrink hop by hop); an observer that heard the
                copy with route suffix L[k:] heard transmitter L[k-1]
        trace : the route listed in the payload (no anchors)"""
        origin = self._origin(p)
        if p["type"] == PT_TRACE:
            hops = p["fields"].get("trace_hops") or []
            return ("chain", list(range(-1, len(hops) - 1)), list(hops), {}, None, None, None, {})
        if p["route"] in (0, 1):
            index: dict[tuple, int] = {}
            parents, hexes, anchors, heard = [], [], defaultdict(list), defaultdict(set)
            for (obs, ts, snr, rssi, path) in p["obs"]:
                for k in range(1, len(path) + 1):
                    key = tuple(path[:k])
                    if key not in index:
                        index[key] = len(hexes)
                        parents.append(index[key[:-1]] if k > 1 else -1)
                        hexes.append(path[k - 1])
                at = index[tuple(path)] if path else -1
                if path:
                    loc = self.loc_of(obs)
                    if loc:
                        anchors[at].append((loc[0], loc[1], obs))
                n = self.nodes.get(obs)
                if n is not None and n.adv_type in (2, 3, None):
                    heard[at].add(obs)          # a repeater that heard this may relay it next
            return ("tree", parents, hexes, anchors, self.loc_of(origin), origin, index, heard)
        longest = max((o[4] for o in p["obs"]), key=len, default=[])
        anchors = defaultdict(list)
        for (obs, ts, snr, rssi, path) in p["obs"]:
            k = len(longest) - len(path)
            if k >= 1 and longest[k:] == path:
                loc = self.loc_of(obs)
                if loc:
                    anchors[k - 1].append((loc[0], loc[1], obs))
        return ("chain", list(range(-1, len(longest) - 1)), list(longest), anchors, None, None, None, {})

    def _solve(self, resolver, job):
        return solve_job(resolver, job)

    def _resolver_learn(self, jobs):
        """What the resolver learns from this window, from unambiguous hops only (2-3 byte hashes
        with a single candidate, or the origin's full key), so no estimate depends on the prior it
        feeds: P(link | distance), the share of relays absent from the directory and how often
        each role relays. Each is blended with the previous run's value."""
        R = self.resolver_base
        linked_pairs, relayers, active = set(), set(), set()
        multi = zero = 0
        unique = lambda h, ex: [c for c in R.candidates(h) if c != ex] if len(h) >= 4 else None
        for kind, parents, hexes, anchors, root, ex, index, heard in jobs.values():
            if ex and ex in self.nodes:
                active.add(ex)
            ids = []
            for h in hexes:
                c = unique(h, ex)
                if c is not None:
                    multi += 1
                    zero += not c
                ids.append(c[0] if c is not None and len(c) == 1 else None)
            for i, par in enumerate(parents):
                v = ids[i]
                if v is None:
                    continue
                relayers.add(v)
                active.add(v)
                u = ids[par] if par >= 0 else (ex if kind == "tree" and ex in self.nodes else None)
                if u and u != v:
                    linked_pairs.add((u, v) if u < v else (v, u))
        located = sorted(pk for pk in active if self.nodes[pk].loc and self.nodes[pk].adv_type in (2, 3, None))
        bins = len(DIST_EDGES) - 1

        def bin_of(d):
            return min(bins - 1, bisect.bisect_right(DIST_EDGES, d) - 1)
        pairs, region_pairs, linked = [0] * bins, [0] * bins, [0] * bins
        locs = [self.nodes[pk].loc for pk in located]
        for i in range(len(located)):
            la = locs[i]
            reg_i = located[i] in self.region_relays
            for j in range(i + 1, len(located)):
                b = bin_of(haversine_km(la[0], la[1], locs[j][0], locs[j][1]))
                pairs[b] += 1
                if reg_i or located[j] in self.region_relays:
                    region_pairs[b] += 1
        n_linked = 0
        for u, v in linked_pairs:
            if self.nodes[u].loc and self.nodes[v].loc and u in active and v in active:
                d = self.dist(u, v)
                if d is not None:
                    linked[bin_of(d)] += 1
                    n_linked += 1
        prev = self.store.get_state("resolver") or {}
        prev_prior = LinkPrior.from_json(prev.get("prior") or {})
        prior = LinkPrior.learn(linked, pairs, region_pairs).blend(prev_prior) if n_linked >= 20 else (prev_prior or LinkPrior.legacy())
        p_unk = min(0.25, max(0.005, zero / multi)) if multi >= 50 else None
        if p_unk is not None and prev.get("p_unk") is not None:
            p_unk = 0.8 * prev["p_unk"] + 0.2 * p_unk
        p_unk = p_unk if p_unk is not None else prev.get("p_unk", 0.03)
        role_n, role_r = Counter(), Counter()
        for pk, n in self.nodes.items():
            if n.adv_type in (2, 3, None):
                role_n[n.adv_type] += 1
                role_r[n.adv_type] += pk in relayers
        rho = {t: (role_r[t] + 1) / (role_n[t] + 2) for t in role_n}
        base = rho.get(2) or 1.0
        role_w = {t: min(1.5, max(0.05, rho[t] / base)) for t in rho if t != 2}
        prev_w = {int(k) if k != "null" else None: v for k, v in (prev.get("role_w") or {}).items()}
        role_w = {t: 0.8 * prev_w[t] + 0.2 * w if t in prev_w else w for t, w in role_w.items()}
        role_w[2] = 1.0
        self.resolver_model = {
            "prior": prior.to_json(), "legacy": LinkPrior.legacy().to_json(), "p_unk": round(p_unk, 4),
            "role_w": {("null" if t is None else str(t)): round(w, 3) for t, w in role_w.items()},
            "learned_from": {"linked_pairs": n_linked, "active_located": len(located), "hops_2_3_bytes": multi,
                             "zero_candidate_share": round(zero / multi, 4) if multi else None,
                             "relayers_by_role": {("null" if t is None else str(t)): role_r[t] for t in role_n}},
        }
        self.persist_out["resolver"] = {"prior": prior.to_json(), "p_unk": p_unk,
                                        "role_w": {("null" if t is None else str(t)): w for t, w in role_w.items()}}
        return prior, p_unk, role_w

    def _count_links(self, free, jobs, hashes):
        """Pass A: confident links (pair posterior >= MEMORY_MIN_JOINT) of the memory-free
        resolver ``free`` over ``hashes``, as {(a, b): [count, count with both ends unique]}."""
        counts: dict[tuple[str, str], list] = defaultdict(lambda: [0.0, 0.0])
        selected = [jobs[h] for h in hashes if jobs[h][2]]
        results = ordered_map(solve_job, free, selected, workers=self.cfg.get("workers"))
        for job, r in zip(selected, results):
            for i, pair in enumerate(r.pairs):
                if pair and pair[0] and pair[1] and pair[0] != pair[1] and pair[2] >= MEMORY_MIN_JOINT:
                    par = job[1][i]
                    uniq = r.hops[i][2] == 1 and (par < 0 or r.hops[par][2] == 1)
                    key = (pair[0], pair[1]) if pair[0] < pair[1] else (pair[1], pair[0])
                    counts[key][0] += 1.0
                    counts[key][1] += 1.0 if uniq else 0.0
        return counts

    def resolve_all(self):
        self.resolver_base = Resolver(self.nodes)
        jobs = {h: self._tree_jobs(p) for h, p in self.packets.items()}
        prior, p_unk, role_w = self._resolver_learn(jobs)
        # pass A, memory-free, on packets not yet counted: confident links feed the link memory
        memory = self._aliased(self.store.decayed_links(self.now, MEMORY_HALF_LIFE_S),
                               lambda a, b: (a[0] + b[0], a[1] + b[1]))
        cursor = float(self.store.get_cursor("analysis:memory") or 0.0)
        cold = not memory
        fresh = [h for h, p in self.packets.items() if cold or (p["first_seen"] or 0.0) > cursor]
        counts = self._count_links(Resolver(self.nodes, prior, p_unk, role_w), jobs, fresh)
        newest = max((self.packets[h]["first_seen"] or 0.0 for h in fresh), default=cursor)
        self.persist_out_links = {"counts": {k: tuple(v) for k, v in counts.items()}, "cursor": max(cursor, newest)}
        combined, sure = defaultdict(float), defaultdict(float)
        for part in (memory, counts):
            for k, (w, u) in part.items():
                combined[k] += w
                sure[k] += u
        self.memory_stats = {"pairs": len(combined), "weight": round(sum(combined.values()), 1), "cold_start": cold,
                             "fresh_packets": len(fresh), "new_links": len(counts), "half_life_d": MEMORY_HALF_LIFE_S / 86400}
        # final pass: learned prior + link memory, every packet
        self.link_memory = dict(combined)
        self.link_seen = {**self._aliased(self.store.link_last_seen(), max), **dict.fromkeys(counts, self.now)}
        self.resolver = Resolver(self.nodes, prior, p_unk, role_w, memory=self.link_memory, sure=sure)
        results = ordered_map(solve_job, self.resolver, jobs.values(), workers=self.cfg.get("workers"))
        for (h, job), r in zip(jobs.items(), results):
            kind, parents, hexes, anchors, root, ex, index, heard = job
            p = self.packets[h]
            if kind == "tree":
                p["res_tree"] = {key: r.hops[i] for key, i in index.items()} if r else {}
                p["pair_tree"] = {key: r.pairs[i] for key, i in index.items()} if r else {}
                p["map_tree"] = {key: (r.map[i], r.map_p[i]) for key, i in index.items()} if r else {}
            else:
                p["res_chain"] = r.hops if r else []
                p["pair_chain"] = r.pairs if r else []
                p["map_chain"] = list(zip(r.map, r.map_p)) if r else []
        self.validation = self._validate(jobs, prior, p_unk, role_w, combined, sure)
        # quality: per observed hop (each observation's path)
        hop_total = hop_unique = hop_conf = 0
        conf_sum = 0.0
        amb_by_size, tot_by_size = Counter(), Counter()
        for p in self.packets.values():
            if "res_tree" in p:
                seq = [(k[-1], r) for k, r in p["res_tree"].items()]
            else:
                hx = (p["fields"].get("trace_hops") if p["type"] == PT_TRACE else
                      max((o[4] for o in p["obs"]), key=len, default=[])) or []
                seq = list(zip(hx, p.get("res_chain", [])))
            for hx, (pk, cf, nc) in seq:
                sz = len(hx) // 2
                tot_by_size[sz] += 1
                hop_total += 1
                conf_sum += cf
                if nc == 1:
                    hop_unique += 1
                else:
                    amb_by_size[sz] += 1
                if cf >= 0.9:
                    hop_conf += 1
        self.resolution_quality = {
            "transmissions": hop_total,
            "share_single_candidate": hop_unique / hop_total if hop_total else None,
            "share_confident": hop_conf / hop_total if hop_total else None,
            "mean_posterior": conf_sum / hop_total if hop_total else None,
            "ambiguous_share_by_hash_size": {str(k): amb_by_size[k] / tot_by_size[k] for k in sorted(tot_by_size)},
            "transmissions_by_hash_size": {str(k): tot_by_size[k] for k in sorted(tot_by_size)},
        }

    def _validate(self, jobs, prior, p_unk, role_w, memory, sure):
        """Built-in check on hops whose answer is known: packets whose every hop is a 2-3 byte
        hash with a single candidate are truncated to 1 byte, where at least one hop becomes
        ambiguous, and resolved again with their own contribution taken out of the link memory.
        Reports accuracy of the joint path (MAP) and of the per-hop marginal, calibration (ECE,
        reliability bins) and the version 1 baseline (legacy prior, no memory)."""
        R = self.resolver_base
        picked = []
        for h in sorted(jobs):
            kind, parents, hexes, anchors, root, ex, index, heard = jobs[h]
            if len(hexes) < 2 or any(len(x) < 4 for x in hexes):
                continue
            truth = []
            for x in hexes:
                c = [pk for pk in R.candidates(x) if pk != ex]
                if len(c) != 1:
                    break
                truth.append(c[0])
            else:
                if any(len([pk for pk in R.candidates(x[:2]) if pk != ex]) > 1 for x in hexes):
                    picked.append((h, truth))
                    if len(picked) >= VALIDATION_MAX:
                        break
        if not picked:
            return {"ok": False, "reason": "no packet with 2-3 byte hops all known in this window"}
        mem, sure = dict(memory), dict(sure)
        for h, truth in picked:
            kind, parents, hexes, anchors, root, ex, index, heard = jobs[h]
            age = max(0.0, self.now - (self.packets[h]["first_seen"] or self.now))
            k = 0.5 ** (age / MEMORY_HALF_LIFE_S)
            for i, par in enumerate(parents):
                u = truth[par] if par >= 0 else (ex if kind == "tree" else None)
                if u and u != truth[i]:
                    key = (u, truth[i]) if u < truth[i] else (truth[i], u)
                    for part in (mem, sure):
                        if key in part:
                            part[key] = max(0.0, part[key] - k)
        current = Resolver(self.nodes, prior, p_unk, role_w, memory=mem, sure=sure)
        legacy = Resolver(self.nodes)
        bins = [[0, 0.0, 0] for _ in range(10)]
        n = ok_map = ok_marg = ok_legacy = amb = 0
        conf = 0.0
        for h, truth in picked:
            kind, parents, hexes, anchors, root, ex, index, heard = jobs[h]
            job = (kind, parents, [x[:2] for x in hexes], anchors, root, ex, index, heard)
            r, b = self._solve(current, job), self._solve(legacy, job)
            for i, t in enumerate(truth):
                n += 1
                amb += r.hops[i][2] > 1
                ok_map += r.map[i] == t
                hit = r.hops[i][0] == t
                ok_marg += hit
                ok_legacy += b.map[i] == t
                c = r.hops[i][1]
                conf += c
                cell = bins[min(9, int(c * 10))]
                cell[0] += 1
                cell[1] += c
                cell[2] += hit
        ece = sum(abs(c[2] - c[1]) for c in bins) / n
        return {"ok": True, "packets": len(picked), "hops": n, "ambiguous_share": round(amb / n, 3),
                "accuracy_map": round(ok_map / n, 4), "accuracy_marginal": round(ok_marg / n, 4),
                "accuracy_legacy": round(ok_legacy / n, 4), "mean_confidence": round(conf / n, 4), "ece": round(ece, 4),
                "reliability": [{"lo": k / 10, "hi": (k + 1) / 10, "n": c[0], "confidence": round(c[1] / c[0], 3) if c[0] else None,
                                 "accuracy": round(c[2] / c[0], 3) if c[0] else None} for k, c in enumerate(bins)]}

    def _discover_requesters(self) -> dict[int, str]:
        """DISCOVER_RESP carries the SNR at which the *responding repeater* heard the request.
        If no observer logged the zero-hop request, the requester is almost certainly an observer
        itself (observers do not log their own transmissions): the one that collected responses
        from the most responders for that tag."""
        req_tags = set()
        resp_by_tag: dict[int, dict[str, set]] = defaultdict(lambda: defaultdict(set))
        for p in self.packets.values():
            if p["type"] != PT_CONTROL:
                continue
            f = p["fields"]
            if f.get("ctrl") == "DISCOVER_REQ":
                req_tags.add(f.get("tag"))
            elif f.get("ctrl") == "DISCOVER_RESP" and len(f.get("pubkey", "")) == 64:
                for o in p["obs"]:
                    if not o[4]:
                        resp_by_tag[f["tag"]][o[0]].add(f["pubkey"])
        out = {}
        for tag, by_obs in resp_by_tag.items():
            if tag in req_tags:
                continue
            ranked = sorted(by_obs.items(), key=lambda kv: -len(kv[1]))
            if len(ranked) == 1 or len(ranked[0][1]) > len(ranked[1][1]):
                out[tag] = ranked[0][0]
        return out

    # -------------------------------------------------------------- evidence
    def evidence(self):
        """Walk every packet once and derive relay events, transmissions (airtime),
        links (topology) and link SNR samples."""
        self.relay_events: dict[str, dict[str, list]] = defaultdict(dict)  # node -> hash -> [ts, conf, observers]
        # node -> hashes relayed under a prefix of two bytes or more that only it has
        self.sure_relays: dict[str, set[str]] = defaultdict(set)
        self.own_tx: dict[str, list[tuple[float, set]]] = defaultdict(list)  # node -> (ts, observers) of own packets
        obs_first: dict[str, dict[str, float]] = defaultdict(dict)          # observer -> packet -> first ts
        self.airtime: dict[str, list[tuple[float, float]]] = defaultdict(list)  # node -> (ts, seconds)
        self.edges: dict[tuple[str, str], dict] = {}
        self.links = S.LinkSamples()
        self.rep_samples: list[tuple] = []   # (tx, rx, snr, kind): SNR measured by repeaters (radio model)
        self.pkt_stats = []
        region = self.region_nodes
        requesters = self._discover_requesters()
        self.discover_links = 0
        for p in self.packets.values():
            origin = self._origin(p)
            f_ = p["fields"]
            if origin and f_.get("ctrl") == "DISCOVER_RESP":
                rq = requesters.get(f_.get("tag"))
                if rq and rq != origin and f_.get("inbound_snr") is not None:
                    self.links.add(rq, origin, f_["inbound_snr"], "discover", self.dist(rq, origin))
                    self.rep_samples.append((rq, origin, f_["inbound_snr"], "discover"))
                    self.discover_links += 1
            ptype, route = p["type"], p["route"]
            first_ts = min(o[1] for o in p["obs"])
            touched_region = origin in region if origin else False
            region_relays: dict[str, float] = {}
            transmitters: dict[tuple, tuple[str | None, float, int]] = {}
            hop_counts = []
            fields = p["fields"]
            for (o_, t_, *_x) in p["obs"]:
                prev_t = obs_first[o_].get(p["hash"])
                if prev_t is None or t_ < prev_t:
                    obs_first[o_][p["hash"]] = t_
            if origin:
                self.own_tx[origin].append((first_ts, {o[0] for o in p["obs"] if not o[4]} or {o[0] for o in p["obs"]}))
            if ptype == PT_TRACE:
                snrs = fields.get("hop_snr") or []
                res = p.get("res_chain", [])
                pairs = p.get("pair_chain", [])
                for i in range(min(len(snrs), len(res))):
                    pk, cf, nc = res[i]
                    if pk and cf >= CONF_CERTAIN:
                        self._relay(pk, p["hash"], first_ts, cf, None, nc == 1 and len(fields["trace_hops"][i]) >= 4)
                        if pk in region:
                            touched_region = True
                            if pk in self.region_relays:
                                region_relays[pk] = max(cf, region_relays.get(pk, 0.0))
                    if i >= 1 and i < len(pairs) and pairs[i]:
                        u, v, pj = pairs[i]          # joint posterior of the two ends of this hop
                        if u and v and u != v and pj >= CONF_CERTAIN:
                            self.links.add(u, v, snrs[i], "trace", self.dist(u, v))
                            if pj >= 0.8:
                                self.rep_samples.append((u, v, snrs[i], "trace"))
                            self._edge(u, v, pj, p["hash"], first_ts)
                hop_counts.append(len(snrs))
                # one transmission per trace hash (the hash covers the path length): the k-th
                # repeater's, or the sender's before any hop
                k = len(snrs)
                if k == 0:
                    transmitters[()] = (origin, 1.0 if origin else 0.0, 0)
                elif k <= len(res):
                    transmitters[("#t",)] = (res[k - 1][0], res[k - 1][1], k)
            elif route in (0, 1):
                for (obs, ts, snr, rssi, path) in p["obs"]:
                    hop_counts.append(len(path))
                    if obs in region and not path:
                        touched_region = True
                    if not path:
                        transmitters.setdefault((), (origin, 1.0 if origin else 0.0, 0))
                        if origin and snr is not None:
                            self.links.add(origin, obs, snr, "obs", self.dist(origin, obs))
                        continue
                    tree, ptree = p["res_tree"], p.get("pair_tree", {})
                    res = [tree[tuple(path[:k + 1])] for k in range(len(path))]
                    for k, (pk, cf, nc) in enumerate(res):
                        if pk:
                            self._relay(pk, p["hash"], ts, cf, obs, nc == 1 and len(path[k]) >= 4)
                            if pk in region and cf >= 0.5:
                                touched_region = True
                                if pk in self.region_relays:
                                    region_relays[pk] = max(cf, region_relays.get(pk, 0.0))
                        transmitters.setdefault(tuple(path[:k + 1]), (pk, cf, k + 1))
                        pair = ptree.get(tuple(path[:k + 1]))
                        if pair and pair[0] and pair[1] and pair[2] >= 0.5:
                            self._edge(pair[0], pair[1], pair[2], p["hash"], ts)
                    transmitters.setdefault((), (origin, 1.0 if origin else 0.0, 0))
                    last, lc, _ = res[-1]
                    if last and lc >= 0.7 and snr is not None and last != obs:
                        self.links.add(last, obs, snr, "obs", self.dist(last, obs))
                        if obs in self.nodes:
                            self._edge(last, obs, lc, p["hash"], ts)
            else:  # direct routes: path shrinks as each hop removes itself
                longest = max((o[4] for o in p["obs"]), key=len, default=[])
                res = p.get("res_chain", [])
                for pair in p.get("pair_chain", [])[1:]:
                    if pair and pair[0] and pair[1] and pair[2] >= 0.5:
                        self._edge(pair[0], pair[1], pair[2], p["hash"], first_ts, direct=True)
                for (obs, ts, snr, rssi, path) in p["obs"]:
                    hop_counts.append(len(path))
                    k = len(longest) - len(path)
                    if obs in region:
                        touched_region = True
                    if k >= 1 and longest[k:] == path:
                        for j in range(k):
                            pk, cf, nc = res[j]
                            if pk:
                                self._relay(pk, p["hash"], ts, cf, obs, nc == 1 and len(longest[j]) >= 4)
                                if pk in region and cf >= 0.5:
                                    touched_region = True
                                    if pk in self.region_relays:
                                        region_relays[pk] = max(cf, region_relays.get(pk, 0.0))
                        tx, tcf, _ = res[k - 1]
                        transmitters.setdefault(tuple(path) + ("#d",), (tx, tcf, len(path)))
                        if tx and tcf >= 0.7 and snr is not None and tx != obs:
                            self.links.add(tx, obs, snr, "obs", self.dist(tx, obs))
                    elif k == 0 and not path and origin and snr is not None:
                        self.links.add(origin, obs, snr, "obs", self.dist(origin, obs))
                        transmitters.setdefault(("#o",), (origin, 1.0, 0))
            # airtime per distinct transmission
            fan = 0
            flood_air = relay_air = 0.0
            for key, (tx, cf, nh) in transmitters.items():
                fan += 1
                nbytes = 2 + (4 if p["transport"] else 0) + nh * self._hash_size_of(p, key) + p["payload_len"]
                if ptype == PT_TRACE:          # one SNR byte per hop done
                    nbytes = 2 + (4 if p["transport"] else 0) + nh + p["payload_len"]
                seconds = self.toa(nbytes)
                flood_air += seconds
                if nh > 0:
                    relay_air += seconds
                if tx and cf >= CONF_CERTAIN:
                    self.airtime[tx].append((first_ts, seconds))
            self.pkt_stats.append({
                "hash": p["hash"], "ts": first_ts, "type": ptype, "route": route,
                "airtime_s": flood_air, "relay_airtime_s": relay_air,
                "hops": max(hop_counts) if hop_counts else 0, "region": touched_region,
                "region_relays": sum(region_relays.values()), "fanout": fan, "n_obs": len(p["obs"]),
                "hash_size": self._hash_size_of(p, None), "origin_region": bool(origin and origin in region),
                "observers": {o[0] for o in p["obs"]}, "transport": p["transport"],
            })

        self.obs_clock = {o: sorted(d.values()) for o, d in obs_first.items()}
        self.last_reception = max((ob[1] for p in self.packets.values() for ob in p["obs"]), default=None)
        self.data_now = min(self.now, self.last_reception) if self.last_reception is not None else self.now

    def _obs_count(self, o: str, t_from: float, t_to: float | None = None) -> int:
        ts = self.obs_clock.get(o)
        if not ts:
            return 0
        hi = len(ts) if t_to is None else bisect.bisect_right(ts, t_to)
        return hi - bisect.bisect_right(ts, t_from)

    def _exposure_gaps(self, times, weights, exposure):
        B = ACC.backend() if len(times) >= 64 else None
        if B is None:
            return [exposure(self.t0, times[0])] + [exposure(a, b) for a, b in zip(times, times[1:])]
        np = B.np
        boundaries = np.asarray([self.t0, *times])
        gaps = np.zeros(len(times))
        for observer, weight in weights.items():
            if observer not in self._obs_clock_arrays:
                self._obs_clock_arrays[observer] = np.asarray(self.obs_clock.get(observer, ()))
            indices = np.searchsorted(self._obs_clock_arrays[observer], boundaries, side="right")
            gaps += weight * np.diff(indices)
        return gaps.tolist()

    def _hash_size_of(self, p, key):
        for o in p["obs"]:
            if o[4]:
                return max(1, len(o[4][0]) // 2)
        return 1

    def _relay(self, pk, h, ts, cf, obs, sure=False):
        if sure and cf >= CONF_CERTAIN:
            self.sure_relays[pk].add(h)
        ev = self.relay_events[pk].get(h)
        if ev is None:
            self.relay_events[pk][h] = [ts, cf, {obs} if obs else set()]
        else:
            ev[0] = min(ev[0], ts)
            ev[1] = max(ev[1], cf)
            if obs:
                ev[2].add(obs)

    def _edge(self, u, v, w, h, ts, direct=False):
        if u == v:
            return
        key = (u, v) if u < v else (v, u)
        e = self.edges.get(key)
        if e is None:
            e = self.edges[key] = {"w": 0.0, "pk": set(), "last": 0.0, "dir": Counter()}
        if h not in e["pk"]:
            e["pk"].add(h)
            e["w"] += w
        e["last"] = max(e["last"], ts)
        e["dir"][(u, v)] += 1

    # -------------------------------------------------------------- liveness
    def _p_failed(self, silence_s: float) -> float:
        """Prior probability that the repeater failed at some point during a silence of this length."""
        rate = float(self.cfg.get("liveness", {}).get("failures_per_day", FAILURES_PER_DAY))
        return 1.0 - math.exp(-rate * max(silence_s, 0.0) / 86400.0)

    def _stored_silences(self, metric) -> dict[str, dict]:
        """``_silence_history`` of one metric."""
        out = {}
        if self.store is not None:
            first = int(self.t0 // 3600)
            c = self.store.conn
            tracked = dict(c.execute("SELECT scope, COUNT(*) FROM hourly WHERE metric=? AND hour < ? "
                                     "GROUP BY scope", (metric, first)).fetchall())
            for pk, run, n, last, sure, rn, lead in c.execute("""
                    WITH r AS (SELECT scope, hour, value, ROW_NUMBER() OVER (PARTITION BY scope ORDER BY hour) AS rn
                               FROM hourly WHERE metric=? AND hour < ?),
                         a AS (SELECT scope, hour, value, rn,
                                      rn - LAG(rn) OVER (PARTITION BY scope ORDER BY hour) - 1 AS run
                               FROM r WHERE value > 0)
                    SELECT scope, run, COUNT(*), MAX(hour), MAX(CASE WHEN value >= ? THEN hour END), MAX(rn), MIN(rn)
                    FROM a GROUP BY scope, run""", (metric, first, CONF_CERTAIN)).fetchall():
                h = out.setdefault(pk, {"runs": {}, "active": 0, "last": 0, "sure": None, "hours": 0, "lead": lead})
                h["active"] += n
                h["last"] = max(h["last"], last)
                h["hours"] = max(h["hours"], rn)
                h["lead"] = min(h["lead"], lead)
                if sure is not None:
                    h["sure"] = max(h["sure"] or 0, sure)
                if run:
                    h["runs"][run] = n
            for pk, h in out.items():
                h["idle"] = tracked.get(pk, h["hours"]) - h["hours"]
                h["hours"] -= h.pop("lead") - 1      # the hours before the first active one are no silence of its own
        return out

    def _silence_history(self) -> dict[str, dict]:
        """Each repeater's whole stored history before this window (store.hourly 'events', one row
        per tracked hour, never pruned): its silent runs (tracked empty hours between two active
        hours, the current silence excluded), its active hours, its tracked hours from the first to the last
        active one, that hour, the last one holding evidence as certain as a window's
        (``sure``) and the tracked empty hours since (``idle``).

        Also fills ``identified``: the repeaters that relayed under a prefix only they have in
        HIST_MIN_ACTIVE hours. Those alone ('sure') and their own packets tell whether they live. A
        one-byte hop goes to the best of its candidates even when the relay is none of them, and
        that kept repeaters "up" for days after their last relay."""
        # shortcut: rescans all of hourly each run (~5 s for 400 repeaters x 1 year on SQLite),
        # keep a per-node running summary in model_state if that grows past what a run can afford
        if self._hist is None:
            self._hist = self._stored_silences("events")
            sure = self._stored_silences("sure")
            # one who shares its two bytes with another relay is named for sure by no hop of that size
            idx = self.resolver_base.idx[2] if self.resolver_base else {}
            for pk in sure.keys() | self.sure_relays.keys():
                now = {int(self.relay_events[pk][h][0] // 3600) for h in self.sure_relays.get(pk, ())}
                if (sure.get(pk, {"active": 0})["active"] + len(now) >= HIST_MIN_ACTIVE
                        and len(idx.get(pk[:4], ())) < 2):
                    self.identified.add(pk)
                    self._hist.pop(pk, None)
                    if pk in sure:
                        self._hist[pk] = sure[pk]
        return self._hist

    def _history_with(self, pk, hours: set[int]) -> dict | None:
        """The stored history followed by this window's active ``hours``: the silence that ended on
        the first of them counts as one the repeater survived. Without it a repeater heard every
        other day looked busier than it is, and its P(alive) rose when the packet left the window."""
        h = self._silence_history().get(pk)
        if not hours:
            return h
        first, hrs = int(self.t0 // 3600), sorted(hours)
        gaps = [b - a - 1 for a, b in zip(hrs, hrs[1:])]
        if h:
            gaps.append(h["idle"] + hrs[0] - first)
        runs = Counter(h["runs"] if h else ())
        runs.update(g for g in gaps if g > 0)
        return {"runs": runs, "active": len(hrs) + (h["active"] if h else 0), "last": hrs[-1],
                "hours": (h["hours"] + h["idle"] + hrs[-1] - first + 1) if h else hrs[-1] - hrs[0] + 1}

    @staticmethod
    def _p_quiet_hist(h, x_h: float) -> float:
        """P(alive repeater already silent x_h hours) over its stored silent runs, length-biased with a
        smooth tail like the window's estimate (hour-binned: a run of L empty hours counts as L hours)."""
        runs = h["runs"]
        m = (sum(L * c for L, c in runs.items()) / sum(runs.values())) if runs else 1.0
        tail = max(m, *runs) if runs else m
        return (sum(c * max(L - x_h, 0.0) for L, c in runs.items()) + m * math.exp(-x_h / tail)) / (h["hours"] + m)

    def _last_heard(self) -> dict[str, list]:
        """{repeater: [last sign of life, "relay" or "advert", P(alive), last relay]} as the previous
        run left it (persist): the exact time of a sign of life that has left the window."""
        if self._heard is None:
            state = (self.store.get_state("last_heard") if self.store is not None else None) or {}
            # P(alive) of another rule says nothing about this one
            same = state.get("rules") == HI.RULES
            self._silence_history()          # fills identified
            self._heard = {pk: [ts, basis, p if same else None, relay]
                           for pk, (ts, basis, p, relay) in state.get("nodes", {}).items()
                           if ts <= self.data_now and (same or pk not in self.identified)}
        return self._heard

    def _sign(self, pk) -> float:
        """The last time a repeater named itself for sure: its advert, or a relay under a prefix only it has."""
        relays = [self.relay_events[pk][h][0] for h in self.sure_relays.get(pk, ())]
        hist = self._silence_history().get(pk) if pk in self.identified else None
        return max([self.node_meta.get(pk, {}).get("last_advert") or 0.0, *relays] + ([(hist["last"] + 1) * 3600.0] if hist else []))

    def _replaced(self, nodes) -> set[str]:
        """The keys of ``nodes`` a repeater left for another when it was reinstalled: a relay of the same
        name and role within REPLACED_KM gave a sign of life after their last one, and appeared after
        it or has been the only one of the two for RETIRE_S."""
        named = defaultdict(list)
        for pk, n in self.nodes.items():
            if n.name and n.loc and n.adv_type in (2, 3):
                named[n.name.strip(), n.adv_type].append(pk)
        out = set()
        for pks in named.values():
            signs = {pk: self._sign(pk) for pk in pks} if len(pks) > 1 else {}
            for a in nodes & signs.keys():
                for b in signs:
                    if (signs[a] < signs[b] and haversine_km(*self.nodes[a].loc, *self.nodes[b].loc) <= REPLACED_KM
                            and (signs[a] < (self.node_meta.get(b, {}).get("first_seen") or 0.0)
                                 or self.data_now - signs[a] > RETIRE_S)):
                        out.add(a)
        return out

    def liveness(self, exclude_observer: str | None = None, nodes=None) -> dict[str, dict]:
        """P(alive) from the silence since the last evidence, measured in *observer exposure*
        rather than wall-clock time: a silence only counts against a node if the observers that
        normally capture its traffic kept capturing packets meanwhile. An observer outage (or the
        collector lagging) therefore never looks like a repeater outage.

        ``detect_h`` is the silence, in hours, after which P(alive) falls below one half: how fast
        an outage of this repeater shows at all (None: not within RETIRE_S)."""
        out = {}
        main = nodes is None and exclude_observer is None
        nodes = self.region_relays if nodes is None else nodes
        heard = self._last_heard()
        self._silence_history()
        replaced = self._replaced(nodes)
        horizon = self.data_now - SETTLE_S
        for pk in nodes:
            events = self.relay_events.get(pk, {})
            relayed = ([events[h] for h in self.sure_relays.get(pk, ())] if pk in self.identified else list(events.values()))
            times, active, last_relay, n = [], set(), None, 0.0
            share: dict[str, float] = defaultdict(float)
            excluded = {exclude_observer} if exclude_observer else set()
            for k, (ts, cf, obss) in enumerate(relayed + [[t, 1.0, o] for (t, o) in self.own_tx.get(pk, ())]):
                if excluded and obss == excluded:
                    continue
                if cf >= CONF_CERTAIN:
                    times.append(ts)
                    if k < len(relayed):
                        last_relay = max(last_relay or 0.0, ts)
                active.add(int(ts // 3600))
                n += cf
                kept = [o for o in obss if o != exclude_observer]
                for o in kept:
                    share[o] += cf / len(kept)
            meta = self.node_meta.get(pk, {})
            last_adv = meta.get("last_advert")
            before = heard.get(pk)
            last = max(times) if times else None
            tot = sum(share.values())
            since = None if last is None else "relay" if last == last_relay else "advert"
            window = hist = detect = None
            gaps = []

            def p_after(silence, x):
                """P(alive) after a silence of (seconds, observer exposure), from what is known of the repeater."""
                p_quiet = max(window(x) if window else 0.0,
                              self._p_quiet_hist(hist, max(silence - SETTLE_S, 0.0) / 3600.0) if hist else 0.0)
                q = self._p_failed(silence)
                alive = (1 - q) * p_quiet
                return alive / (alive + q) if q else 1.0
            if last is not None and tot > 0:
                w = {o: v / tot for o, v in share.items()}
                expo = lambda a, b=None: sum(wi * self._obs_count(o, a, b) for o, wi in w.items())
                x = expo(last, horizon) if last < horizon else 0.0   # exposure since the last evidence
                ts_sorted = sorted(set(times))
                gaps = self._exposure_gaps(ts_sorted, w, expo)
                gaps = [g for g in gaps if g > 0]
                mean_g = sum(gaps) / len(gaps) if gaps else 0.0
                total = expo(self.t0)
                rate = n / total if total > 0 else 0.0
                # silences this repeater already had on any stored day, not only in this window
                stored = self._silence_history().get(pk) or {"active": 0}
                hist = self._history_with(pk, active)
                if (stored if len(gaps) >= 4 else hist)["active"] < HIST_MIN_ACTIVE:
                    hist = None             # the window's own packets time a silence better than a few hours do
                if len(gaps) >= 4:
                    max_g, sum_g = max(gaps), sum(gaps)
                    expected = x / mean_g if mean_g > 0 else None
                    # length-biased residual life of the node's own (bursty) inter-evidence process:
                    # P(silence already >= x | alive) = sum(max(g - x, 0)) / sum(g), with a smooth tail
                    window = lambda x: (sum(max(g - x, 0.0) for g in gaps) + mean_g * math.exp(-x / max(max_g, mean_g))) / (sum_g + mean_g)
                else:
                    expected = rate * x
                    n_eff = max(1.0, min(n, 10.0))
                    window = lambda x: (1.0 + rate * x / n_eff) ** (-n_eff)
                p, basis = p_after(self.data_now - last, x), "packets"
                per_s = total / (horizon - self.t0)
            elif last is not None:
                expected, p, basis = None, 0.8, "packets"
            else:
                expected = None
                adv_age = (self.data_now - last_adv) / 3600.0 if last_adv else None
                hist = self._silence_history().get(pk)
                # the exact time while the window still held it, else the end of its stored hour
                if before:
                    last, since, _p, last_relay = before
                elif hist:
                    last, since = ((hist["sure"] or hist["last"]) + 1) * 3600.0, "hour"
                if last is not None and last_adv and last < last_adv <= self.data_now:
                    last, since = last_adv, "advert"
                if hist and hist["active"] >= HIST_MIN_ACTIVE and self.data_now - last <= RETIRE_S:
                    # silent for the whole window: judge the silence against the stored history
                    # instead of dropping the repeater to idle/retired after one day
                    p, basis, per_s = p_after(self.data_now - last, 0.0), "packets", 0.0
                elif (before and before[2] is not None and before[2] < 0.5 and abs(before[0] - last) < 1.0
                      and self.data_now - last <= 72 * 3600):
                    # too little history to judge by, but already found down in this same silence:
                    # its last packet leaving the window is no sign of life
                    p, basis, hist = before[2], "packets", None
                elif adv_age is not None and adv_age <= 50:
                    p, basis = 0.6, "advert-only"
                elif adv_age is not None and adv_age <= 72:
                    p, basis = 0.3, "advert-only"
                else:
                    p, basis = 0.05, "none"
            if pk in replaced or (last is not None and self.data_now - last > RETIRE_S):
                p, basis, window, hist = 0.05, "none", None, None
                if pk in replaced:
                    last, since, last_relay = self._sign(pk) or None, "advert", None
            if window or (hist and basis == "packets"):      # an estimate, not a default
                if before and before[2] is not None and abs(before[0] - last) < 1.0:
                    p = min(p, before[2])       # one silence: P(alive) never rises without a packet
                if self.data_now - last < MIN_SILENCE_S:
                    p = max(p, 0.9)
                if main:
                    if hist and len(gaps) < 4:
                        window = None      # what is left of a busy day once it slid out of the window
                    lo, hi = MIN_SILENCE_S, RETIRE_S
                    if p_after(hi, hi * per_s) < 0.5:
                        for _ in range(12):
                            mid = math.sqrt(lo * hi)
                            lo, hi = (mid, hi) if p_after(mid, mid * per_s) >= 0.5 else (lo, mid)
                        detect = hi / 3600.0
            if p >= 0.9:
                status = "up"
            elif p >= 0.5:
                status = "uncertain"
            elif p >= 0.1:
                status = "likely-down"
            else:
                status = "down"
            if basis == "advert-only":
                status = "idle"
            elif basis == "none":
                status = "retired"
            gap = max(0.0, (self.data_now - last) / 3600.0) if last is not None and basis == "packets" else None
            out[pk] = {
                "p_alive": p, "status": status, "basis": basis, "last": last, "gap_h": gap,
                "rate_h": n / self.W, "events": n, "observers": len(share),
                "expected_missing": expected, "since_basis": since, "last_relay": last_relay, "detect_h": detect,
            }
        if main:
            self.persist_out["last_heard"] = {"rules": HI.RULES, "nodes": {
                # only an estimate is worth keeping: an advert-only default says nothing of a silence
                pk: [round(lv["last"], 1), lv["since_basis"],
                     round(lv["p_alive"], 4) if lv["basis"] == "packets" else None, lv["last_relay"]]
                for pk, lv in out.items() if lv["last"] is not None}}
        return out

    # -------------------------------------------------------------- topology
    def _spof(self, topo) -> dict[str, list[str]]:
        """Cut vertices that matter here: a regional relay, or any relay whose loss cuts off regional nodes."""
        bc = topo.get("betweenness", {})
        keep = [(a, c) for a, c in topo["impact"].items() if c and (a in self.region_relays or set(c) & self.region_nodes)]
        # worst first; ties broken by centrality then key, so the "worst" one is stable between runs
        return dict(sorted(keep, key=lambda x: (-len(x[1]), -bc.get(x[0], 0.0), x[0])))

    def topology(self, live: dict[str, dict]):
        center, R = self.region_center, self.region_radius
        alive = {pk for pk, v in live.items() if v["p_alive"] >= 0.5}
        wide = set()
        for (u, v), e in self.edges.items():
            if e["w"] < EDGE_MIN_W:
                continue
            for x in (u, v):
                loc = self.loc_of(x)
                if x in self.region_nodes or (loc and haversine_km(center[0], center[1], loc[0], loc[1]) <= R * 2.5):
                    wide.add(x)
        adj: dict[str, set[str]] = defaultdict(set)
        far: dict[str, set[str]] = defaultdict(set)      # position_status only
        for (u, v), e in self.edges.items():
            if e["w"] >= EDGE_MIN_W and u in wide and v in wide:
                side = far if self.too_far(u, v) else adj
                side[u].add(v)
                side[v].add(u)
        adj = dict(adj)
        bc = G.betweenness(adj) if adj else {}
        core = G.core_number(adj) if adj else {}
        # A listener can hear two relays without forwarding between them. Neighbours across
        # the border must also have a relay role and pass the same liveness test.
        outside = self.liveness(nodes=(wide & self.nodes.keys()) - self.region_relays)
        transit = alive | {pk for pk, lv in outside.items()
                           if self.nodes[pk].adv_type in (2, 3, None) and lv["p_alive"] >= 0.5}
        live_adj = {u: vs & transit for u, vs in adj.items() if u in transit}
        far = {u: near for u, vs in far.items() if u in transit and (near := vs & transit)}
        blocks = []
        aps, bridges = G.articulation_points(live_adj, blocks=blocks)
        region_alive = alive & self.region_relays
        comps = G.components(live_adj)
        main = min(comps, key=lambda c: (-len(c), -len(c & region_alive), min(c)), default=set())
        impact = G.isolation_impact(live_adj, aps, focus=region_alive, main=main)
        # A beacon alone tells us nothing about relaying. Include isolated forwarders,
        # even when none of their links cleared the topology's two-packet threshold.
        peers = {pk for pk in region_alive if live_adj.get(pk) or
                 any(cf >= CONF_CERTAIN for _, cf, _ in self.relay_events.get(pk, {}).values())}
        # Paths, unlike the map, also take the links of the past week. A link
        # joins two fixed sites: 81 % of a day's links are seen again the next day and as many two
        # days later, and two thirds of the missing ones show below the threshold. A day's window
        # only holds the links whose traffic passed an observer that day.
        path_adj = {u: set(vs) for u, vs in live_adj.items()}
        recalled = 0
        for (u, v), w in self.link_memory.items():
            if (w >= EDGE_MIN_W and self.now - self.link_seen.get((u, v), 0.0) <= PATH_MEMORY_S
                    and u in transit and v in transit and v not in path_adj.get(u, ())
                    and not self.too_far(u, v)):
                path_adj.setdefault(u, set()).add(v)
                path_adj.setdefault(v, set()).add(u)
                recalled += 1
        # A single point of failure has no way around it in either graph: today's alone blames a
        # repeater whose neighbours reached the mesh another way yesterday.
        week_adj = {u: set(vs) for u, vs in path_adj.items()}
        if recalled:
            week_aps, week_bridges = G.articulation_points(week_adj)
            week_comps = G.components(week_adj)
            main = min(week_comps, key=lambda c: (-len(c), -len(c & region_alive), min(c)), default=set())
            around = G.isolation_impact(week_adj, week_aps, focus=region_alive, main=main)
            aps, bridges = aps & week_aps, bridges & week_bridges
            impact = {a: both for a, cut in impact.items() if (both := [x for x in cut if x in set(around.get(a, ()))])}
        # A forwarder received what it relayed: it has a link. One seen too rarely for the
        # two-packet threshold is under-observed, not cut off: it joins the path count as a
        # leaf on its heaviest raw link, so the pillar does not follow where the observers are.
        loose, hang = {pk for pk in peers if not path_adj.get(pk)}, {}
        for (u, v), e in self.edges.items():
            for a, b in ((u, v), (v, u)):
                if a in loose and b in transit and not self.too_far(a, b) and e["w"] > hang.get(a, (0.0, None))[0]:
                    hang[a] = (e["w"], b)
        for a, (_, b) in hang.items():
            path_adj.setdefault(a, set()).add(b)
            path_adj.setdefault(b, set()).add(a)
        path_comps, path_blocks = comps, blocks
        if hang or recalled:
            path_blocks = []
            G.articulation_points(path_adj, blocks=path_blocks)
            path_comps = G.components(path_adj)
        paths = G.peer_connectivity(path_comps, path_blocks, peers)
        in_main = len(region_alive & main)
        deg2 = sum(len(week_adj.get(pk, ())) >= 2 for pk in region_alive)
        exposed = set()
        for a, cut in impact.items():
            exposed |= set(cut) & region_alive
        return {
            "adj": adj, "far": far, "betweenness": bc, "core": core, "aps": aps, "bridges": bridges,
            "impact": impact, "main_share": in_main / len(region_alive) if region_alive else 0.0,
            "deg2_share": deg2 / len(region_alive) if region_alive else 0.0,
            "exposed_share": len(exposed) / len(region_alive) if region_alive else 0.0,
            "exposed": exposed, "n_region_alive": len(region_alive), "wide": wide,
            "outside": outside, "peer_paths": paths, "n_peers": len(peers), "n_hung": len(hang), "n_recalled": recalled,
            # today's links; with those of the past week; with the under-observed relays hung on them
            "live_adj": live_adj, "week_adj": week_adj, "path_adj": path_adj,
            "alive": alive, "region_alive": region_alive, "main": main,
        }

    # ---------------------------------------------------------------- signal
    def signal_model(self, exclude_rx: str | None = None):
        links = self.links.links(min_n=2, exclude_rx=exclude_rx)
        return S.fit(links), links

    REF_KM = 5.0

    def ref_margins(self, model, min_links: int = 1) -> dict[str, float]:
        """Per regional repeater: expected SNR margin over the demod floor for an *average*
        receiver at a reference distance of 5 km, from the debiased model (receiver bias removed,
        distance normalised). Needs the node to be heard on >= min_links distinct links."""
        if not model.get("ok"):
            return {}
        out = {}
        for pk in self.region_relays:
            if model["tx_n"].get(pk, 0) >= min_links:
                out[pk] = min(S.predict(model, pk, None, self.REF_KM), 15.0) - self.floor
        return out

    _wmedian = staticmethod(H.wmedian)

    def _rf_inputs(self, fit: dict | None = None):
        """(margins, to_score) of the RF pillar: per regional repeater with measured links, the mean
        open-path SNR at 5 km over the decode threshold for an average receiver, from the radio
        model or a refit of it, and the function that turns such a margin into the score: the
        probability that a link of that repeater to an average receiver 5 km away works, blockage
        and link shadowing included (RM.p_link). ({}, None) when the radio model is unavailable.

        The margin alone is not pinned down by the data: blockage with a gentle slope and open
        links with a steep slope and wide shadowing explain the silent pairs about equally well.
        The link probability is what the counted attempts constrain. On the Brussels data of
        5 December 2026 the margin read -9.6 dB, an RF score of 1 through Phi(margin / fading),
        for a 22 % link probability at 5 km; the day before, further along the ridge, +0.2 dB
        gave 52."""
        radio = self.radio["model"]
        if not radio.get("ok"):
            return {}, None
        fit = fit or radio
        measured = fit.get("tx_measured", {})
        margins = {pk: RM.mean_snr(fit, self.REF_KM, fit["tx"][pk]) - fit["c"]
                   for pk in self.region_relays if measured.get(pk, 0) and pk in fit["tx"]}
        if not margins:
            return margins, None
        m0 = RM.mean_snr(radio, self.REF_KM) - radio["c"]      # the margin of an average repeater in this fit
        p_open, tau = RM.p_open(radio, self.REF_KM), radio["tau"]
        fresh = lambda m: 100.0 * p_open * RM.t4_cdf(m / tau)
        keep, past = self.rf_past(lambda e: fresh(m0 + e))
        if not keep:
            return margins, fresh

        def to_score(m):
            x = min(max(m - m0 - self.RF_EFFECTS[0], 0.0), len(past) - 1.0)
            i = min(int(x), len(past) - 2)
            return keep * (past[i] + (past[i + 1] - past[i]) * (x - i)) + (1.0 - keep) * fresh(m)
        return margins, to_score

    RF_EFFECTS = range(-20, 21)             # transmit effects (dB) at which the past RF curve is kept
    RF_ENVIRONMENT_S = 7 * 86400.0          # half-life of the environment behind the RF pillar

    def rf_past(self, fresh) -> tuple:
        """(keep, past): the RF score of a repeater by transmit effect (RF_EFFECTS) as the past runs
        had it, and the weight it keeps against this run's (``fresh``, a function of the effect):
        a half-life of a week. (0.0, None) on a first run. Stores the blend for the next run.

        The level, slope, blockage and shadowing of the radio model describe the terrain, which does
        not change from one run to the next; their fit does, with the observers that are up. Seen
        by 75, 50 and 25 % of the observers (18 December 2026, three draws each), the pillar moved
        by 6.0, 11.4 and 23.4 points (RMS) on the window's own fit, and by 0.5, 1.3 and 0.7 with
        the environment of the full fit: the repeaters' transmit effects hold, the environment does
        not. A change of the whole fleet at once shows within weeks; one repeater's, at once."""
        if self._rf_past is None:
            keep, past, curve = 0.0, None, [fresh(e) for e in self.RF_EFFECTS]
            state = self.store.get_state("rf_environment")
            if isinstance(state, dict) and state.get("version") == RM.FIT_VERSION \
                    and isinstance(state.get("t"), (int, float)) and state["t"] <= self.now \
                    and len(state.get("curve") or ()) == len(curve):
                keep, past = 0.5 ** ((self.now - state["t"]) / self.RF_ENVIRONMENT_S), state["curve"]
                curve = [keep * a + (1.0 - keep) * b for a, b in zip(past, curve)]
            self.persist_out["rf_environment"] = {"version": RM.FIT_VERSION, "t": self.now, "curve": curve}
            self._rf_past = keep, past
        return self._rf_past

    def rf_score(self, margins: dict[str, float], importance: dict[str, float], to_score=None):
        m = self._wmedian([(v, importance.get(pk, 0.2)) for pk, v in margins.items()])
        if m is None:
            return None
        return to_score(m) if to_score else 100.0 * _clip((m - 3.0) / 12.0)

    # ----------------------------------------------------------- radio model
    DUP_SHARE = 0.05      # observers with more duplicate receptions than this log every copy they hear
    RADIO_ANCHOR_S = 86400  # a cold radio fit re-anchors the warm starts at least once a day
    EXPONENT_DAYS = 14    # daily cold fits whose path-loss exponents give the published range
    SCATTER_MAX = 2500    # links drawn in the radio-model scatter

    def radio_model(self):
        """Receiver calibration + censored hierarchical link model (radio.py): the links of the
        window (radio_links), then the fit."""
        rc = self.cfg.get("radio_model", {})
        R = self.radio_links()
        links, c = R["links"], R["c"]
        # Warm starts begin from the day's cold fit, never from the previous run: chained from run
        # to run, each warm fit stopped after a few cycles a little further along the flat ridge
        # between blockage and a steep slope (blockage logit -2.48 to -2.79 over 60 runs on
        # unchanged data, every run "converged"), so the parameters depended on the run history.
        anchor = self.store.get_state("radio_anchor")
        init, exponents = None, []
        if isinstance(anchor, dict) and anchor.get("version") == RM.FIT_VERSION and isinstance(anchor.get("t"), (int, float)):
            exponents = anchor.get("exponents") or []
            if 0 <= self.now - anchor["t"] < self.RADIO_ANCHOR_S:
                init = anchor.get("state")
        model = self._stage("radio", RM.fit, links, c, sigma_tx=float(rc.get("sigma_tx_db", 8.0)), sigma_rx=float(rc.get("sigma_rx_db", 6.0)),
                            boot=30, init=init, keep_state=True, bw_khz=self.bw, workers=self.cfg.get("workers"))
        if model.get("compute"):
            self.compute["radio"] = model["compute"]
        if model.get("ok") and not model["converged"]:
            print(f"[radio] fit stopped after {model['iterations']} evaluations without converging "
                  f"(last change {model['last_change']:.1f} times the tolerance)", file=sys.stderr)
        elif model.get("ok") and not model["warm_start"]:
            # an unfinished fit would seed every warm start of the day
            exponents = [*exponents, [self.now, round(model["path_loss_exponent"], 3)]][-self.EXPONENT_DAYS:]
            self.persist_out["radio_anchor"] = {"version": RM.FIT_VERSION, "t": self.now, "state": RM.export_state(model),
                                                "exponents": exponents}
        if len(exponents) >= self.EXPONENT_DAYS // 2:
            # how far the daily fits disagree: exponent_ci holds the rest of the model fixed and covers little of it
            model["exponent_range"] = [min(e for _, e in exponents), max(e for _, e in exponents)]
        self.radio = {"model": model, **R}

    def receiver_calibration(self):
        if self._calibration is None:
            rc = self.cfg.get("radio_model", {})
            nf = float(rc.get("noise_figure_db", RM.NOISE_FIGURE_DB))
            sat = float(rc.get("sat_snr", RM.SAT_SNR))
            thermal = RM.thermal_floor_dbm(self.bw, nf)
            per_rx = defaultdict(list)
            for p in self.packets.values():
                for o, ts, snr, rssi, _ in p["obs"]:
                    if RM.valid_snr(snr):
                        per_rx[o].append((ts, snr, rssi))
            cal = {o: RM.calibrate_receiver(xs, thermal, self.observers.get(o, {}).get("noise_floor"), sat)
                   for o, xs in per_rx.items()}
            all_snr = [s for xs in per_rx.values() for _, s, _ in xs]
            c = RM.decode_threshold(all_snr, self.floor)
            self._calibration = cal, all_snr, c, thermal, nf, sat
        return self._calibration

    def radio_links(self) -> dict:
        """The window's radio links: receiver calibration, samples and attempts (radio.py).

        Samples: every flood reception whose transmitter is resolved with posterior >= 0.9 (or is
        the signed origin), de-saturated with RSSI, plus SNR measured by repeaters (TRACE,
        DISCOVER_RESP). Attempts: for observers that log every copy they hear, each transmission
        of a located node within ``max_pair_km`` that some *other* receiver witnessed (directly or
        through a later hop) while the observer was online is an attempt; not logging it is a
        failure. Pairs that never decoded enter the fit with their failures only.

        Relay attempts (``relay_links``): between repeaters, what each flood's path tree shows
        (radio.tree_attempts): the hop before a relay is a transmission it decoded, the hops
        further up transmissions it missed. No SNR, but every repeater pair the floods cross."""
        rc = self.cfg.get("radio_model", {})
        pair_km = float(rc.get("max_pair_km", RM.MAX_PAIR_KM))
        cal, all_snr, c, thermal, nf, sat = self.receiver_calibration()
        band, off = self.band, self.off_band
        pairs, multi = Counter(), Counter()
        online: dict[str, set] = defaultdict(set)
        for p in self.packets.values():
            seen = Counter()
            for o, ts, *_ in p["obs"]:
                online[o].add(int(ts // 600))
                seen[o] += 1
            if p["route"] in (0, 1) and p["type"] != PT_TRACE:
                for o, k in seen.items():
                    pairs[o] += 1
                    multi[o] += k > 1
        dup = {o: multi[o] / n for o, n in pairs.items() if n}
        counting = {o for o, sh in dup.items() if sh >= self.DUP_SHARE and pairs[o] >= 300 and self.model_loc_of(o)}
        RL = RM.RadioLinks()
        RL.censor_rx = set(counting)
        relay = bool(rc.get("relay_links", True))
        cache: dict[str, dict] = {}

        def cands(tx):
            v = cache.get(tx)
            if v is None:
                v = cache[tx] = {}
                if self.model_loc_of(tx):
                    for o in counting:
                        if o != tx:
                            d = self.model_dist(tx, o)
                            if d is not None and d <= pair_km:
                                v[o] = d
            return v

        active = defaultdict(set)
        for o in counting:
            for b in online[o]:
                for interval in (b - 1, b, b + 1):
                    active[interval].add(o)
        # Aggregate identical opportunities before updating the per-link counts.
        opportunities = Counter()

        for p in self.packets.values():
            if p["route"] not in (0, 1) or p["type"] == PT_TRACE or "res_tree" not in p:
                continue
            origin, tree = self._origin(p), p["res_tree"]
            exact, wit, seen = defaultdict(list), defaultdict(set), Counter()
            for ob in p["obs"]:
                tp = tuple(ob[4])
                exact[tp].append(ob)
                for k in range(len(tp) + 1):
                    wit[tp[:k]].add(ob[0])
                    seen[tp[:k]] += 1
            if relay:
                # hops with a single candidate only: the resolver ranks the others by distance,
                # and links chosen that way would teach the radio model its own prior
                sure = {key: r[0] if r[0] and r[2] == 1 and self.model_loc_of(r[0]) else None for key, r in tree.items()}
                decoded, missed = RM.tree_attempts(sure, seen, origin if origin and self.model_loc_of(origin) else None)
                for ok, pairs_ in ((True, decoded), (False, missed)):
                    for a, b in pairs_:
                        RL.relay(a, b, ok, self.model_dist(a, b))
            if not wit:
                continue
            interval = int(p["obs"][0][1] // 600)
            for key, ws in wit.items():
                if key:
                    pk, cf, _ = tree.get(key, (None, 0.0, 0))
                    if not pk or cf < 0.9:
                        continue
                else:
                    pk = origin
                    if not pk:
                        continue
                heard = set()
                for (o, ts, snr, rssi, path) in exact.get(key, ()):
                    if o == pk or o in heard:
                        continue
                    heard.add(o)
                    if RM.valid_snr(snr):
                        v, cens = RM.true_snr(snr, rssi, cal.get(o), sat)
                        RL.add(pk, o, v, cens, "obs", self.model_dist(pk, o))
                eligible = active.get(interval)
                candidates = cands(pk)
                if eligible and candidates:
                    sole = next(iter(ws)) if len(ws) == 1 else None
                    opportunities[pk, interval, sole] += 1
                    for o in heard & eligible:
                        if o != sole and o in candidates:
                            RL.succ[pk, o] += 1
        for (pk, interval, sole), n in opportunities.items():
            eligible = active[interval]
            for o, d in cands(pk).items():
                if o != sole and o in eligible:
                    RL.attempt(pk, o, False, d, count=n)
        for tx, rx, snr, kind in self.rep_samples:
            if RM.valid_snr(snr):
                v, cens = RM.true_snr(snr, None, None, sat)
                RL.add(tx, rx, v, cens, kind, self.model_dist(tx, rx))
        links = RL.links(pair_km)
        self._link_terrain(links)
        return {"links": links, "cal": cal, "c": c, "thermal": thermal, "nf": nf, "sat": sat,
                "band": band, "off": off, "dup": dup, "pairs": pairs, "counting": counting, "all_snr": all_snr}

    def _link_terrain(self, links):
        if not self.terrain_links:
            return
        B = ACC.backend()
        if B is not None and len(links) >= 200:
            from .fastgrid import Engine
            E = Engine(B, self.terrain_links)
            for rx_height in (OBSERVER_HEIGHT_M, REPEATER_HEIGHT_M):
                todo = [L for L in links if LR.link_rx_height(L["kinds"]) == rx_height]
                ok = [L for L in todo if L.get("d") is not None and self.model_loc_of(L["tx"]) and self.model_loc_of(L["rx"])]
                for L in todo:
                    L["terrain_loss_db"] = None
                if not ok:
                    continue
                a = [self.model_loc_of(L["tx"]) for L in ok]
                b = [self.model_loc_of(L["rx"]) for L in ok]
                xp = B.xp
                got = B.asnumpy(E.terrain_loss(xp.asarray([p[0] for p in a]), xp.asarray([p[1] for p in a]),
                                               xp.asarray([p[0] for p in b]), xp.asarray([p[1] for p in b]),
                                               xp.asarray([float(L["d"]) for L in ok]), REPEATER_HEIGHT_M, rx_height))
                for L, v in zip(ok, got):
                    L["terrain_loss_db"] = None if v != v else float(v)
            B.free()
            return
        for link in links:
            rx_height = LR.link_rx_height(link["kinds"])
            link["terrain_loss_db"] = self.terrain_links.loss(self.model_loc_of(link["tx"]), self.model_loc_of(link["rx"]), link["d"],
                                                        hb=rx_height)

    def link_history(self):
        """Keep the window's radio links as one day of the link history (store.link_days) once the
        window no longer overlaps the last day kept: one non-overlapping 24 h block a day, at no
        extra cost. ``backfill_link_history`` fills the days before."""
        if abs(self.W - 24.0) > 1e-6 or not self.radio or not self.radio.get("links"):
            return None
        ends = self.store.link_day_ends()
        if ends and self.now - ends[-1] < 86400.0 - 1.0:
            return None
        self.persist_out["link_day"] = (self.now, [LR.compact_link(L) for L in self.radio["links"]])
        return self.now

    def learned_model(self) -> dict:
        """The learned layer (learn.py), trained on the whole link history: every day kept in
        store.link_days (and this window when it was just kept), each directed pair merged over the
        days it was seen, scored against this window's physical model (learn.history_baseline), then
        the boosted trees.
        Wardriving discoveries join as street-level links (wardrive.device_links).
        Refit once every ``retrain_hours``, or sooner when the device links grew by
        ``retrain_device_growth``; in between, the stored payload is used as it is, its remaining
        shadowing scaled to this window's radio model."""
        o = {**LR.DEFAULTS, **self.cfg.get("learned", {})}
        if not o["enabled"]:
            return {"ok": False, "reason": "disabled"}
        model = self.radio["model"]
        if not model.get("ok"):
            return {"ok": False, "reason": "no-radio-model"}
        device, dev_locs = self._device_links()
        prior = self.store.get_state("learned")
        payload = prior.get("payload") if isinstance(prior, dict) else None
        had = ((payload or {}).get("device") or {}).get("links", 0) if isinstance(payload, dict) else 0
        grown = len(device) >= 20 and len(device) >= (1.0 + float(o["retrain_device_growth"])) * had + 20
        # the street stage is a residual over the physics it was fitted on: once the radio model,
        # refitted every run on the repeater links, moved far from it, the stored layer is stale
        drift = LR.street_drift(model, payload.get("street_anchor")) if isinstance(payload, dict) else None
        age = self.now - prior["trained"] if isinstance(prior, dict) and isinstance(prior.get("trained"), (int, float)) else None
        drifted = bool(drift and o.get("retrain_drift_db") and drift["rms_db"] > float(o["retrain_drift_db"])
                       and age is not None and age >= float(o.get("retrain_min_hours") or 0.0) * 3600)
        if isinstance(payload, dict) and prior.get("version") == LR.VERSION and age is not None and not grown \
                and not drifted and 0 <= age < float(o["retrain_hours"]) * 3600:
            out = {**payload, "fresh": False, "trained": prior["trained"], "drift": drift}
            out["tau"] = round(model["tau"] * float(out.get("tau_ratio") or 1.0), 3)
            return out
        if not isinstance(payload, dict) or prior.get("version") != LR.VERSION or age is None:
            trigger = "first" if not isinstance(prior, dict) else "version"
        else:
            trigger = "growth" if grown else ("drift" if drifted else "schedule")
        since = self.now - float(o["history_days"]) * 86400.0 if o.get("history_days") else None
        gone = {*self.hidden, *self.aliases.values()}
        rows = [r for r in self.store.link_days(since=since) if r["tx"] not in gone and r["rx"] not in gone]
        day = self.persist_out.get("link_day")
        if day:
            rows += [(day[0], *r) for r in day[1]]
        if not rows:                       # no history kept (window other than 24 h): this window
            rows = [(self.now, *LR.compact_link(L)) for L in self.radio["links"]]
        days = sorted({r[0] for r in rows})
        links = LR.merge_days(rows)
        for L in links:
            # Use the same geometry for the historical baseline and for the terrain features.
            L["d"] = self.model_dist(L["tx"], L["rx"])
        self._link_terrain(links)
        try:
            base = LR.history_baseline(model, links, nu=o.get("shadow_nu"), bw_khz=self.bw)
            locs = dict(dev_locs)
            for L in links:
                for pk in (L["tx"], L["rx"]):
                    if pk not in locs:
                        locs[pk] = self.model_loc_of(pk)
            # only the settings the config names: learn.fit lays them over its own defaults, which
            # on the array path are learnfast.XGB_DEFAULTS (more and deeper trees); passing ``o``
            # pinned the pure Python settings (150 rounds) on the GPU too
            geo, opts = LR.Geo(self.terrain_links, self.clutter_links), self.cfg.get("learned", {})
            pos_sd = self._position_sd(o.get("position_sd_km"))
            out = None
            if o.get("remote"):
                # in a Modal container (remote.py); None when it cannot be used: then here
                from . import remote
                t0 = time.time()
                out = remote.fit(base, links, locs, geo, opts, device, provider=o["remote"], pos_sd=pos_sd)
                if out is not None:
                    out["remote"] = {**out.get("remote", {}), "provider": out.get("remote", {}).get("provider", o["remote"]),
                                     "seconds": round(time.time() - t0, 1)}
            if out is None:
                out = LR.fit(base, links, locs, geo, opts, device=device, pos_sd=pos_sd)
        except Exception as exc:    # a learning failure falls back to the physical model, never takes the run down
            print(f"[learned] fit failed: {exc!r}", file=sys.stderr)
            return {"ok": False, "reason": "error"}
        if not out.get("ok"):
            return out
        out["tau_ratio"] = round(out["tau"] / base["tau"], 4)
        out["tau"] = round(model["tau"] * out["tau_ratio"], 3)
        out["history"] = {"days": len(days), "first": round(days[0] - 86400.0), "last": round(days[-1]),
                          "links": len(links), "heard": sum(1 for L in links if L["y"] or L["rc"]),
                          "days_per_link": round(statistics.fmean(L["days"] for L in links), 2) if links else 0.0,
                          "nodes_from_history": base["new_nodes"], "implausible": base.get("implausible", 0)}
        out["trained"] = self.now
        out["pings_until"] = self._wardrive_until()     # it may have trained on every ping before
        out["street_anchor"] = LR.street_anchor(model, device)
        out["drift"] = None
        out["retrain"] = {"trigger": trigger, "drift": drift}
        self.persist_out["learned"] = {"version": LR.VERSION, "trained": self.now,
                                       "payload": {k: v for k, v in out.items() if k not in ("fresh", "trained", "drift")}}
        self._register(out)
        return out

    REGISTRY_CARDS = 90

    @staticmethod
    def model_card(out: dict) -> dict:
        """What one training of the learned layer was fed and how it scored held out: one card of
        the registry (no tree, no position, no contributor)."""
        cv = out.get("cv") or {}
        dv, dev = cv.get("device") or {}, out.get("device") or {}
        eff = dv.get("effects") or {}
        hist = out.get("history") or {}
        retrain = out.get("retrain") or {}
        return {"trained": round(out.get("trained") or 0), "app": __version__, "layer": out.get("version"),
                "trigger": retrain.get("trigger"), "drift_db": (retrain.get("drift") or {}).get("rms_db"),
                "engine": out.get("engine"), "applied": bool(out.get("applied")), "reason": out.get("reason"),
                "links": out.get("n_links"), "heard": out.get("n_heard"), "history_days": hist.get("days"),
                "gain_per_link": cv.get("gain_per_link"), "auc_physical": cv.get("auc_physical"),
                "auc_learned": cv.get("auc_learned"), "tau": out.get("tau"),
                "street": {"links": dev.get("links", 0), "heard": dev.get("heard", 0), "repeaters": dev.get("repeaters", 0),
                           "sources": dev.get("sources"), "applied": bool(dev.get("street_applied")),
                           "gain_per_link": dv.get("gain_per_link"), "effects": dev.get("street_effects", 0),
                           "effects_prior_db": eff.get("prior_db"), "effects_gain_per_link": eff.get("gain_per_link")}}

    def _register(self, out: dict):
        """Append this training's card to the model registry kept in the store."""
        prev = self.store.get_state("model_registry")
        cards = [c for c in (prev.get("cards") or []) if isinstance(c, dict)] if isinstance(prev, dict) else []
        cards = (cards + [self.model_card(out)])[-self.REGISTRY_CARDS:]
        self.persist_out["model_registry"] = {"version": 1, "cards": cards}

    WARDRIVE_DELAY_S = 6 * 3600.0

    def _wardrive_until(self) -> float:
        return (self.now - self.WARDRIVE_DELAY_S) // 86400 * 86400

    def _wardrive_samples(self, days: float | None = None):
        """Read a single snapshot of the uploads for localization, learning and evaluation: the
        last ``days`` of it (``wardrive.days`` by default; the street links read ``street_days``).

        Whole UTC days only, each from 06:00 the next day: the report is rebuilt every few minutes,
        and two reports would otherwise show the square someone is standing in."""
        path = self.cfg.get("wardrive_db")
        if not path:
            return None
        o = {**WD.DEFAULTS, **self.cfg.get("wardrive", {})}
        until = self._wardrive_until()
        if self._wardrive_data is None:
            longest = max(float(o["days"]), float(o.get("street_days") or 0.0))
            try:
                self._wardrive_data = WD.load(path, self.region_center, self.region_radius + float(o["margin_km"]),
                                              until - longest * 86400, until)
            except (OSError, *database.errors()):
                return None
            self._wardrive_views = {}
        days = float(o["days"] if days is None else days)
        view = self._wardrive_views.get(days)
        if view is None:
            since = until - days * 86400
            view = self._wardrive_views[days] = [s for s in self._wardrive_data if s["ts"] >= since]
        return view

    def _device_links(self) -> tuple[list[dict], dict]:
        """(wardrive.device_links with each link's assumed device effect ``off``, {pk: location}
        of the repeaters they name): the discoveries uploaded in the region over the wardrive
        window, as the learned layer reads them."""
        wcfg = self.cfg.get("wardrive", {})
        o = {**WD.DEFAULTS, **wcfg}
        if not (samples := self._wardrive_samples(o.get("street_days") or o["days"])):
            return [], {}
        # the repeaters a discovery names by its key, and every located repeater a TX echo's prefix
        # may name (wardrive.resolve_echo picks among them)
        pks = {h["pubkey"] for s in samples for h in s["hears"] if h.get("pubkey")}
        if o.get("street_tx", True) and any(s["type"] == "TX" for s in samples):
            pks |= self._echo_candidates(float(o["disc_max_km"]))
        locs = {pk: loc for pk in pks if (loc := self.model_loc_of(pk))}
        if not locs:
            return [], {}
        band = (self.band["mhz"], self.band["bw_khz"], self.band["sf"]) if self.band else None
        cfg = {k: v for k, v in self.cfg.get("planner", {}).items() if k == "companion_offset_db"}
        base, height, _ = COV.devices({**cfg, **self.cfg.get("coverage", {})})["street"]
        model = self.radio["model"]

        def score(pk, d):
            """How likely a handheld's link that long to that repeater works, before terrain."""
            return RM.p_link(model, d, model["tx"].get(pk, 0.0), base, normal=True)
        # the pings' held-out folds (wardrive.fold_of), so a fold's pings can be scored without their discoveries
        P = PL.Proj(*self.region_center)
        links = WD.device_links(samples, locs, center=self.region_center, radius_km=self.region_radius, band=band,
                                cfg=wcfg, fold=lambda lat, lon: WD.fold_of(P, lat, lon, wcfg), now=self.now, score=score)
        # the street handheld's effect at each place, as coverage.Reach.offset gives it
        ref = self.clutter.reference(self.region_center, self.region_radius, {"street": height}).get("street") \
            if self.clutter else None
        for L in links:
            L["off"] = base + (self.clutter.shift(L["lat"], L["lon"], height, ref) if ref is not None else 0.0)
        return links, locs

    def _registry_cards(self, last: int = 30) -> list:
        """The last trainings' cards, this one included when it just trained."""
        reg = self.persist_out.get("model_registry") or self.store.get_state("model_registry")
        return list((reg or {}).get("cards") or [])[-last:] if isinstance(reg, dict) else []

    def _street_effects_report(self, L: dict) -> list:
        """The regional repeaters' street effects, strongest first: [{pk, name, db}]."""
        names = lambda pk: (self.nodes[pk].name if pk in self.nodes and self.nodes[pk].name else None) or pk[:8]
        rows = [{"pk": pk, "name": names(pk), "db": v} for pk, v in (L.get("street_effects") or {}).items()
                if pk in self.region_relays]
        return sorted(rows, key=lambda r: -abs(r["db"]))

    def _position_sd(self, default_km) -> dict:
        """{pk: km} how well localization.py placed a node: half its stability radius when its
        estimate was applied or confirmed the declared position; one standard deviation of its zone when
        only links placed it (placement.py: 80 % of a plane Gaussian lie within 1.8 of them); the others keep ``default_km``
        (learn.position_trust)."""
        if not default_km:
            return {}
        out = {}
        for pk, loc in (getattr(self, "locations", None) or {}).items():
            if loc.get("applied") and loc.get("method") == "links":
                out[pk] = round(loc["radius80_km"] / 1.8, 3)     # moved, but far less precisely than a declared one
                continue
            r = loc.get("radius_km")
            if r is None:
                continue
            if loc.get("applied") or loc.get("status") == "retain-reported":
                out[pk] = round(min(float(default_km), max(0.02, float(r) / 2.0)), 3)
        return out

    def _echo_candidates(self, reach_km: float) -> set:
        """The live repeaters a TX echo may come from: in the live topology, located, and within
        ``reach_km`` of the region's edge."""
        topo = getattr(self, "_topo", None) or {}
        live = set(topo.get("live_adj") or ()) | set(topo.get("region_alive") or ())
        out = set()
        for pk in live:
            n = self.nodes.get(pk)
            loc = self.model_loc_of(pk)
            if (n is None or n.adv_type in (2, None)) and loc and \
                    haversine_km(self.region_center[0], self.region_center[1], *loc) <= self.region_radius + reach_km:
                out.add(pk)
        return out

    def learned_report(self) -> dict:
        """The report's learned section: what was learned and how it scored, without the trees
        (the coverage section carries those)."""
        L = self.learned or {}
        if not L.get("ok"):
            return {"ok": False, "reason": L.get("reason", "unavailable")}
        names = lambda pk: (self.nodes[pk].name if pk in self.nodes and self.nodes[pk].name else None) or pk[:8]
        sectors = []
        for pk, vals in L["te"].items():
            if pk not in self.region_relays:
                continue
            for s, v in enumerate(vals):
                if v is not None and abs(v) >= 3.0:
                    sectors.append({"pk": pk, "name": names(pk), "sector": s, "db": v})
        sectors.sort(key=lambda r: r["db"])
        return {"ok": True, "applied": L["applied"], "reason": L["reason"], "trained": L.get("trained"),
                "history": L.get("history"), "device": L.get("device"),
                "tau": L["tau"], "rounds": L["rounds"], "n_links": L["n_links"], "n_heard": L["n_heard"],
                "max_up": L["max_up"], "spread_db": L["spread_in_sample"], "cv": L["cv"], "remote": L.get("remote"),
                "street_effects": self._street_effects_report(L), "registry": self._registry_cards(),
                "drift": L.get("drift"), "retrain": L.get("retrain"),
                "sectors": sectors[:12] + sectors[-12:] if len(sectors) > 24 else sectors}

    def _planner_nodes(self, topo) -> dict:
        """Every located live repeater with its radio effects, as the planner and coverage see them."""
        model = self.radio["model"]
        nodes = {}
        for pk in set(topo["live_adj"]) | topo["region_alive"]:
            loc = self.model_loc_of(pk)
            if not loc:
                continue
            n = self.nodes.get(pk)
            nodes[pk] = {"lat": loc[0], "lon": loc[1], "name": (n.name if n else None) or self.observers.get(pk, {}).get("name") or pk[:8],
                         "region": pk in self.region_relays, "tx": model["tx"].get(pk, 0.0), "rx": model["rx"].get(pk, 0.0)}
        return nodes

    def _site_sigma(self) -> float:
        """Spread (dB) of a site nobody measured, for the planner and the coverage map: a setting of its
        own, so that the fit's prior on the nodes it did measure can change without it."""
        return float(self.cfg.get("planner", {}).get("site_sigma_db", 4.0))

    def _street_cfg(self) -> dict:
        """The planner's settings, with the street handheld's offset learned from wardriving when applied."""
        cfg = dict(self.cfg.get("planner", {}))
        cal = (self.wardrive or {}).get("calibration") or {}
        if cal.get("applied"):
            cfg["companion_offset_db"] = cal["offset_db"]
        return cfg

    def wardrive_section(self, topo, meanwhile=None):
        """Wardriving pings (MeshMapper uploads, wardrive.py) against "Can I connect here?": the
        prediction at each ping, the street offset fitted on them, SNR residuals per repeater."""
        try:
            out = self._wardrive_check(topo, meanwhile)
        except Exception as exc:     # field data must never take the dashboard down
            print(f"[wardrive] evaluation failed: {exc!r}", file=sys.stderr)
            out = {"ok": False, "reason": "error"}
        out["upload_url"] = self.cfg.get("wardrive", {}).get("upload_url", WD.UPLOAD_URL)
        out["public_key"] = WD.public_key_for(self.cfg)
        if out.get("ok"):
            out["history"] = self._wardrive_history(out)
        return out

    def wardrive_survey(self):
        """Where to measure next (wardrive.survey). It reads the coverage map, so it runs after it."""
        wd, cov = self.wardrive or {}, self.coverage or {}
        pop_file = self.cfg.get("population_file", POP.DEFAULT)
        pop = POP.cached(str(pop_file)) if pop_file else None
        if wd.get("reason") != "not-configured" and cov.get("ok") and cov.get("grid") and pop:
            wd["survey"] = WD.survey(cov["grid"], pop, (wd.get("cells") or {}).get("rows", ()), PL.Proj(*self.region_center),
                                     belgian_province, mask=COV.inside_mask(cov["grid"], [list(ring) for ring in outline])
                                     if (outline := self.region_outline()) else None)

    HISTORY_COLUMNS = ["t", "pings", "handheld_eff", "street_links", "ll_physical", "ll_learned", "learned_applied",
                       "street_gain", "repeater_gain", "handheld_shift_db", "shift_applied"]

    def _wardrive_history(self, wd: dict) -> dict:
        """The held-out scores of the field data over time, one row an hour (the last run of it),
        kept in the store for a year: whether the model gets better as the pings accumulate. The
        report carries the last 7 days hourly and one row a day before."""
        prev = self.store.get_state("wardrive_history")
        rows = [r for r in (prev.get("rows") or []) if isinstance(r, list) and r] if isinstance(prev, dict) else []
        L, C, T = wd.get("learned") or {}, wd.get("calibration") or {}, wd.get("tx") or {}
        cv = (self.learned or {}).get("cv") or {}
        dv = cv.get("device") or {}
        row = [round(self.now), T.get("n"), T.get("n_effective_handheld"), dv.get("n_links"),
               (L.get("physical") or {}).get("log_loss"), (L.get("learned") or {}).get("log_loss"), int(bool(L.get("applied"))),
               dv.get("gain_per_link"), cv.get("gain_per_link"), C.get("shift_db"), int(bool(C.get("applied")))]
        hour = lambda r: int(r[0] // 3600)
        rows = sorted([r for r in rows if hour(r) != hour(row)] + [row], key=lambda r: r[0])
        rows = [r for r in rows if r[0] >= self.now - 365 * 86400]
        self.persist_out["wardrive_history"] = {"columns": self.HISTORY_COLUMNS, "rows": rows, "served": wd.get("served")}
        recent = [r for r in rows if r[0] >= self.now - 7 * 86400]
        daily = {}
        for r in rows:
            if r[0] < self.now - 7 * 86400:
                daily[int(r[0] // 86400)] = r
        return {"columns": self.HISTORY_COLUMNS, "rows": [daily[k] for k in sorted(daily)] + recent}

    def _wardrive_check(self, topo, meanwhile=None):
        path = self.cfg.get("wardrive_db")
        model = self.radio["model"]
        if not path:
            return {"ok": False, "reason": "not-configured"}
        if not model.get("ok"):
            return {"ok": False, "reason": "no-radio-model"}
        samples = self._wardrive_samples()
        if samples is None:
            return {"ok": False, "reason": "no-data"}
        nodes = self._planner_nodes(topo)
        main = PL.main_mesh(topo["live_adj"], topo["region_alive"])
        cfg = {k: v for k, v in self.cfg.get("planner", {}).items() if k == "companion_offset_db"}
        table = COV.devices({**cfg, **self.cfg.get("coverage", {})})
        ref = self.clutter.reference(self.region_center, self.region_radius,
                                     {k: v[1] for k, v in table.items() if k in COV.CLUTTER_DEVICES}) if self.clutter else None
        pts = {pk: [n["lat"], n["lon"], n["tx"], n["rx"]] for pk, n in nodes.items()}
        reach = COV.Reach(model, pts, main, self.region_center, sigma_db=self._site_sigma(), terrain=self.terrain, table=table,
                          clutter=self.clutter, clutter_ref=ref)
        learned = COV.learned_section(self.learned, main)
        reach_learned = None
        if learned is not None:
            reach_learned = COV.Reach(model, pts, main, self.region_center, sigma_db=self._site_sigma(), terrain=self.terrain,
                                      table=table, clutter=self.clutter, clutter_ref=ref, learned=learned)
        reach_folds = self._fold_reaches(learned, model, pts, main, table, ref) if reach_learned is not None else None
        band = (self.band["mhz"], self.band["bw_khz"], self.band["sf"]) if self.band else None
        exclude = None
        if self._location_training_blocks:
            exclude = partial(LOC.trained_on, reach.P, self._location_training_blocks)
        out = self._stage("wardrive", WD.check, samples, model=model, reach=reach, reach_learned=reach_learned, reach_folds=reach_folds,
                          nodes={pk: (n["lat"], n["lon"], n["tx"], n["rx"], n["name"]) for pk, n in nodes.items()},
                          base_db=table["street"][0], spread_db=table["street"][2], center=self.region_center,
                          radius_km=self.region_radius, band=band, now=self.now, cfg=self.cfg.get("wardrive", {}),
                          exclude=exclude,
                          trained=((self.learned or {}).get("pings_until") or self.learned.get("trained")) if learned is not None else None,
                          prospective=self.store.get_state("wardrive_prospective"),
                          live=set(topo["live_adj"]) | topo["region_alive"],
                          served=(self.store.get_state("wardrive_history") or {}).get("served"), meanwhile=meanwhile)
        state = out.pop("_prospective_state", None)
        if state is not None:
            self.persist_out["wardrive_prospective"] = state
        return out

    def _fold_reaches(self, learned, model, pts, main, table, ref) -> dict | None:
        """{fold: coverage.Reach} with the repeater trees and the street trees fitted without that
        fold's discoveries (learn.fit's street_folds): the held-out model of each fold's pings."""
        sf = (self.learned or {}).get("street_folds")
        if not sf or not sf.get("folds"):
            return None
        trees, n1 = learned["trees"], int(sf["n_stage1"])
        out = {}
        for f, v in sf["folds"].items():
            lf = {**learned, "trees": {**trees, "trees": trees["trees"][:n1] + v["trees"]}, "max_up": v["max_up"],
                  "street_effects": v.get("street_effects") or {}}
            r = COV.Reach(model, pts, main, self.region_center, sigma_db=self._site_sigma(), terrain=self.terrain, table=table,
                          clutter=self.clutter, clutter_ref=ref, learned=lf)
            out[int(f)] = r
        return out

    def planner(self, live, topo):
        model = self.radio["model"]
        if not model.get("ok"):
            return {"ok": False, "reason": model.get("reason", "radio model unavailable")}
        return self._planned(PL.plan(**self._planner_args(live, topo)), topo)

    def _planned(self, plan, topo):
        if plan.get("ok"):
            # The planner's own graph also hangs repeaters on links seen once or twice: what hangs on
            # one repeater is what the resilience section says.
            plan["base"]["exposed"], plan["exposed"] = len(topo["exposed"]), sorted(topo["exposed"])
        return plan

    def _planner_beside_coverage(self, live, topo, provider):
        """The planner on ``provider`` ("worker", "modal" or "worker,modal") while this machine draws the coverage
        map, which reads of a plan only what is known before (planner.header). Then self.plan holds the whole plan."""
        from . import remote
        args = self._planner_args(live, topo)
        head = PL.header(args["model"], args["nodes"], args["terrain"])
        self.plan = {"ok": True, **head}
        self._publish_positions()
        with ThreadPoolExecutor(max_workers=1) as pool:
            away = pool.submit(self._timed, "planner", remote.plan, args, provider)
            self.coverage = self._timed("coverage", self.coverage_section, topo)
            plan, compute = away.result() or (None, None)
        if plan is None:                     # on the main thread: two compiled parallel loops at once abort the process
            plan = self._timed("planner", lambda: PL.plan(**args))
        else:
            self.compute["planner"] = compute
        if plan.get("ok"):
            plan.update(head)                # the positions the map was drawn with, already the public ones
        self.plan = self._planned(plan, topo)

    def _publish_positions(self):
        # planned with the analysis positions; from here on public ones, for the map must not betray an
        # estimate, volunteers compute its tiles, and the point check reads the same nodes
        for pk, row in (self.plan.get("nodes") or {}).items():
            if self.public_loc(pk) != self.loc_of(pk):
                row[:2] = self.public_loc(pk)

    def _planner_args(self, live, topo) -> dict:
        model = self.radio["model"]
        nodes = self._planner_nodes(topo)
        obs_rx = _median([model["rx"][o] for o in self.radio["cal"] if o in model["rx"]], 0.0)
        obs_count = {pk: live[pk]["observers"] for pk in topo["region_alive"] if pk in live}
        pop_file = self.cfg.get("population_file", POP.DEFAULT)
        population = POP.cached(str(pop_file)) if pop_file else None
        # the handheld of "Can I connect here?", for the residents a site gains (planner._StreetResidents)
        table = COV.devices({**self._street_cfg(), **self.cfg.get("coverage", {})})
        ref = self.clutter.reference(self.region_center, self.region_radius, {"street": table["street"][1]}) if self.clutter else None
        field = (self.wardrive or {}).get("field") or {}
        street = {"device": list(table["street"]), "clutter": self.clutter.data if self.clutter else None, "clutter_ref": ref,
                  "field": field if field.get("applied") else None}
        return dict(model={**{k: model.get(k) for k in (*PL.MODEL_FIELDS, "ok")}, "sigma_tx": self._site_sigma()},
                    nodes=nodes, adj=topo["live_adj"], region_alive=topo["region_alive"], center=self.region_center,
                    radius_km=self.region_radius, cfg=self._street_cfg(), obs_count=obs_count, observer_rx=obs_rx,
                    terrain=self.terrain, population=population,
                    # the links of the past week too: no site to back up a repeater the week already does
                    evidence=sorted({*self._evidence_links(topo),
                                     *((u, v) for u, vs in topo["week_adj"].items() for v in vs
                                       if u < v and v not in topo["live_adj"].get(u, ()))}),
                    workers=self.cfg.get("workers"), street=street)

    def _evidence_links(self, topo) -> list[tuple[str, str]]:
        """Relay links seen too rarely for the topology (EDGE_MIN_W) but that the radio model finds
        plausible (P >= EVIDENCE_MIN_P both ways), with a live regional repeater at one end. A
        repeater that relays a few packets a day has only such links and otherwise looks like an
        island: the planner then spends a repeater on joining what is already joined."""
        m = self.radio["model"]
        live = topo["live_adj"]
        region, alive = topo["region_alive"], topo["alive"]
        out = []
        for (u, v), e in self.edges.items():
            if e["w"] >= EDGE_MIN_W or not (u in region or v in region):
                continue
            if any(x in self.region_relays and x not in alive for x in (u, v)) or v in live.get(u, ()):
                continue
            d = self.model_dist(u, v)
            if d is None:
                continue
            loss = self._terrain_loss(u, v, d)
            p = min(RM.p_link(m, d, m["tx"].get(u, 0.0), m["rx"].get(v, 0.0), terrain_loss_db=loss, relay=True),
                    RM.p_link(m, d, m["tx"].get(v, 0.0), m["rx"].get(u, 0.0), terrain_loss_db=loss, relay=True))
            if p >= EVIDENCE_MIN_P:
                out.append((u, v))
        return sorted(out)

    def coverage_section(self, topo):
        """"Can I connect here?": P(reach the main mesh) on a grid over the region (coverage.py)."""
        if not self.plan.get("ok"):
            return {"ok": False, "reason": self.plan.get("reason", "radio model unavailable")}
        main = PL.main_mesh(topo["live_adj"], topo["region_alive"])
        names = {pk: n.name for pk, n in self.nodes.items() if n.name}
        # handhelds get the learned layer and the field's correction only once the pings back them
        wd = self.wardrive or {}
        pop_file = self.cfg.get("population_file", POP.DEFAULT)
        pop = POP.cached(str(pop_file)) if pop_file else None
        cov = COV.build(self.plan, main, self.region_center, self.region_radius, sigma_db=self._site_sigma(),
                         cfg={**{k: v for k, v in self._street_cfg().items() if k == "companion_offset_db"},
                              **self.cfg.get("coverage", {})}, workers=self.cfg.get("workers"), names=names, clutter=self.clutter,
                         learned=self.learned if wd.get("learned", {}).get("applied") else None,
                         field=wd["field"] if wd.get("field", {}).get("applied") else None,
                         terrain_map=self.terrain_links if self.compute.get("terrain_step_m") else None,
                         experiment=self.cfg.get("coverage_experiment"), distribute=community_map(),
                         population=pop)
        self.residents_p = cov.pop("_residents", None)
        # a Belgian area also gets its shares inside its borders: the disc the grid spans spills
        # into the neighbouring countries (more than half of it for Belgium as a whole)
        if cov.get("ok") and (outline := self.region_outline()):
            cov["inside"] = COV.inside_share(cov["grid"], [list(ring) for ring in outline], population=pop, at=self.residents_p)
        return cov

    def region_outline(self):
        """The rings of the Belgian area this instance covers (belgium.outline), or ()."""
        code = self.cfg["region"].get("code")
        if not code:
            return ()
        try:
            return belgian_outline(code, round(max(0.03, self.region_radius / 400), 2))
        except (KeyError, OSError, ValueError):
            return ()

    def _terrain_loss(self, a, b, d):
        """Diffraction loss between two located relays (repeater height at both ends), or 0."""
        if not self.terrain_links or d is None:
            return 0.0
        if d != self.dist(a, b):        # public_dist: the prediction must not give the exact place back either
            return self.terrain_links.loss(self.public_loc(a), self.public_loc(b), d) or 0.0
        return self.terrain_links.loss(self.loc_of(a), self.loc_of(b), d) or 0.0

    def _tx_ranges(self) -> dict[str, dict]:
        """Per repeater with measured links: distance at which a link to an average
        repeater works with probability 50 % / 90 %, and to a handheld at street level, at the
        offset the coverage map serves (radio model)."""
        m = self.radio["model"]
        if not m.get("ok"):
            return {}
        comp = float({**PL.DEFAULTS, **self._street_cfg()}["companion_offset_db"])
        out = {}
        for pk, measured in (m.get("tx_measured") or {}).items():
            if not measured:
                continue
            e = m["tx"][pk]
            r50, r90, hand = RM.range_km(m, e, 0.0, 0.5, relay=True), RM.range_km(m, e, 0.0, 0.9, relay=True), RM.range_km(m, e, comp, 0.5)
            # 0: not even the shortest link reaches that probability, there is no range
            out[pk] = {"range50_km": round(r50, 1) if r50 else None, "range90_km": round(r90, 1) if r90 else None,
                       "handheld50_km": round(hand, 2) if hand else None}
        return out

    def radio_report(self, naive_model) -> dict:
        R = self.radio
        m = R["model"]
        keep = ("ok", "reason", "mu", "beta", "xbar", "c", "tau", "omega", "sigma_tx", "sigma_rx", "path_loss_exponent",
                "exponent_ci", "exponent_range", "r2", "iterations", "converged", "warm_start", "n_links", "n_samples", "n_right_censored", "n_attempt_links",
                "n_never_decoded", "blocked_expected", "attempts", "failures", "downweighted", "block_a0", "block_a1", "block_relay",
                "n_excluded_no_distance", "n_terrain_links", "n_terrain_obstructed", "n_implausible")
        mo = {k: (_r(m.get(k), 3) if isinstance(m.get(k), float) else m.get(k)) for k in keep if k in m}
        if m.get("implausible"):
            name = lambda k: (self.nodes[k].name if k in self.nodes and self.nodes[k].name else None) or self.observers.get(k, {}).get("name") or k[:8]
            mo["implausible"] = [{**r, "d_km": _r(self.public_dist(r["tx"], r["rx"]), 2), "tx_name": name(r["tx"]), "rx_name": name(r["rx"])} for r in m["implausible"]]
        if mo.get("exponent_ci"):
            mo["exponent_ci"] = [_r(x, 2) for x in mo["exponent_ci"]]
        noise_med = _median([cl["noise_dbm"] for cl in R["cal"].values() if cl["noise_basis"] == "rssi"])
        recv = []
        for o, cl in R["cal"].items():
            ob = self.observers.get(o, {})
            rx_i = m.get("rx", {}).get(o) if m.get("ok") else None
            gain = (rx_i + (cl["noise_dbm"] - noise_med)) if (rx_i is not None and cl["noise_basis"] == "rssi" and noise_med is not None) else None
            recv.append({
                "id": o, "name": ob.get("name") or o[:8], "region": o in self.region_observers, "model": ob.get("model"),
                "n": cl["n"], "rssi_semantics": cl["semantics"], "semantics_basis": cl["semantics_basis"], "slope": _r(cl["slope"], 2),
                "noise_dbm": _r(cl["noise_dbm"], 1), "noise_basis": cl["noise_basis"], "desense_db": _r(cl["desense_db"], 1),
                "noise_swing_db": _r(cl["noise_swing_db"], 1),
                "sat_share": _r(cl["sat_share"], 3), "snr_p99": _r(cl["snr_p99"], 2),
                "rx_index": _r(rx_i, 2), "rx_se": _r(m.get("rx_se", {}).get(o) if m.get("ok") else None, 2), "gain_index": _r(gain, 2),
                "dup_share": _r(R["dup"].get(o), 3), "counts_attempts": o in R["counting"],
                "availability": _r(m.get("rho", {}).get(o) if (m.get("ok") and o in R["counting"]) else None, 3),
            })
        recv.sort(key=lambda r: -r["n"])
        # region-wide daily noise profile: each observer's hourly noise relative to its own floor
        prof = []
        for h in range(24):
            xs = [cl["hourly_noise"][h] - cl["noise_dbm"] for cl in R["cal"].values()
                  if cl["noise_basis"] == "rssi" and cl["hourly_noise"][h] is not None]
            prof.append(_r(_median(xs), 2) if len(xs) >= 3 else None)
        hist = Counter(math.floor(s * 2) / 2 for s in R["all_snr"])
        scatter = []
        if m.get("ok"):
            for L in R["links"]:
                if L.get("d") is None or not (L["tx"] in self.region_nodes or L["rx"] in self.region_nodes):
                    continue
                posterior = m["eta"].get((L["tx"], L["rx"]))
                if posterior is None:
                    continue
                eta, sd, blk = posterior
                code = 2 if not (L["y"] or L["rc"] or L["succ"]) else (1 if ("trace" in L["kinds"] or "discover" in L["kinds"]) else 0)
                scatter.append([round(self.public_dist(L["tx"], L["rx"]), 2), round(eta, 1), round(sd, 1), code, len(L["y"]) + len(L["rc"]),
                                L["att"] if L["att"] is not None else -1, L["succ"] if L["succ"] is not None else -1, round(blk, 2), _r(L.get("terrain_loss_db"), 1)])
            # every measured link, then never-decoded pairs thinned evenly to the display budget
            heard = sorted((r for r in scatter if r[3] != 2), key=lambda r: r[4] == 0)   # links with values first, relay counts after
            silent = sorted((r for r in scatter if r[3] == 2), key=lambda r: r[0])
            room = max(0, self.SCATTER_MAX - len(heard))
            step = len(silent) / room if room and len(silent) > room else 1.0
            scatter = heard[:self.SCATTER_MAX] + ([silent[int(k * step)] for k in range(min(room, len(silent)))] if room else [])
        naive_exp = naive_model.get("path_loss_exponent") if naive_model.get("ok") else None
        return {
            "model": mo, "naive_exponent": _r(naive_exp, 3), "naive_beta": _r(naive_model.get("beta") if naive_model.get("ok") else None, 2),
            "thermal_dbm": round(R["thermal"], 1), "noise_figure_db": R["nf"], "datasheet_floor": self.floor,
            "decode_threshold": round(R["c"], 2), "sat_snr": R["sat"], "band": R["band"],
            "off_band": [{"id": o, "name": self.observers.get(o, {}).get("name") or o[:8], "radio": self.observers.get(o, {}).get("radio")}
                         for o in sorted(R["off"])],
            "noise_median_dbm": _r(noise_med, 1), "receivers": recv, "diurnal": prof,
            "snr_hist": [[k, hist[k]] for k in sorted(hist)],
            "scatter": scatter,
            "calibration": RM.calibration(m, R["links"]),
            "counting_observers": len(R["counting"]),
            "terrain": {"status": self.terrain_status, "source": self.terrain.data["source"],
                        "dataset": self.terrain.data["dataset"], "step_km": self.terrain.data["step_km"]}
            if self.terrain else {"status": self.terrain_status},
        }

    # ------------------------------------------------------------------- run
    def _timed(self, name, fn, *args):
        log = os.environ.get("MESHINSIGHT_LOG_TIMINGS") == "1"
        if log:
            print(f"[analysis] {name} started", file=sys.stderr, flush=True)
        t = time.monotonic()
        out = fn(*args)
        self.timings[name] = round(time.monotonic() - t, 2)
        if log:
            print(f"[analysis] {name} {self.timings[name]:.2f}s", file=sys.stderr, flush=True)
        return out

    _stages_stay = False

    def _stage(self, name, fn, *args, meanwhile=None, **kwargs):
        """``fn(*args, **kwargs)``, on a trusted worker with MESHINSIGHT_STAGES_REMOTE=worker (remote.py), here
        otherwise and whenever no worker gives a result: then the next stages stay too, for one worker that
        hangs must not cost its ten minutes three times. ``meta.compute.stages`` names those that left.
        ``meanwhile()``: other work for this machine while it waits, called only then."""
        if os.environ.get("MESHINSIGHT_STAGES_REMOTE") == "worker" and not self._stages_stay:
            from . import remote
            got = remote.stage(name, args, kwargs, meanwhile)
            if got is not None:
                out, where = got
                if where:
                    self.compute.setdefault("stages", {})[name] = where
                    self._stages_stay = where.get("lost", 0) > 0
                return out
            self._stages_stay = True
        return fn(*args, **kwargs)

    def run(self) -> dict:
        t_start = time.monotonic()
        self._timed("load", self.load)
        self._timed("localization", self.localize)
        self._timed("resolve", self.resolve_all)
        self._timed("evidence", self.evidence)
        live = self._timed("liveness", self.liveness)
        self.stored_hours = self.window_hours()
        for pk, lv in live.items():
            # what a repeater out of service "relayed" since its last sign of life was another's
            if lv["status"] in ("likely-down", "down", "retired") and pk in self.relay_events:
                self.relay_events[pk] = {h: ev for h, ev in self.relay_events[pk].items() if lv["last"] and ev[0] <= lv["last"]}
        topo = self._timed("topology", self.topology, live)
        self._topo, self.live = topo, live
        self.gone = self.gone_relays({**topo["outside"], **live})
        self.misplaced = self._timed("positions", self.position_status, topo)
        history = self.history_apart(live)
        model, links = self._timed("signal", self.signal_model)
        self._timed("radio", self.radio_model)
        self._timed("link_history", self.link_history)
        self.learned = self._timed("learned", self.learned_model)
        importance = self._report_importance(topo, live)
        observers = []       # its one value, once a remote stage left this machine the time for it

        def observe():
            observers.append(self._timed("report_observers", self.observer_analysis, live, topo, model, importance))
        self.wardrive = self._timed("wardrive", self.wardrive_section, topo, observe)
        planner_provider = os.environ.get("MESHINSIGHT_PLANNER_REMOTE")
        if planner_provider and self.radio["model"].get("ok"):
            self._planner_beside_coverage(live, topo, planner_provider)
        else:
            self.plan = self._timed("planner", self.planner, live, topo)
            self._publish_positions()
            self.coverage = self._timed("coverage", self.coverage_section, topo)
        self.wardrive_survey()
        if not observers:
            observe()
        report = self._timed("report", self.build_report, live, topo, model, links, importance, observers[0])
        self._timed("history", self.history_section, report, live, history)
        self._timed("health", self.health_section, report, live, topo, model, importance)
        report["prefixes"] = self._timed("prefixes", self.prefixes_section, report)
        self.packets_file = self._timed("packets", PK.export, self)
        from .assurance import enrich
        self._timed("assurance", enrich, self, report)
        self._timed("forecast", self.forecast_section, report)
        self._timed("area_reach", AR.enrich, self, report)
        self._timed("incidents", IN.build, self, report)
        if unheard := self.unheard_section():
            report["unheard"] = unheard
        report["summary"] = SUM.build(report)
        report["meta"]["compute_s"] = round(time.monotonic() - t_start, 2)
        report["meta"]["timings"] = dict(self.timings)
        B = ACC.backend()
        report["meta"]["compute"] = {**self.compute, **(B.describe() if B is not None else {})}
        return report

    def _history_args(self, live) -> tuple[tuple, dict]:
        """What history.build reads of this run, which the positions complete: it only stores itself after the report."""
        region = sorted(self.region_relays)
        names = {pk: (self.nodes[pk].name if pk in self.nodes else None) or pk[:8] for pk in region}
        return (names, self.data_now), dict(
            current={pk: live[pk]["status"] for pk in region}, tz_name=self.cfg.get("timezone", HI.TZ),
            hours={pk: {hr for hr, v in hrs.items() if v >= HI.EVIDENCE} for pk, hrs in self.life_hours().items()},
            sure=self.identified, last={pk: live[pk]["last"] for pk in region}, detect={pk: live[pk]["detect_h"] for pk in region},
            areas={pk: belgian_province(*loc) if (loc := self.model_loc_of(pk)) else None for pk in region})

    def history_apart(self, live):
        """history.build under way in another process, while the analysis goes on; None on SQLite, which
        a small mesh reads in no time."""
        if self.store is None or not self.store.schema:
            return None
        args, kwargs = self._history_args(live)
        pool = ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"))
        try:
            return pool.submit(HI.build_apart, self.store.schema, *args, **kwargs)
        except OSError as exc:                  # no room for a process: history_section builds it
            print(f"[history] no other process: {exc!r}", file=sys.stderr)
            return None
        finally:
            pool.shutdown(wait=False)

    def history_section(self, report, live, apart=None):
        """Availability per regional repeater from the stored runs plus this one, which persist()
        only stores after the report (history.py):
        summary fields on each node, report.uptime, and the history.json payload."""
        h = None
        if apart is not None:
            try:
                h = apart.result()
            except Exception as exc:
                print(f"[history] built here instead: {exc!r}", file=sys.stderr)
        if h is None:
            args, kwargs = self._history_args(live)
            h = HI.build(self.store.conn, *args, **kwargs)
        for n in report["nodes"]:
            n.update(h["report"].get(n["pk"], {}))
        report["insights"] = self.outage_insights(report["nodes"]) + report["insights"]
        report["uptime"] = h["uptime"]
        self.history_file = h["file"]

    def forecast_section(self, report):
        """``p_heard_24h`` on each regional node (None until enough runs trained it) and how the
        past forecasts did, in report.validation.heard_24h (forecast.py)."""
        reg = {n["pk"]: n["p_alive"] for n in report["nodes"] if n["region"]}
        if self.store is None:
            return
        t = report["traffic"]
        collected = {h // 3600 for h, v in zip(t["hours"], t["series"]["network_packets"]) if v and h >= self.t0}
        chance, report["validation"]["heard_24h"], state = FC.run(
            self.store.conn, self.store.get_state("heard_forecast"), reg, self.life_hours(), collected, self.data_now, self.identified)
        for n in report["nodes"]:
            n["p_heard_24h"] = chance.get(n["pk"])
        if state:
            self.persist_out["heard_forecast"] = state

    def prefixes_section(self, report):
        """Who holds each path-hash prefix around the region, weighted by activity (prefixes.py)."""
        center, R = self.region_center, self.region_radius
        p_alive = {n["pk"]: n["p_alive"] for n in report["nodes"]}
        now = self.data_now
        occupants = []
        for pk, n in self.nodes.items():
            if n.adv_type not in PX.RELAY_TYPES or len(pk) < 8:
                continue
            if n.loc:
                if haversine_km(center[0], center[1], n.lat, n.lon) > R + PX.OCCUPANT_KM:
                    continue
            elif pk not in self.region_relays:
                continue
            meta = self.node_meta.get(pk, {})
            last = max([meta.get("last_advert") or 0.0, meta.get("first_seen") or 0.0]
                       + [t for (t, _cf, _o) in self.relay_events.get(pk, {}).values()])
            lat, lon = self.public_loc(pk) if n.loc else (None, None)
            occupants.append({"pk": pk, "lat": lat, "lon": lon,
                              "a": PX.activity(p_alive.get(pk), last, now), "name": n.name})
        located = [{"lat": self.nodes[pk].lat, "lon": self.nodes[pk].lon} for pk in self.region_relays if self.nodes[pk].loc]
        return PX.section(occupants, center, R, located)

    def gone_relays(self, live) -> frozenset[str]:
        """The relays without a sign of life for RETIRE_S, which leave everything published. One that
        still serves as an observer stays."""
        since = self.data_now - RETIRE_S
        listens = lambda pk: max(self.observers.get(pk, {}).get("last_seen") or 0.0, *self.obs_clock.get(pk, [0.0])[-1:]) > since
        return frozenset(pk for pk, lv in live.items() if lv["status"] == "retired" and not listens(pk)
                         and max(lv["last"] or 0.0, self.node_meta.get(pk, {}).get("last_advert") or 0.0) <= since)

    def sure_hours(self) -> dict[str, dict[int, int]]:
        """{repeater: {hour: relays under a prefix only it has}} over this window; persist() stores them
        as the hourly 'sure', with the own packets of the ``identified``."""
        return {pk: Counter(int(self.relay_events[pk][h][0] // 3600) for h in self.sure_relays.get(pk, ()))
                for pk in self.region_relays}

    def life_hours(self) -> dict[str, dict[int, float]]:
        """window_hours, of the ``identified`` repeaters only what liveness() counts: their sure relays
        and own transmissions."""
        out, sure = self.window_hours(), self.sure_hours()
        for pk in out.keys() & self.identified:
            out[pk] = sure[pk] + Counter(int(ts // 3600) for ts, _o in self.own_tx.get(pk, ()))
        return out

    def window_hours(self) -> dict[str, dict[int, float]]:
        """{repeater: {hour: expected relays and own transmissions}} over this window, what persist()
        stores as the hourly 'events'."""
        out = {}
        for pk in self.region_relays if self.n_obs else ():
            out[pk] = hours = defaultdict(float)
            for (ts, cf, _o) in self.relay_events.get(pk, {}).values():
                hours[int(ts // 3600)] += cf
            for (ts, _o) in self.own_tx.get(pk, ()):
                hours[int(ts // 3600)] += 1
        return out

    # --------------------------------------------------------------- report
    def _report_importance(self, topo, live):
        """How much the mesh leans on each repeater, 0.2 to 1. One that is not up keeps at least the
        weight it had while it was: a dead hub relays nothing, and today's window alone would drop
        it from the key repeaters, and lighten it in the score, a day after it fell."""
        bc = topo["betweenness"]
        bc_max = max((bc.get(pk, 0) for pk in self.region_relays), default=0) or 1.0
        relays24 = {pk: sum(cf for (_t, cf, _o) in self.relay_events.get(pk, {}).values()) for pk in self.region_relays}
        r_max = max(relays24.values(), default=0) or 1.0
        importance = {}
        for pk in self.region_relays:
            cut = len(topo["impact"].get(pk, []))
            importance[pk] = 0.2 + 0.4 * bc.get(pk, 0) / bc_max + 0.3 * math.sqrt(relays24[pk] / r_max) + 0.1 * min(cut, 5) / 5
        if self.store is not None:
            # only runs that found it up: an importance raised here is never read back
            for pk, past in self.store.conn.execute(
                    "SELECT h.pubkey, AVG(h.importance) FROM node_history h JOIN runs r ON r.id = h.run_id "
                    "WHERE h.status = 'up' AND r.ts >= ? AND r.ts < ? GROUP BY h.pubkey",
                    (self.now - IMPORTANCE_S, self.now)).fetchall():
                if past is not None and pk in importance and live[pk]["status"] != "up" and live[pk]["basis"] != "none":
                    importance[pk] = max(importance[pk], float(past))
        return importance

    def build_report(self, live, topo, model, links, importance, observers=None) -> dict:
        now = self.data_now
        cfg = self.cfg
        weights = cfg["weights"]
        h1 = now - 3600
        bc = topo["betweenness"]
        meas = {(lk["tx"], lk["rx"]): lk for lk in links}
        self.clock_state = self.clock_assess()
        radio = self.radio_report(model)
        radio_fit = self.radio["model"]
        ranges = self._tx_ranges()
        rx_eff = radio_fit.get("rx", {}) if radio_fit.get("ok") else {}
        samples_by_tx = defaultdict(list)
        for (tx, rx), samples in self.links.samples.items():
            if "obs" in self.links.kinds[tx, rx]:
                samples_by_tx[tx].append((rx, samples))
        nodes_out = []
        spark_hours = 24
        for pk in sorted(self.region_relays | (topo["wide"] & set(self.nodes))):
            n = self.nodes.get(pk)
            meta = self.node_meta.get(pk, {})
            in_reg = pk in self.region_relays
            lv = live.get(pk) or topo["outside"][pk]
            evs = self.relay_events.get(pk, {})
            r1 = sum(cf for (t, cf, _o) in evs.values() if t >= h1)
            r24 = sum(cf for (_t, cf, _o) in evs.values())
            spark = None
            if in_reg:
                spark = [0.0] * spark_hours
                for (t, cf, _o) in evs.values():
                    k = int((now - t) // 3600)
                    if 0 <= k < spark_hours:
                        spark[spark_hours - 1 - k] += cf
                spark = [round(x) for x in spark]
            at = self.airtime.get(pk, [])
            air1 = sum(s for (t, s) in at if t >= h1)
            air24 = sum(s for (_t, s) in at)
            naive_x, bias_w = [], []
            for rx, samples in samples_by_tx[pk]:
                naive_x.extend(samples)
                if rx in rx_eff:
                    bias_w.append((rx_eff[rx], len(samples)))
            obs_bias = (sum(b * n_ for b, n_ in bias_w) / sum(n_ for _, n_ in bias_w)) if bias_w else None
            measured = radio_fit.get("tx_measured", {}).get(pk, 0) if radio_fit.get("ok") else 0
            rng = ranges.get(pk, {})
            lat, lon = self.public_loc(pk) if n and n.loc else (None, None)
            nodes_out.append({
                "pk": pk, "name": (n.name if n else None) or pk[:8], "type": ADV_TYPES.get(n.adv_type if n else None, "?"),
                "lat": lat, "lon": lon, "region": in_reg,
                # Belgian province code ("be-bru" = Brussels): the area whose health score the node counts in
                "area": belgian_province(*loc) if (loc := self.model_loc_of(pk)) else None,
                # the coordinates found here stay here: only how sure they are, and how far from the declared ones
                **({"location_estimate": {k: v for k, v in self.locations[pk].items() if k not in LOC.PRIVATE}}
                   if pk in self.locations else {}),
                **({"position_status": self.misplaced[pk]} if pk in self.misplaced else {}),
                "id_source": meta.get("source"), "status": lv["status"], "p_alive": round(lv["p_alive"], 3),
                "basis": lv["basis"], "gap_h": _r(lv["gap_h"], 2), "rate_h": _r(lv["rate_h"], 2),
                # the last sign of life and what it was: a relay, the repeater's own advert, or only the
                # stored hour it was heard in; then its last relay, and how long an outage takes to show
                "silent_since": None if lv["last"] is None else round(lv["last"]), "silent_basis": lv["since_basis"],
                "last_relay": None if lv["last_relay"] is None else round(lv["last_relay"]),
                "detect_h": _r(lv["detect_h"], 1),
                "relays_1h": round(r1, 1), "relays_24h": round(r24, 1), "observers": lv["observers"],
                "own_tx_24h": len(self.own_tx.get(pk, [])),
                "last_advert_h": _r((now - meta["last_advert"]) / 3600, 1) if meta.get("last_advert") else None,
                "adverts_seen": meta.get("advert_count"),
                "sig_bad": meta.get("sig_bad") or 0,
                # node radio effects: censored radio model (radio.py) only, one source of truth
                "tx_index": _r(radio_fit["tx"].get(pk) if measured else None, 2),
                "tx_se": _r(radio_fit["tx_se"].get(pk) if measured else None, 2),
                "tx_links": measured,
                "rx_index": _r(rx_eff.get(pk), 2),
                "rx_links": radio_fit.get("rx_measured", {}).get(pk, 0) if radio_fit.get("ok") else 0,
                "naive_snr": _r(_median(naive_x), 1), "naive_n": len(naive_x), "observer_bias": _r(obs_bias, 2),
                "radio_margin_db": _r(RM.mean_snr(radio_fit, self.REF_KM, radio_fit["tx"][pk]) - radio_fit["c"], 2) if measured else None,
                # what the RF pillar takes the weighted median of
                "link5_p": _r(RM.p_link(radio_fit, self.REF_KM, radio_fit["tx"][pk]), 3) if measured else None,
                "expected_missing": _r(lv.get("expected_missing"), 2),
                "betweenness": round(bc.get(pk, 0.0), 4), "core": topo["core"].get(pk, 0),
                "degree": len(topo["adj"].get(pk, ())), "articulation": pk in topo["aps"],
                "cuts_off": [x for x in topo["impact"].get(pk, [])][:20],
                "importance": round(importance.get(pk, 0.0), 3),
                "duty_1h": round(air1 / 3600.0, 4), "duty_24h": round(air24 / (self.W * 3600.0), 4),
                "spark": spark,
                "range50_km": rng.get("range50_km"), "range90_km": rng.get("range90_km"),
                "handheld50_km": rng.get("handheld50_km"),
            })
        # ---------------- collisions among relay-capable nodes near the region
        collisions = self.collisions()
        bemesh = self.bemesh_check(nodes_out, collisions)
        # ---------------- traffic
        traffic = self.traffic()
        traffic["areas"] = self.area_traffic(traffic, nodes_out)
        # ---------------- clock
        clock = self.clock()
        # ---------------- observers & robustness
        obs_report, loo = observers if observers is not None else self.observer_analysis(live, topo, model, importance)
        signal = self.signal_report(model, links, loo)
        insights = self.insights(nodes_out, topo, collisions, clock, traffic, signal, obs_report)
        insights = SUM.annotate(self.radio_insights(insights, radio, self.plan))
        edges_out = []
        live_adj = topo["live_adj"]
        for u, vs in topo["adj"].items():
            for v in vs:
                if u < v:
                    e = self.edges[(u, v)]
                    d = self.public_dist(u, v)
                    mu_, mv_ = meas.get((u, v)), meas.get((v, u))
                    loss = self._terrain_loss(u, v, d)
                    edges_out.append({
                        "a": u, "b": v, "w": round(e["w"], 1), "d": _r(d, 1),
                        "snr_ab": _r(mu_["median"] if mu_ else None, 1), "snr_ba": _r(mv_["median"] if mv_ else None, 1),
                        # a direction that carried packets is known to work: condition on it
                        "pred_ab": _r(RM.predict_link(radio_fit, u, v, d, loss, works=e["dir"].get((u, v), 0) > 0), 1),
                        "pred_ba": _r(RM.predict_link(radio_fit, v, u, d, loss, works=e["dir"].get((v, u), 0) > 0), 1),
                        "bridge": tuple(sorted((u, v))) in topo["bridges"],
                        "live": v in live_adj.get(u, ()),
                        "last_h": round((now - e["last"]) / 3600, 1),
                    })
        q = dict(self.resolution_quality)
        q["validation"] = self.validation
        ing = self.store.conn.execute(
            "SELECT source, SUM(packets), SUM(observations), SUM(decode_errors), SUM(hash_mismatch) FROM ingest_stats GROUP BY source").fetchall()
        # PostgreSQL SUM(bigint) returns a Decimal, whereas SQLite returns an int.
        sources = [{"source": r[0], "packets": int(r[1]), "observations": int(r[2]),
                    "decode_errors": int(r[3]), "hash_mismatch": int(r[4])} for r in ing]
        sources = self.source_report(sources)
        shown = self.region_relays - self.gone
        id_src = Counter(self.node_meta.get(pk, {}).get("source", "?").split(":")[0] for pk in shown)
        loc_status = Counter(item["status"] for pk, item in self.locations.items() if pk in shown)
        return {
            "meta": {
                "generated": now, "last_reception": self.last_reception,
                "computed_at": self.now, "window_h": self.W, "version": __version__, "schema_version": 2,
                "region": {"name": cfg["region"]["name"], "lat": self.region_center[0], "lon": self.region_center[1],
                           "radius_km": self.region_radius,
                           **{key: cfg["region"][key] for key in ("code", "name_fr", "name_nl", "brand") if key in cfg["region"]},
                           **({"bbs_url": cfg["bbs_url"]} if cfg.get("bbs_url") else {}),
                           **({"outline": outline} if (outline := self.region_outline()) else {})},
                "radio": {"sf": self.sf, "bw_khz": self.bw, "cr": self.cr, "snr_floor": self.floor,
                          "preset": getattr(self, "preset", None)},
                "counts": {
                    "packets": len(self.packets), "observations": self.n_obs,
                    "observers": len({o for p in self.packets.values() for (o, *_r2) in p["obs"]}),
                    "region_observers": len(self.region_observers), "nodes_known": len(self.nodes),
                    "region_relays": len(shown),
                    "region_relays_identity": dict(id_src),
                },
                "sources": sources, "receptions_excluded": self.n_excluded, "node_link_template": cfg.get("node_link_template"),
                "localization": {"statuses": dict(loc_status),
                                 "applied": sum(self.locations[pk]["applied"] for pk in shown & self.locations.keys())},
                "weights": weights,
            },
            # health_section fills it once the availability history is known
            "score": {"value": None, "ci": [None, None], "pillars": [], "method": H.METHOD},
            "insights": insights,
            "nodes": nodes_out,
            "edges": edges_out,
            "observers": obs_report,
            "signal": signal,
            "traffic": traffic,
            "resilience": {
                "articulation_points": sorted(self._spof(topo)),
                "impact": self._spof(topo),
                "bridges": [list(b) for b in topo["bridges"] if set(b) & self.region_relays],
                "main_share": topo["main_share"], "deg2_share": topo["deg2_share"], "exposed_share": topo["exposed_share"],
                "n_region_alive": topo["n_region_alive"],
            },
            "collisions": collisions,
            "bemesh": bemesh,
            "clock": clock,
            "quality": q,
            "radio": radio,
            "planner": self.plan,
            "coverage": self.coverage,
            "wardrive": self.wardrive,
            "learned": self.learned_report(),
            "models": {"resolver": {**self.resolver_model, "memory": self.memory_stats}},
        }

    # --------------------------------------------------------------- sources
    def source_report(self, totals):
        """meta.sources: the totals since the store began, as ever, with the window's own figures. A poll
        reads the last two minutes again, so the total of ``packets`` counts one packet many times;
        ``window_new_packets`` counts it once, for the source that brought it first."""
        by = {row["source"]: row for row in totals}
        for src, new, obs, errors, mismatch in self.store.conn.execute(
                "SELECT source, SUM(new_packets), SUM(observations), SUM(decode_errors), SUM(hash_mismatch) "
                "FROM ingest_stats WHERE ts >= ? AND ts <= ? GROUP BY source", (self.t0, self.now + 300)).fetchall():
            if src in by:
                by[src].update(window_new_packets=int(new or 0), window_observations=int(obs or 0),
                               window_decode_errors=int(errors or 0), window_hash_mismatch=int(mismatch or 0))
        for name in {s for heard in self.observer_sources.values() for s in heard} - by.keys():
            by[name] = {"source": name, "packets": 0, "observations": 0, "decode_errors": 0, "hash_mismatch": 0}
        for name, row in by.items():
            mine = [heard for heard in self.observer_sources.values() if name in heard]
            for key in ("window_new_packets", "window_observations", "window_decode_errors", "window_hash_mismatch"):
                row.setdefault(key, 0)
            row.update(observers=len(mine), observers_only_here=sum(len(heard) == 1 for heard in mine),
                       last_reception=max((heard[name] for heard in mine), default=None))
        return [by[name] for name in [*(row["source"] for row in totals), *sorted(by.keys() - {r["source"] for r in totals})]]

    UNHEARD_DAYS = 30      # a signed advert older than this no longer says the repeater exists

    def unheard_section(self):
        """Regional repeaters announced on the MeshCore map that no observer of ours ever identified
        (sources/meshcore_map.py), or None without that source. "Not identified", not "silent": one that
        relays with 1-byte hops may carry traffic we cannot tell from another's."""
        source = next(iter(enabled_sources(self.cfg, "meshcore_map")), None)
        state = self.store.get_collector_state(MAP.STATE) if source else None
        if not state or self.now - state["fetched"] > 3 * 86400:
            return None      # a list no longer refreshed would keep what its owner removed from the map
        listed, items = 0, []
        for pk, e in state["nodes"].items():
            if pk in self.hidden or (e["sf"] is not None and e["sf"] != self.sf) or not self._in_region(e["name"], (e["lat"], e["lon"])):
                continue
            listed += 1
            age = self.now - e["claimed"]
            if pk not in self.nodes and -300 <= age <= self.UNHEARD_DAYS * 86400:
                items.append({"pk": pk, "name": e["name"] or pk[:8], "type": e["type"], "lat": round(e["lat"], 5),
                              "lon": round(e["lon"], 5), "advert_h": round(max(0.0, age) / 3600, 1),
                              "area": belgian_province(e["lat"], e["lon"])})
        items.sort(key=lambda r: (r["area"] or "", r["name"], r["pk"]))
        return {"source": source_label(source), "link": source.get("link") or "https://map.meshcore.io",
                "fetched": state["fetched"], "days": self.UNHEARD_DAYS, "listed": listed, "count": len(items),
                "areas": dict(sorted(Counter(r["area"] for r in items if r["area"]).items())), "items": items}

    # ------------------------------------------------------------ collisions
    def collisions(self):
        center, R = self.region_center, self.region_radius
        near = []
        for pk, n in self.nodes.items():
            if n.adv_type in (1, 4) or pk in self.gone:
                continue
            if pk in self.region_relays or (n.loc and haversine_km(center[0], center[1], n.lat, n.lon) <= R + 25):
                near.append(pk)
        groups = {1: defaultdict(list), 2: defaultdict(list)}
        for pk in near:
            for s in (1, 2):
                groups[s][pk[:2 * s]].append(pk)
        pairs = []
        for s in (1, 2):
            for pref, pks in groups[s].items():
                if len(pks) < 2:
                    continue
                for i in range(len(pks)):
                    for j in range(i + 1, len(pks)):
                        a, b = pks[i], pks[j]
                        if a not in self.region_relays and b not in self.region_relays:
                            continue
                        d = self.public_dist(a, b)
                        pairs.append({"bytes": s, "prefix": pref, "a": a, "b": b, "d": _r(d, 1),
                                      "risk": "high" if (d is not None and d < 15) or d is None else ("medium" if d < 35 else "low")})
        pairs.sort(key=lambda x: (-x["bytes"], x["d"] if x["d"] is not None else -1))
        region_list = [pk for pk in near if pk in self.region_relays]
        n1 = sum(1 for pk in region_list if len(groups[1][pk[:2]]) > 1)
        n2 = sum(1 for pk in region_list if len(groups[2][pk[:4]]) > 1)
        return {"pairs": pairs[:200], "region_relays_sharing_1byte": n1, "region_relays_sharing_2byte": n2,
                "region_relays": len(region_list), "nearby_relay_capable": len(near)}

    def bemesh_check(self, nodes_out, collisions):
        """#BEmesh check (bemesh.py) of every regional repeater, by key: its own adverts over the
        clock week, its relays of unscoped floods in the window, its prefix and its clock."""
        pks = {n["pk"] for n in nodes_out if n["region"] and n["type"] == "repeater"} - self.gone
        c = self.store.conn
        since, until = self.data_now - self.CLOCK_DAYS * 86400, self.now + 300
        flood, zero_hop = defaultdict(list), Counter()
        for pk, seen, route, size, raw in c.execute(
                "SELECT a.pubkey, a.first_seen, p.route_type, p.hash_size, CASE WHEN p.transport = 1 THEN p.raw_hex END "
                "FROM adverts a JOIN packets p ON p.hash = a.hash WHERE a.first_seen >= ? AND a.first_seen <= ? "
                "AND (a.sig_ok IS NULL OR a.sig_ok = 1)", (since, until)):
            if pk not in pks:
                continue
            if route in (2, 3):                 # zero-hop adverts go out direct with an empty path
                zero_hop[pk] += 1
                continue
            pkt = decode(raw) if raw else None
            flood[pk].append((seen, size, pkt and BM.scope_of(pkt.payload_type, pkt.payload, pkt.transport_codes[0])))
        direct = {pk for (pk,) in c.execute(
            "SELECT DISTINCT a.pubkey FROM adverts a JOIN observations o ON o.hash = a.hash "
            "WHERE a.first_seen >= ? AND a.first_seen <= ? AND o.hops = 0", (since, until))}
        relays, deep = defaultdict(set), defaultdict(set)
        for h, p in self.packets.items():
            if p["route"] != 1:                 # unscoped floods only (route 0 carries a scope)
                continue
            for key, (pk, cf, _nc) in p.get("res_tree", {}).items():
                if pk in pks and cf >= BM.CONFIDENT:
                    relays[pk].add(h)
                    if len(key) > BM.FLOOD_MAX:
                        deep[pk].add(h)
        shared = {}
        for q in collisions["pairs"]:
            if q["bytes"] == 2 and q["risk"] != "low":
                shared.setdefault(q["a"], q["prefix"])
                shared.setdefault(q["b"], q["prefix"])
        out = {n["pk"]: BM.assess(
            sorted(flood[n["pk"]], key=lambda a: a[0]), zero_hop[n["pk"]], n["pk"] in direct,
            len(relays[n["pk"]]), len(deep[n["pk"]]),
            n["lat"] is not None and n["lon"] is not None and (n["lat"], n["lon"]) != (0, 0),
            shared.get(n["pk"]), self.clock_state.get(n["pk"], {}).get("category")) for n in nodes_out if n["pk"] in pks}
        return {"nodes": out, "summary": dict(Counter(a["state"] for a in out.values()))}

    # --------------------------------------------------------------- traffic
    def traffic(self):
        now = self.data_now
        first_hour = int(self.t0 // 3600)
        current_hour = int(now // 3600)
        hours = [h * 3600 for h in range(first_hour, current_hour + 1)]
        H = len(hours)
        bins = lambda: [0.0] * H
        series = {"network_packets": bins(), "region_packets": bins(), "region_relays": bins(),
                  "region_airtime_s": bins(), "region_floods": bins()}
        type_mix, route_mix, hops_hist, hs_mix, fan_hist = Counter(), Counter(), Counter(), Counter(), Counter()
        relayed_once = total_floods = 0
        local_floods = bins()
        for ps in self.pkt_stats:
            k = int(ps["ts"] // 3600) - first_hour
            if not 0 <= k < H:
                continue
            series["network_packets"][k] += 1
            if not ps["region"]:
                continue
            series["region_packets"][k] += 1
            series["region_relays"][k] += ps["region_relays"]
            type_mix[PAYLOAD_NAMES.get(ps["type"], f"TYPE_{ps['type']}")] += 1
            route_mix[{0: "flood+scope", 1: "flood", 2: "direct", 3: "direct+scope"}[ps["route"]]] += 1
            if ps["route"] in (0, 1) and ps["type"] != PT_CONTROL:
                series["region_floods"][k] += 1
                hops_hist[min(ps["hops"], 20)] += 1
                hs_mix[ps["hash_size"]] += 1
                fan_hist[_fan_bin(ps["fanout"])] += 1
                total_floods += 1
                relayed_once += ps["hops"] >= 1
                # A path heard in the region can have all its hops abroad.
                local_floods[k] += ps["region_relays"] > 0
        for pk in self.region_relays:
            for (t, s) in self.airtime.get(pk, ()):
                k = int(t // 3600) - first_hour
                if 0 <= k < H:
                    series["region_airtime_s"][k] += s
        # baseline from stored hourly history (same hour of day, previous days)
        base = self._baseline(hours, "region_relays_utc")
        recent = [i for i in range(max(0, H - 4), H - 1) if hours[i] >= self.t0]
        last3 = sum(series["region_relays"][i] for i in recent)
        floods = int(sum(series["region_floods"][i] for i in recent))
        relayed = int(sum(local_floods[i] for i in recent))
        # A silent feed cannot distinguish a regional outage from missing observations.
        missing = sum(not series["network_packets"][i] for i in recent)
        base3 = sum(base[i] for i in recent) if base and recent and all(base[i] is not None for i in recent) else None
        if base3 is None:
            # Compare with earlier complete hours. Including the same hours leaks the
            # activity being scored into its own reference and masks a slowdown.
            full = [x for i, x in enumerate(series["region_relays"][:-1])
                    if hours[i] >= self.t0 and i not in recent and series["network_packets"][i]]
            base3 = statistics.fmean(full) * len(recent) if full and recent else None
            base_kind = "window-mean"
        else:
            base_kind = "same-hours-previous-days"
        ratio = (last3 / base3) if base3 and not missing else None
        hop_vals = [h for h, c in hops_hist.items() for _ in range(c)]
        return {
            "hours": hours, "series": {k: [round(x, 2) for x in v] for k, v in series.items()},
            "baseline_region_relays": base, "baseline_kind": base_kind,
            "last3h_region_relays": round(last3, 1), "baseline3h": _r(base3, 1), "flow_ratio": _r(ratio, 3),
            "recent_hours": len(recent),
            "missing_hours": missing, "recent_floods": floods, "recent_relayed": relayed,
            "recent_relayed_share": relayed / floods if floods else None,
            "type_mix": dict(type_mix.most_common()), "route_mix": dict(route_mix),
            "hops_hist": {str(k): v for k, v in sorted(hops_hist.items())},
            "hash_size_mix": {str(k): v for k, v in sorted(hs_mix.items())},
            "fanout_hist": {FAN_LABELS[k]: fan_hist.get(k, 0) for k in range(len(FAN_LABELS))},
            "median_fanout": _median([ps["fanout"] for ps in self.pkt_stats if ps["region"] and ps["route"] in (0, 1) and ps["type"] != PT_CONTROL]),
            "median_hops": _median(hop_vals), "p90_hops": _pct(hop_vals, 0.9),
            "relayed_share": relayed_once / total_floods if total_floods else None,
            "region_floods": total_floods,
        }

    def area_traffic(self, traffic, nodes) -> dict[str, dict]:
        """Relays of each province over the last complete hours against the same hours of the previous
        days, from the hourly 'events' of its repeaters: {"relays", "expected", "days", "ratio",
        "reason" (why there is no ratio), "low" (under AREA_FLOW_LOW on this run and the last)}."""
        cur, n = int(self.data_now // 3600), traffic["recent_hours"]
        area = {n_["pk"]: n_["area"] for n_ in nodes if n_["region"] and n_["area"]}
        if not n or traffic["missing_hours"] or self.store is None:
            return {}
        now, hours, recent = self.window_hours(), range(cur - n, cur), Counter()
        for pk, a in area.items():
            recent[a] += sum(now.get(pk, {}).get(h, 0.0) for h in hours)
        past = [h - 24 * d for d in range(1, AREA_FLOW_DAYS + 1) for h in hours]
        marks = ",".join("?" * len(past))
        c = self.store.conn
        kept = {h for h, in c.execute(f"SELECT hour FROM hourly WHERE scope='network' AND metric='packets' AND hour IN ({marks})", past)}
        days = {d for d in range(1, AREA_FLOW_DAYS + 1) if all(h - 24 * d in kept for h in hours)}
        by_day = defaultdict(Counter)
        for h, pk, v in c.execute(f"SELECT hour, scope, value FROM hourly WHERE metric='events' AND hour IN ({marks})", past):
            if pk in area and (d := (cur - 1 - h) // 24) in days:
                by_day[area[pk]][d] += v
        # a province falls quiet when the observer that heard it stops: that is not its traffic
        seen = self.observer_memory()
        deaf = [o for o, v in seen.items() if v["rate_h"] * n >= OBSERVER_MISSED and
                any(not self._obs_count(o, h * 3600.0, (h + 1) * 3600.0) for h in hours)]
        was_low, low, out = set(self.store.get_state("area_flow_low") or ()), [], {}
        for a in sorted(set(area.values())):
            expected = statistics.median(by_day[a][d] for d in days) if len(days) >= AREA_FLOW_MIN_DAYS else None
            reason = ("history" if expected is None else "few" if expected < AREA_FLOW_MIN else
                      "observer" if sum(seen[o]["areas"].get(a, 0.0) for o in deaf) > AREA_FLOW_LOST else None)
            ratio = None if reason else recent[a] / expected
            if ratio is not None and ratio < AREA_FLOW_LOW:
                low.append(a)
            out[a] = {"relays": round(recent[a], 1), "expected": _r(expected, 1), "days": len(days), "ratio": _r(ratio, 3),
                      "reason": reason, "low": a in low and a in was_low}
        self.persist_out["area_flow_low"] = low
        return out

    def _baseline(self, hours, metric):
        rows = self.store.conn.execute(
            "SELECT hour, value FROM hourly WHERE scope='region' AND metric=? AND hour >= ?",
            (metric, int(hours[0] // 3600) - 28 * 24)).fetchall()
        by_hod = defaultdict(list)
        first = hours[0] // 3600
        for h, v in rows:
            if h < first:
                by_hod[h % 24].append(v)
        if not by_hod:
            return None
        return [(_median(by_hod.get(int(h // 3600) % 24, [])) if len(by_hod.get(int(h // 3600) % 24, [])) >= 2 else None) for h in hours]

    # ----------------------------------------------------------------- clock
    CLOCK_DAYS = 7.0

    def clock_assess(self) -> dict[str, dict]:
        """Clock state of every node with signed adverts in the last week (see clock.py):
        the whole advert series, receive times corrected for observer clock offsets,
        regimes split at clock changes, so a single advert sent at boot reads as a reboot."""
        c = self.store.conn
        groups: dict[tuple, list] = defaultdict(list)
        for p in self.packets.values():
            for (o, ts, _snr, _rssi, path) in p["obs"]:
                groups[(p["hash"], tuple(path))].append((o, ts))
        self.observer_clock = CK.observer_offsets(groups.values())
        since, until = self.data_now - self.CLOCK_DAYS * 86400, self.now + 300
        adverts = {}
        for h, pk, seen, claimed in c.execute(
                "SELECT hash, pubkey, first_seen, claimed_ts FROM adverts WHERE first_seen >= ? AND first_seen <= ? "
                "AND claimed_ts IS NOT NULL AND (sig_ok IS NULL OR sig_ok = 1)", (since, until)):
            if pk not in self.hidden:
                adverts[h] = [pk, seen, claimed, []]
        for h, o, ts, hops in c.execute(
                "SELECT o.hash, o.observer, o.ts, o.hops FROM observations o JOIN adverts a ON a.hash = o.hash "
                "WHERE a.first_seen >= ? AND a.first_seen <= ?", (since, until)):
            if h in adverts and o not in self.hidden:
                adverts[h][3].append((o, ts, hops))
        series: dict[str, list] = defaultdict(list)
        for pk, seen, claimed, rec in adverts.values():
            series[pk].append((CK.receive_time(rec, self.observer_clock) if rec else seen, claimed))
        return {pk: a for pk, s in series.items() if (a := CK.assess(s, self.data_now))}

    def clock(self):
        rows = []
        for pk in self.region_relays:
            a = self.clock_state.get(pk)
            if not a:
                continue
            m = self.node_meta.get(pk, {})
            now = self.data_now
            rows.append({
                "pk": pk, "name": m.get("name") or pk[:8], "category": a["category"],
                "offset_s": round(a["offset_s"]), "last_offset_s": round(a["last_offset_s"]),
                "last_advert_h": round((now - a["last_seen"]) / 3600, 1), "adverts": a["n"],
                "drift_s_day": _r(a["drift_s_per_day"], 1), "reboots": a["reboots"],
                "last_reboot_h": _r((now - a["last_reboot"]) / 3600, 1) if a["last_reboot"] else None,
                "uptime_h": _r(a["uptime_s"] / 3600, 2) if a["uptime_s"] is not None else None,
                "good_before": round(a["last_good"]["offset_s"]) if a["last_good"] else None,
                "good_before_h": round((now - a["last_good"]["seen"]) / 3600, 1) if a["last_good"] else None,
            })
        order = {k: i for i, k in enumerate(("unset", "wrong", "reset", "drift", "ok"))}
        rows.sort(key=lambda r: (order[r["category"]], -abs(r["offset_s"])))
        offs = sorted(self.observer_clock.items(), key=lambda kv: -abs(kv[1]))
        return {"nodes": rows, "summary": dict(Counter(r["category"] for r in rows)),
                "days": self.CLOCK_DAYS, "thresholds_s": {"ok": CK.OK_S, "drift": CK.DRIFT_S, "unset": CK.UNSET_S},
                "observer_offsets": [{"id": o, "name": self.observers.get(o, {}).get("name") or o[:8], "offset_s": round(v, 1)}
                                     for o, v in offs[:20]]}

    # ------------------------------------------------------------ observers
    def observer_analysis(self, live, topo, model, importance):
        per = defaultdict(lambda: {"obs": 0, "packets": set(), "region_ev": 0, "unique_region_ev": 0, "snr": [], "last": None})
        for p in self.packets.values():
            for (o, ts, snr, rssi, path) in p["obs"]:
                d = per[o]
                d["obs"] += 1
                d["packets"].add(p["hash"])
                d["last"] = max(d["last"] or ts, ts)
                if snr is not None:
                    d["snr"].append(snr)
        for pk in self.region_relays:
            for (_t, cf, obss) in self.relay_events.get(pk, {}).values():
                for o in obss:
                    per[o]["region_ev"] += 1
                if len(obss) == 1:
                    per[next(iter(obss))]["unique_region_ev"] += 1
        packet_observers = defaultdict(set)
        for p in self.packets.values():
            for x in p["obs"]:
                packet_observers[p["hash"]].add(x[0])
        uniq = Counter()
        for h, s in packet_observers.items():
            if len(s) == 1:
                uniq[next(iter(s))] += 1
        base_live = self._liveness_pillar(live, importance)[0]
        base_m, to_score = self._rf_inputs()
        use_radio = bool(base_m)
        if not use_radio:
            base_m = self.ref_margins(model)
        base_m = {pk: m for pk, m in base_m.items() if live[pk]["basis"] != "none"}
        wmed = lambda ms: self._wmedian([(v, importance.get(k, 0.2)) for k, v in ms.items()])
        base_rf = self.rf_score(base_m, importance, to_score)
        base_rf_db = wmed(base_m)
        naive_by_obs = self._naive_samples()
        naive_base = _median([x for xs in naive_by_obs.values() for x in xs])
        ranked = sorted(per.items(), key=lambda kv: -kv[1]["region_ev"])
        loo = []
        for oid, d in ranked[:12]:
            if d["region_ev"] == 0:
                continue
            lv2 = self.liveness(exclude_observer=oid)
            s_live = self._liveness_pillar(lv2, importance)[0]
            if use_radio:
                refit = RM.refit_without_rx(self.radio["model"], oid)
                m2 = self._rf_inputs(refit)[0] if refit else {}
            else:
                legacy, _ = self.signal_model(exclude_rx=oid)
                m2 = self.ref_margins(legacy) if legacy.get("ok") else {}
            m2 = {pk: m for pk, m in m2.items() if lv2[pk]["basis"] != "none"}
            s_rf = self.rf_score(m2, importance, to_score) if m2 else None
            naive2 = _median([x for o, xs in naive_by_obs.items() if o != oid for x in xs])
            degraded = sum(1 for pk in self.region_relays if live[pk]["status"] == "up" and lv2[pk]["status"] != "up")
            loo.append({
                "observer": oid, "name": self.observers.get(oid, {}).get("name"),
                "liveness_delta": _r(s_live - base_live, 2), "rf_delta": _r((s_rf - base_rf) if (s_rf is not None and base_rf is not None) else None, 2),
                "naive_snr_delta": _r((naive2 - naive_base) if (naive2 is not None and naive_base is not None) else None, 2),
                "rf_delta_db": _r((wmed(m2) - base_rf_db) if (m2 and base_rf_db is not None) else None, 2),
                "repeaters_degraded": degraded,
            })
        usual = self.observer_memory()
        # one that has gone silent is why the map goes blind somewhere: keep it on the list
        lost = [(oid, {"obs": 0, "packets": (), "region_ev": 0, "unique_region_ev": 0, "snr": [], "last": None})
                for oid in sorted(self.region_observers - per.keys() - self.off_band)
                if self.now - max(self.observers[oid].get("last_seen") or 0.0, usual.get(oid, {}).get("last", 0.0)) <= OBSERVER_KEEP_S]
        out = []
        for oid, d in ranked + lost:
            o = self.observers.get(oid, {})
            # the directory's date is a copy taken now and then; the packets themselves do not lie
            last = max(o.get("last_seen") or 0.0, d["last"] or 0.0, usual.get(oid, {}).get("last", 0.0))
            rate = usual.get(oid, {}).get("rate_h")
            silence = max(0.0, self.data_now - last) / 3600
            lat, lon = self.public_loc(oid)
            out.append({
                "id": oid, "name": o.get("name") or oid[:8], "iata": o.get("iata"), "lat": lat, "lon": lon,
                "region": oid in self.region_observers, "observations": d["obs"], "packets": len(d["packets"]),
                "unique_packets": uniq.get(oid, 0), "region_evidence": d["region_ev"],
                "unique_region_evidence": d["unique_region_ev"],
                "median_snr": _r(_median(d["snr"]), 1), "rx_index": _r(model.get("rx", {}).get(oid) if model.get("ok") else None, 2),
                "rx_se": _r(model.get("rx_se", {}).get(oid) if model.get("ok") else None, 2),
                "noise_floor": o.get("noise_floor"),
                "last_seen_h": _r(max(0.0, self.now - last) / 3600, 2) if last else None,
                "usual_rate_h": _r(rate, 1),
                "silent": bool(last and rate and silence >= OBSERVER_SILENT_H and rate * silence >= OBSERVER_MISSED),
                "firmware": o.get("firmware"), "model": o.get("model"),
                "sources": sorted(self.observer_sources.get(oid, ())),
            })
        return out, {"items": loo, "naive_median_snr": _r(naive_base, 2), "naive_score": _r(self._naive_score(naive_base), 2),
                     "base_rf": _r(base_rf, 2), "base_liveness": _r(base_live, 2)}

    def observer_memory(self) -> dict[str, dict]:
        """{observer: {"last": its last reception, "rate_h": receptions an hour while it was on the
        air, "areas": {area: share of the area's relays it was the one to hear}}}, updated from this
        window over what the previous runs left (persist): an observer that dies is still known a
        day later, when nothing of it is left in the window."""
        if self._observers_seen is None:
            old = (self.store.get_state("observers_seen") if self.store is not None else None) or {}
            seen = {o: v for o, v in old.items() if self.now - OBSERVER_KEEP_S <= v["last"] <= self.data_now}
            total, heard = Counter(), defaultdict(Counter)
            for pk in self.region_relays:
                area = belgian_province(*loc) if (loc := self.model_loc_of(pk)) else None
                for (_ts, cf, obss) in self.relay_events.get(pk, {}).values() if area else ():
                    total[area] += cf
                    for o in obss:
                        heard[o][area] += cf / len(obss)
            for o, ts in self.obs_clock.items():
                on_h = (ts[-1] - self.t0) / 3600
                # under six hours of it left in the window: what it was before says more
                if on_h >= 6 or o not in seen:
                    seen[o] = {"last": ts[-1], "rate_h": round(len(ts) / max(1.0, on_h), 2),
                               "areas": {a: s for a, v in heard[o].items() if (s := round(v / total[a], 3)) > 0}}
                else:
                    seen[o] = {**seen[o], "last": max(seen[o]["last"], ts[-1])}
            self._observers_seen = self.persist_out["observers_seen"] = seen
        return self._observers_seen

    def _naive_samples(self) -> dict[str, list[float]]:
        """What an analyzer shows as 'signal' for the region: SNR at whichever observer heard a
        regional repeater (last hop) or a regional node directly."""
        out = defaultdict(list)
        for (tx, rx), xs in self.links.samples.items():
            if tx in self.region_relays and "obs" in self.links.kinds[(tx, rx)]:
                out[rx].extend(xs)
        return out

    def _naive_score(self, median_snr):
        return None if median_snr is None else 100.0 * _clip((median_snr - self.floor - 3.0) / 12.0)

    # ---------------------------------------------------------------- pillars
    def _liveness_pillar(self, live, importance, idx=None):
        keys = [pk for pk in self.region_relays if live[pk]["basis"] != "none"]
        if idx is not None:
            keys = [keys[i] for i in idx]
        num = sum(importance.get(pk, 0.2) * live[pk]["p_alive"] for pk in keys)
        den = sum(importance.get(pk, 0.2) for pk in keys)
        return (100.0 * num / den if den else 0.0), keys

    def channel_load(self) -> dict:
        """{observer: share of its time on air during which it was hearing a transmission}, for
        the observers that log every copy they hear (radio_links). The others keep one copy per
        packet: 1.6 % at their median site against 9.1 % on 18 December 2026, a floor only."""
        air, online = Counter(), defaultdict(set)
        counting = self.radio["counting"]
        for p in self.packets.values():
            head = 2 + (4 if p["transport"] else 0) + p["payload_len"]
            trace = p["type"] == PT_TRACE       # no stored path: one SNR byte per hop done
            hop = 1 if trace else self._hash_size_of(p, None)
            for o, ts, _snr, _rssi, path in p["obs"]:
                if o in counting:
                    air[o] += self.toa(head + (len(p["fields"].get("hop_snr") or ()) if trace else len(path)) * hop)
                    online[o].add(int(ts // 600))
        return {o: air[o] / (600.0 * len(online[o])) for o in air}

    def channel_raw(self):
        """raw(site, rx): the channel load a receiver of effect ``rx`` would hear at ``site`` from
        who transmits, before any scaling: each transmitter's share of the window on air x P(link
        to the site) (radio model)."""
        m = self.radio["model"]
        on_air = [(tx, sum(s for _t, s in sent) / (self.W * 3600.0)) for tx, sent in self.airtime.items() if self.model_loc_of(tx)]
        reach = float(self.cfg.get("radio_model", {}).get("max_pair_km", RM.MAX_PAIR_KM))
        return lambda site, rx: sum(share * RM.p_link(m, max(d, 0.1), m["tx"].get(tx, 0.0), rx) for tx, share in on_air
                                    if tx != site and (d := self.model_dist(tx, site)) is not None and d <= reach)

    def channel_model(self, load: dict):
        """(heard, fit). ``heard(site, rx)`` is channel_raw scaled to what the copy-logging observers
        measured (``load``); ``fit`` is {"slope", "se", "r", "sites"}. (None, None) without a
        radio model, under three located sites, or when the model does not follow the measures
        (CHANNEL_MIN_R, a scale known to less than its own size): the nearest observer then
        speaks. On 18 December 2026, 19 sites: r = 0.92, slope 0.79; 0.88 to 0.94 on halves of
        the observers. With an average receiver in place of the observer's, r = 0.69."""
        m = self.radio["model"]
        sites = [o for o in load if self.model_loc_of(o)]
        if not m.get("ok") or len(sites) < 3:
            return None, None
        raw = self.channel_raw()
        x, y = [raw(o, m["rx"].get(o, 0.0)) for o in sites], [load[o] for o in sites]
        sxx = sum(a * a for a in x)
        # a site that carries all of the prediction leaves nothing to check the scale against
        if not sxx or min(sxx - a * a for a in x) <= 1e-6 * sxx or len(set(y)) < 2:
            return None, None
        sxy, n = sum(a * b for a, b in zip(x, y)), len(sites)
        slope = sxy / sxx
        # the scale with each site left out in turn (jackknife): the sites do not err alike,
        # and the least-squares error read a third less
        left = [(sxy - a * b) / (sxx - a * a) for a, b in zip(x, y)]
        se = math.sqrt((n - 1) / n * sum((v - statistics.fmean(left)) ** 2 for v in left))
        r = statistics.correlation(x, y)
        if r < CHANNEL_MIN_R or se >= slope:
            return None, None
        # how far off the model is on a site it has not seen: log(measured / predicted without it)
        off = [math.log(b / (s * a)) for a, b, s in zip(x, y, left) if a > 0 and b > 0 and s > 0]
        local = math.sqrt(statistics.fmean(v * v for v in off)) if off else 0.0
        return (lambda site, rx: slope * raw(site, rx)), {"slope": _r(slope, 3), "se": _r(se, 3), "sites": n, "r": _r(r, 2),
                                                           "local": _r(local, 3)}

    def health_section(self, report, live, topo, model, importance):
        """The health score of the area and of each Belgian area below it (health.py), from one row
        per regional repeater: report.score (the top area) and report.areas."""
        refm, to_score = self._rf_inputs()
        rf = {"method": "link-probability" if refm else "legacy-signal",
              "threshold_db": self.radio["model"]["c"] if refm else self.floor}
        if not refm:
            refm = self.ref_margins(model)
        refm = {pk: m for pk, m in refm.items() if live[pk]["basis"] != "none"}
        scale = to_score or (lambda m: 100.0 * _clip((m - 3.0) / 12.0))
        rf["margins"] = refm
        rf["median_margin_db"] = _r(self._wmedian([(v, importance.get(k, 0.2)) for k, v in refm.items()]), 2)
        nodes = {n["pk"]: n for n in report["nodes"]}
        paths = topo["peer_paths"]
        rows, self.channel_at = [], {}      # {repeater: channel load at its receiver}, for the bottlenecks
        self.channel = load = self.channel_load() if self.n_obs else {}
        heard, self.channel_fit = self.channel_model(load) if load else (None, None)
        rx_of = self.radio["model"].get("rx", {})
        for pk in sorted(self.region_relays) if self.n_obs else ():
            n, lv = nodes.get(pk, {}), live[pk]
            # the load at the repeater's own receiver; without a model, what the nearest observer hears
            if heard:
                busy = heard(pk, rx_of.get(pk, 0.0)) if self.model_loc_of(pk) else None
            else:
                near = min(((d, o) for o in load if (d := self.dist(pk, o)) is not None and d <= CHANNEL_KM), default=None)
                busy = load[near[1]] if near else None
            if busy is not None:
                self.channel_at[pk] = busy
            # A pair contributes 0 without a path, half with a single path, and
            # full credit with two paths that share no intermediate repeater.
            res = sum(paths[pk]) / 2 if pk in paths else None
            rows.append({"area": n.get("area"), "w": importance.get(pk, 0.2), "serving": lv["basis"] != "none",
                         "up": lv["status"] == "up", "liveness": lv["p_alive"], "reliability": n.get("up7") if n.get("measurable") else None,
                         "measurable": bool(n.get("measurable")),
                         "known7_h": n.get("known7_h", 0.0),
                         "resilience": res, "rf": scale(refm[pk]) if pk in refm else None,
                         # A transmission gets through when nothing else is on air while it lasts and
                         # just before: exp(-2 x load), the unslotted ALOHA rate.
                         # shortcut: no capture effect (pessimistic) and only decoded airtime
                         # (optimistic); replace by a measured loss rate when one exists.
                         "congestion": None if busy is None else 100.0 * math.exp(-2.0 * busy)})
        # the area tree: the instance's area, its regions, their provinces
        code = self.cfg["region"].get("code")
        root = code or ""
        parent = {root: None}
        for a in subareas(code) if code else ():
            parent[a] = root
            for leaf in subareas(a):
                parent[leaf] = a
        shrink = {a for a, p in parent.items() if p is not None and REGIONS.get(p, {}).get("children")}
        groups = {a: rows if a == root else [r for r in rows if r["area"] in leaves(a)] for a in parent}
        # resident coverage: the mean P of reaching the mesh over the people living in the area
        cov, cover, cover_var = self.coverage or {}, {}, {}
        pop_file = self.cfg.get("population_file", POP.DEFAULT)
        pop = POP.cached(str(pop_file)) if pop_file else None
        if self.n_obs and cov.get("ok") and cov.get("grid") and pop:
            grid, raw = cov["grid"], COV.grid_bytes(cov["grid"])
            # The map stands on the street handheld's offset: fitted on the pings to +- se, or
            # assumed. Moved by that much, every cell moves on the logit scale.
            # shortcut: slope 1.702 / spread, the logistic reading of the normal link curve; point
            # evaluations give a fifth more (the sectors add up), so the range is a little narrow.
            se, basis = street_offset_error((self.wardrive or {}).get("calibration"))
            tau = (cov.get("learned") or {}).get("tau") or self.radio["model"]["tau"]
            shift = H.Z90 * se * 1.702 / math.hypot(tau, cov["sigma_db"], cov["devices"]["street"]["spread_db"])
            at = getattr(self, "residents_p", None)
            moved = [(COV.shift_grid(raw, s), at and [p if p is None else COV.shift_p(p, s) for p in at]) for s in (-shift, shift)]
            cov["street_offset_se_db"] = _r(se, 2)       # published with the map (the report holds this dict)
            cov["street_offset_basis"] = basis
            for a in parent:
                rings = [list(ring) for ring in (self.region_outline() if a == root else belgian_outline(a))]
                mask = COV.inside_mask(grid, rings) if rings else None
                p, lo, hi = ((COV.people_share(grid, pop, mask, r, a_) or {}).get("people_expected") for r, a_ in ((raw, at), *moved))
                if p is not None:
                    cover[a], cover_var[a] = 100.0 * p, (100.0 * (hi - lo) / (2 * H.Z90)) ** 2
        t = report["traffic"]
        flow = H.continuity(t["flow_ratio"], t["recent_relayed_share"]) if self.n_obs else None
        weights = self.cfg["weights"]
        # "An average receiver" is the mean of the observers measured, whose receive effects
        # spread by sigma_rx: another set of observers moves every repeater's margin together.
        systematic = {"coverage": cover_var}
        if to_score and refm:
            radio = self.radio["model"]
            # "An average receiver" is the mean of the measured observers. Their receive effects
            # spread more than the model's prior (7.6 dB against 6 on 18 December 2026): the
            # standard error of that mean takes the spread they show.
            ref = [radio["rx"][o] for o in self.observers if radio.get("rx_measured", {}).get(o, 0) and o in radio["rx"]]
            n_ref = len(ref)
            se = max(radio["sigma_rx"], statistics.stdev(ref) if n_ref > 1 else 0.0) / math.sqrt(max(1, n_ref))
            m = self._wmedian([(v, importance.get(k, 0.2)) for k, v in refm.items()])
            systematic["rf"] = ((to_score(m + se) - to_score(m - se)) / 2) ** 2
            rf.update(reference_receivers=n_ref, reference_se_db=_r(se, 2))
        if fit := self.channel_fit:
            # the scale of the model is known to +- se: every repeater's load moves with it
            level = lambda k: H.direct([{**r, "congestion": 100.0 * (r["congestion"] / 100.0) ** k} for r in rows
                                        if r["congestion"] is not None])["congestion"][0]
            rel = fit["se"] / fit["slope"] if fit["slope"] else 0.0
            if any(r["congestion"] is not None and r["serving"] for r in rows):
                shared = ((level(1 - rel) - level(1 + rel)) / 2) ** 2
                # ... and each province's load to a share of the error on an unseen site, one province
                # apart from the next: d(100 exp(-2 load)) = -score ln(score / 100) x relative error
                rel_local = CHANNEL_LOCAL_SHARE * fit["local"]
                by_leaf = defaultdict(list)
                for r in rows:
                    if r["serving"] and r["congestion"] is not None:
                        by_leaf[r["area"]].append((r["congestion"], r["w"]))
                leaf = {a: (sum(c * w for c, w in v) / sw, sw) for a, v in by_leaf.items() if (sw := sum(w for _c, w in v)) > 0}

                def local(a):
                    mine = [leaf[x] for x in leaf if a == root or x in leaves(a)]
                    total = sum(sw for _m, sw in mine)
                    return sum((sw / total * m * math.log(max(m, 1e-9) / 100.0) * rel_local) ** 2 for m, sw in mine) if total else 0.0
                systematic["congestion"] = {a: shared + local(a) for a in parent}
        scores = H.evaluate(groups, parent, shrink, cover, {"flow": flow}, weights, systematic)
        top = scores[root]
        report["score"] = {"value": top["value"], "ci": top["ci"], "ci_sampling": top["ci_sampling"], "method": H.METHOD,
                           # is it working right now, and how well is it built: the pillars, split
                           "now": {**top["now"], "method": H.NOW_METHOD}, "build": top["build"],
                           "alert": self.score_alert(top["now"], report["meta"]["generated"]),
                           "pillars": self.pillars(live, topo, t, report, top["pillars"], rf, rows)}
        report["areas"] = {
            a: {"name": REGIONS[a]["en"], "name_fr": REGIONS[a]["fr"], "name_nl": REGIONS[a]["nl"], "parent": parent[a] or None,
                "in_service": sum(r["serving"] for r in groups[a]), "up": sum(r["up"] for r in groups[a]),
                **scores[a], "alert": None,
                **({} if subareas(a) else {"outline": belgian_outline(a, 1.0)})}
            for a in parent if a != root}

    def score_alert(self, now: dict, ts: float) -> dict | None:
        """{"baseline", "threshold"} when ``now`` has dropped below its usual level (health.alarm)."""
        runs = self.store.conn.execute("SELECT ts, summary_json FROM runs WHERE ts < ? ORDER BY ts DESC LIMIT 400", (ts,)).fetchall()
        points = [(t, s["now"]) for t, raw in reversed(runs) if (s := json.loads(raw or "{}")).get("now_method") == H.NOW_METHOD]
        return H.alarm(points, now["value"], now["ci_sampling"], ts)

    def pillars(self, live, topo, traffic, report, values, rf, rows):
        """The top area's pillars as published: health.evaluate's values, weights and explanations."""
        w = self.cfg["weights"]
        keys = [pk for pk in self.region_relays if live[pk]["basis"] != "none"]
        retired = sum(live[pk]["basis"] == "none" for pk in self.region_relays - self.gone)      # the nodes published as retired
        st = Counter(live[pk]["status"] for pk in keys)
        margins, floor = rf["margins"], rf["threshold_db"]
        ratio, relayed = traffic["flow_ratio"], traffic["recent_relayed_share"]
        paths = topo["peer_paths"]
        reach, backup = (statistics.fmean(col) for col in zip(*paths.values())) if paths else (None, None)
        reach_fr, backup_fr = (f"{(v or 0) * 100:.1f}".replace(".", ",") for v in (reach, backup))
        ref = ref_fr = ref_nl = ""
        if "reference_se_db" in rf:
            ref = (f" The average receiver is known through {rf['reference_receivers']} observers (± {rf['reference_se_db']:.1f} dB): "
                   "the range includes what another set of observers would change. The terrain behind the probability "
                   "(level, slope, blocked paths, shadowing) is averaged over the past weeks, so an observer going down does not move it.")
            ref_fr = (f" Le récepteur moyen n’est connu qu’à travers {rf['reference_receivers']} observateurs "
                      f"(± {rf['reference_se_db']:.1f}".replace(".", ",") + " dB) : la fourchette inclut ce qu’un autre jeu d’observateurs changerait."
                      " Le terrain derrière la probabilité (niveau, pente, trajets masqués, dispersion) est moyenné sur les semaines passées :"
                      " un observateur qui tombe ne le déplace pas.")
            ref_nl = (f" De gemiddelde ontvanger is alleen gekend via {rf['reference_receivers']} observers "
                      f"(± {rf['reference_se_db']:.1f}".replace(".", ",") + " dB): het interval omvat wat een andere groep observers zou veranderen."
                      " Het terrein achter de kans (niveau, helling, versperde paden, spreiding) is een gemiddelde over de voorbije weken:"
                      " een observer die wegvalt, verschuift het niet.")
        n_hung = topo.get("n_hung", 0)
        hung = f" {n_hung} relays seen too rarely to place their links count by their single best link." if n_hung else ""
        hung_fr = f" {n_hung} relais vus trop rarement pour situer leurs liens comptent par leur seul meilleur lien." if n_hung else ""
        hung_nl = f" {n_hung} repeaters die te zelden gezien zijn om hun verbindingen te plaatsen, tellen mee met hun beste verbinding." if n_hung else ""
        if n_recalled := topo.get("n_recalled", 0):
            hung += f" {n_recalled} links seen in the past week count too, though no observer caught them today."
            hung_fr += f" {n_recalled} liens vus ces sept derniers jours comptent aussi, même si aucun observateur ne les a captés aujourd’hui."
            hung_nl += f" {n_recalled} verbindingen uit de voorbije week tellen ook mee, al ving geen enkele observer ze vandaag op."
        up = report.get("uptime") or {}
        mtbf, half, still = up.get("mtbf_h"), up.get("mttr_median_h"), up.get("open", 0)
        back = back_fr = back_nl = ""
        if up.get("incidents_7d"):
            back = f" Half are back within {half:.1f} h" if half is not None else " Fewer than half are back so far"
            back += f"; {still} still down." if still else "."
            back_fr = f" La moitié sont terminées en moins de {_fr1(half)} h" if half is not None else " Moins de la moitié sont terminées à ce jour"
            back_fr += f" ; {still} encore en cours." if still else "."
            back_nl = f" De helft is voorbij binnen {_fr1(half)} u" if half is not None else " Minder dan de helft is al voorbij"
            back_nl += f"; {still} nog bezig." if still else "."
        measured = sum(1 for r in rows if r["serving"] and r["reliability"] is not None)
        known = sum(r["known7_h"] for r in rows if r["serving"] and r["reliability"] is not None)
        cov = (self.coverage or {}).get("inside") or {}
        # how much of the population the field data can vouch for (wardrive.survey)
        checked = ((self.wardrive or {}).get("survey") or {}).get("measured_share")
        field = f" Wardriving has measured where {checked * 100:.1f}% of residents live." if checked is not None else ""
        field_fr = (f" Le wardriving a mesuré là où vivent {checked * 100:.1f}".replace(".", ",") + " % des habitants."
                    if checked is not None else "")
        field_nl = (f" Wardriving heeft gemeten waar {checked * 100:.1f}".replace(".", ",") + "% van de inwoners woont."
                    if checked is not None else "")
        street_se = (self.coverage or {}).get("street_offset_se_db")
        if street_se is not None:
            basis = self.coverage.get("street_offset_basis")
            field += (f" The range is what ± {street_se:.1f} dB on the street handheld's offset changes: "
                      + {"fitted": "it is fitted on the pings.",
                         "checked": "the pings put the assumed offset that close; their correction is left aside, "
                                    "it does not predict the squares left out better."}.get(
                             basis, "it is an assumption until pings check it."))
            field_fr += (f" La fourchette est ce que change ± {street_se:.1f}".replace(".", ",") + " dB sur l’écart d’un portable dans la rue : "
                         + {"fitted": "il est ajusté sur les pings.",
                            "checked": "les pings situent l’écart supposé à cette distance ; leur correction est laissée de côté, "
                                       "elle ne prédit pas mieux les carrés mis à part."}.get(
                                basis, "c’est une hypothèse tant que des pings ne la vérifient pas."))
            field_nl += (f" Het interval toont wat ± {street_se:.1f}".replace(".", ",") + " dB op de afwijking van een handtoestel op straat verandert: "
                         + {"fitted": "die is afgeleid uit de pings.",
                            "checked": "de pings plaatsen de aangenomen afwijking zo dichtbij; hun correctie wordt niet gebruikt, "
                                       "want ze voorspelt de weggelaten vakken niet beter."}.get(
                                basis, "dat blijft een aanname zolang pings ze niet bevestigen."))
        # the pillar is one national volume: name the province furthest below its own usual level
        low = min((a for a, v in traffic["areas"].items() if v["ratio"] is not None),
                  key=lambda a: traffic["areas"][a]["ratio"], default=None)
        low_en = low_fr = low_nl = ""
        if low:
            share = f"{traffic['areas'][low]['ratio'] * 100:.0f}"
            low_en = f" Lowest province against its own usual level: {REGIONS[low]['en']}, {share}%."
            low_fr = f" Province la plus basse par rapport à son niveau habituel : {REGIONS[low]['fr']}, {share} %."
            low_nl = f" Laagste provincie tegenover haar eigen gewone niveau: {REGIONS[low]['nl']}, {share}%."
        busy, fit = sorted(self.channel.values()), self.channel_fit
        busy_fr = [f"{x * 100:.1f}".replace(".", ",") for x in (statistics.median(busy), busy[-1])] if busy else None
        def P(key, name, detail, inputs, detail_fr, detail_nl):
            p = values.get(key) or {}
            return {"key": key, "name": name, "weight": w.get(key, 0), "value": p.get("value"), "ci": p.get("ci"),
                    "detail": detail, "detail_fr": detail_fr, "detail_nl": detail_nl, "inputs": inputs,
                    **{k: p[k] for k in ("n_eff", "history_share", "measured_share") if k in p}}
        return [
            P("liveness", "Repeater liveness",
              f"Importance-weighted P(alive) over {len(keys)} in-service repeaters ({st.get('up', 0)} up, {st.get('uncertain', 0)} uncertain, "
              f"{st.get('likely-down', 0) + st.get('down', 0)} likely down or down, {st.get('idle', 0)} advert-only); {retired} no longer heard (7 days, or 72 h without a history) excluded.",
              {"in_service": len(keys), "status": dict(st), "retired": retired},
              f"Probabilité moyenne pondérée par l’importance de {len(keys)} répéteurs. Parmi eux, {st['up']} sont en service, "
              f"{st['uncertain']} sont incertains et {st['likely-down'] + st['down']} présentent une panne possible. "
              f"{retired} répéteurs qui ne sont plus entendus (7 jours, ou 72 h sans historique) sont exclus.",
              f"Gemiddelde kans dat {len(keys)} repeaters werken, gewogen naar belang. Daarvan zijn er {st['up']} actief, "
              f"{st['uncertain']} onzeker en {st['likely-down'] + st['down']} mogelijk uitgevallen. "
              f"{retired} repeaters die niet meer gehoord worden (7 dagen, of 72 u zonder geschiedenis) tellen niet mee."),
            P("reliability", "Repeater reliability",
              f"Availability weighted by importance and known time over 7 days ({measured} repeaters, {known:.0f} repeater-hours). "
              f"{up.get('too_rare', 0)} others are heard too rarely for an outage to show within {HI.MEASURABLE_H:.0f} h: they are left out. "
              f"{up.get('incidents_7d', 0)} outages in 7 days; mean time between failures {'—' if mtbf is None else f'{mtbf:.1f}'} h." + back,
              {"repeaters": measured, "known_hours": round(known, 1), "incidents_7d": up.get("incidents_7d"),
               "mtbf_h": up.get("mtbf_h"), "mttr_h": up.get("mttr_h"),
               "mttr_median_h": half, "open": up.get("open"), "too_rare": up.get("too_rare")},
              f"Disponibilité sur 7 jours pondérée par l’importance et la durée connue ({measured} répéteurs, {known:.0f} heures cumulées). "
              f"{up.get('too_rare', 0)} autres sont entendus trop rarement pour qu’une panne se voie en {HI.MEASURABLE_H:.0f} h : ils n’y comptent pas. "
              f"{up.get('incidents_7d', 0)} pannes en 7 jours ; {'—' if mtbf is None else _fr1(mtbf)} h en moyenne entre deux pannes." + back_fr,
              f"Beschikbaarheid over 7 dagen, gewogen naar belang en gekende duur ({measured} repeaters, samen {known:.0f} uur). "
              f"{up.get('too_rare', 0)} andere worden te zelden gehoord om een uitval binnen {HI.MEASURABLE_H:.0f} u te zien: ze tellen hier niet mee. "
              f"{up.get('incidents_7d', 0)} uitvallen in 7 dagen; gemiddeld {'—' if mtbf is None else _fr1(mtbf)} u tussen twee uitvallen." + back_nl),
            P("resilience", "Topology resilience",
              (f"Among {len(paths)} active relays, {reach:.1%} of pairs have an observed path and {backup:.1%} have two "
               "paths with no intermediate relay in common. Both shares count equally." + hung) if paths else "Too few active relays.",
              {"deg2_share": topo["deg2_share"], "exposed_share": topo["exposed_share"], "main_share": topo["main_share"],
               "peers": topo["n_peers"], "reachable_share": reach, "redundant_share": backup, "placed_by_best_link": n_hung,
               "links_from_past_week": n_recalled},
              (f"Sur {len(paths)} relais actifs, {reach_fr} % des paires ont un chemin observé et {backup_fr} % "
               "en ont deux sans relais intermédiaire commun. Les deux parts comptent autant." + hung_fr)
              if paths else "Trop peu de relais actifs.",
              (f"Van {len(paths)} actieve repeaters heeft {reach_fr}% van de paren een waargenomen pad en {backup_fr}% "
               "twee paden zonder gemeenschappelijke tussenliggende repeater. Beide aandelen tellen even zwaar." + hung_nl)
              if paths else "Te weinig actieve repeaters."),
            P("rf", "RF link margin",
              (f"Importance-weighted probability that an average receiver {self.REF_KM:.0f} km away has a working link with the repeater, "
               f"obstacles and link-to-link variation included. Based on {len(margins)} repeaters with measured links and a {floor:.1f} dB threshold."
               + ref)
              if rf["method"] == "link-probability" else
              ("Legacy fixed-effects radio margin while counted links are sparse." if margins else "RF margin pending more measurements."),
              {"method": rf["method"], "threshold_db": floor, "repeaters": len(margins),
               "median_margin_db": rf["median_margin_db"],
               **{k: rf[k] for k in ("reference_receivers", "reference_se_db") if k in rf}},
              (f"Probabilité, pondérée par l’importance, qu’un récepteur moyen situé à {self.REF_KM:.0f} km ait une liaison qui fonctionne "
               f"avec le répéteur, obstacles et écarts d’une liaison à l’autre compris. Le seuil estimé est de {floor:.1f} dB à partir des liaisons "
               f"de {len(margins)} répéteurs." + ref_fr) if rf["method"] == "link-probability" else
              "Marge estimée avec le modèle de signal ajusté sur les liaisons décodées.",
              (f"Kans, gewogen naar belang, dat een gemiddelde ontvanger op {self.REF_KM:.0f} km een werkende verbinding met de repeater heeft, "
               f"met hindernissen en verschillen tussen verbindingen inbegrepen. De drempel wordt geschat op {_fr1(floor)} dB uit de verbindingen "
               f"van {len(margins)} repeaters." + ref_nl) if rf["method"] == "link-probability" else
              "Marge geschat met het signaalmodel op de gedecodeerde verbindingen."),
            P("coverage", "Resident coverage",
              (f"Mean probability that a resident reaches the mesh with a handheld in the street: {cov['people_expected'] * 100:.0f}% "
               f"over {cov['residents']:,} residents; {cov['people_50'] * 100:.0f}% live where it is at least 50%." + field)
              if cov.get("people_expected") is not None else "Coverage map or population grid unavailable.",
              {**{key: cov.get(key) for key in ("people_expected", "people_50", "residents")}, "field_measured_share": checked,
               "street_offset_se_db": street_se},
              (f"Probabilité moyenne qu’un habitant joigne le maillage avec une radio portative dans la rue : {cov['people_expected'] * 100:.0f} % "
               f"sur {cov['residents']:,} habitants ; {cov['people_50'] * 100:.0f} % vivent là où elle atteint au moins 50 %.".replace(",", "\u202f")
               + field_fr)
              if cov.get("people_expected") is not None else "Carte de couverture ou grille de population indisponible.",
              (f"Gemiddelde kans dat een inwoner de mesh bereikt met een handtoestel op straat: {cov['people_expected'] * 100:.0f}% "
               f"over {cov['residents']:,} inwoners; {cov['people_50'] * 100:.0f}% woont waar die kans minstens 50% is.".replace(",", ".")
               + field_nl)
              if cov.get("people_expected") is not None else "Dekkingskaart of bevolkingsraster niet beschikbaar."),
            P("congestion", "Airtime & congestion",
              f"How often a transmission finds the channel free, from the airtime heard by the {len(busy)} observers that log every copy: "
              f"the channel is busy {statistics.median(busy) * 100:.1f}% of the time at the median site, {busy[-1] * 100:.1f}% at the busiest. "
              + (f"Each repeater's own load is what the transmitters and the radio model give at its receiver, scaled to these measures "
                 f"(correlation {fit['r']:.2f} over {fit['sites']} sites). " if fit else
                 f"Each repeater takes the nearest of them within {CHANNEL_KM:.0f} km. ")
              + "Transmissions lost to a collision are not heard: a floor."
              if busy else "No observer logs every copy it hears: the load of the channel is unknown.",
              {"observers": len(busy), "median_busy_share": _r(statistics.median(busy), 4) if busy else None,
               "max_busy_share": _r(busy[-1], 4) if busy else None, "model": fit, "radius_km": None if fit else CHANNEL_KM},
              f"Part des émissions qui trouvent le canal libre, d’après le temps d’antenne entendu par les {len(busy)} observateurs qui notent chaque copie : "
              f"le canal est occupé {busy_fr[0]} % du temps au site médian, {busy_fr[1]} % au plus chargé. "
              + (f"La charge de chaque répéteur est celle que donnent les émetteurs et le modèle radio à son récepteur, mise à l’échelle de ces mesures "
                 f"(corrélation {fit['r']:.2f}".replace(".", ",") + f" sur {fit['sites']} sites). " if fit else
                 f"Chaque répéteur prend le plus proche d’entre eux à moins de {CHANNEL_KM:.0f} km. ")
              + "Les émissions perdues dans une collision ne sont pas entendues : c’est un plancher."
              if busy else "Aucun observateur ne note chaque copie entendue : la charge du canal est inconnue.",
              f"Aandeel van de uitzendingen dat het kanaal vrij vindt, volgens de zendtijd die de {len(busy)} observers horen die elke kopie noteren: "
              f"het kanaal is {busy_fr[0]}% van de tijd bezet op de mediane plek en {busy_fr[1]}% op de drukste. "
              + (f"De belasting van elke repeater volgt uit de zenders en het radiomodel bij zijn ontvanger, geschaald naar deze metingen "
                 f"(correlatie {fit['r']:.2f}".replace(".", ",") + f" over {fit['sites']} plekken). " if fit else
                 f"Elke repeater neemt de dichtstbijzijnde observer binnen {CHANNEL_KM:.0f} km. ")
              + "Uitzendingen die door een botsing verloren gaan, worden niet gehoord: dit is een ondergrens."
              if busy else "Geen enkele observer noteert elke kopie die hij hoort: de belasting van het kanaal is onbekend."),
            P("flow", "Traffic continuity",
              (f"Regional relays over {traffic['recent_hours']} complete hours: {traffic['last3h_region_relays']:.0f} vs baseline {traffic['baseline3h']:.0f}. "
               + (f"{traffic['recent_relayed']} of {traffic['recent_floods']} floods relayed locally." if relayed is not None else
                  "No floods observed. Only relay volume counts.") + low_en) if ratio is not None else "Incomplete observations or missing baseline.",
              {"ratio": ratio, "relayed_share": relayed, "floods": traffic["recent_floods"], "missing_hours": traffic["missing_hours"],
               "lowest_area": low, "lowest_ratio": traffic["areas"][low]["ratio"] if low else None},
              (f"{traffic['last3h_region_relays']:.0f} relais régionaux sur {traffic['recent_hours']} h complètes, contre "
               f"{traffic['baseline3h']:.0f} attendus. " + (f"{traffic['recent_relayed']} diffusions relayées localement sur {traffic['recent_floods']}."
               if relayed is not None else "Aucune diffusion observée. Seul le volume de relais compte.") + low_fr)
              if ratio is not None else "Observations incomplètes ou référence indisponible.",
              (f"{traffic['last3h_region_relays']:.0f} regionaal doorgestuurde pakketten over {traffic['recent_hours']} volledige uren, tegenover "
               f"{traffic['baseline3h']:.0f} verwacht. " + (f"{traffic['recent_relayed']} van de {traffic['recent_floods']} floods lokaal doorgestuurd."
               if relayed is not None else "Geen floods waargenomen. Alleen het volume telt.") + low_nl)
              if ratio is not None else "Onvolledige waarnemingen of geen referentie beschikbaar."),
        ]

    # ---------------------------------------------------------------- signal
    def signal_report(self, model, links, loo):
        kinds = Counter(k for lk in links for k in lk["kinds"])
        samples_by_kind = Counter()
        for (tx, rx), xs in self.links.samples.items():
            for k in self.links.kinds[(tx, rx)]:
                samples_by_kind[k] += len(xs)
        scatter = []
        for lk in links:
            if lk["d"] is not None and (lk["tx"] in self.region_nodes or lk["rx"] in self.region_nodes):
                scatter.append([round(self.public_dist(lk["tx"], lk["rx"]), 2), round(lk["median"], 1), lk["n"], "trace" in lk["kinds"]])
        m = {k: model.get(k) for k in ("ok", "mu", "beta", "sigma", "r2", "n_links", "path_loss_exponent", "xbar", "reason")}
        m["ref_km"] = self.REF_KM
        m["discover_samples"] = getattr(self, "discover_links", 0)
        return {
            "model": {k: (_r(v, 3) if isinstance(v, float) else v) for k, v in m.items()},
            "links_by_kind": dict(kinds), "samples_by_kind": dict(samples_by_kind),
            "scatter": scatter[:3000], "loo": loo,
        }

    # --------------------------------------------------------------- insights
    def outage_insights(self, nodes):
        """The important repeaters out of service or doubtful, counted as every page does (summary.declared): only a
        declared outage is one, and a repeater heard too rarely to judge is neither. Needs the history's fields."""
        out = []
        gap = lambda n: (self.data_now - SUM.silent_from(n, self.data_now)) / 3600 if n["gap_h"] is None else n["gap_h"]
        pl, c1 = SUM._plural, _fr1
        reg = [n for n in nodes if n["region"]]
        imp_cut = _pct([n["importance"] for n in reg if n["status"] != "retired"], 0.75) or 0
        followed = [n for n in reg if n["status"] != "retired" and n["measurable"] and n["importance"] >= imp_cut]
        down = sorted(filter(SUM.declared, followed), key=gap)     # what just fell first, not a hub dead for three weeks

        def told(items, silent, usual):
            # the pace is that of the window: after a longer silence it is zero, not the usual one
            return [f"{n['name']} ({silent(n)}{usual(n) if gap(n) < self.W else ''})" for n in items[:5]]
        if down:
            out.append({"kind": "repeaters_down", "n": len(down), "severity": "critical", "title": f"{len(down)} important repeater(s) probably down",
                        "detail": "; ".join(told(down, lambda n: f"silent {gap(n):.1f} h", lambda n: f", usual {n['rate_h']:.1f} relays/h")),
                        "nodes": [n["pk"] for n in down]})
            out[-1].update(
                title_fr=pl(len(down), "{n} répéteur important probablement en panne", "{n} répéteurs importants probablement en panne"),
                detail_fr=" · ".join(told(down, lambda n: f"silence de {c1(gap(n))} h", lambda n: f", rythme habituel {c1(n['rate_h'])} relais/h")),
                title_nl=pl(len(down), "{n} belangrijke repeater waarschijnlijk uitgevallen", "{n} belangrijke repeaters waarschijnlijk uitgevallen"),
                detail_nl=" · ".join(told(down, lambda n: f"{c1(gap(n))} u stil", lambda n: f", gewoonlijk {c1(n['rate_h'])} doorgestuurde pakketten/u")),
            )
        # a silence that looks like an outage stays doubtful until a second analysis finds it too
        unc = [n for n in followed if n["status"] in ("uncertain", *SUM.FAILING) and not SUM.declared(n)]
        if unc:
            out.append({"kind": "repeaters_quiet", "n": len(unc), "severity": "warning", "title": f"{len(unc)} key repeater(s) unusually quiet",
                        "detail": "; ".join(told(unc, lambda n: f"silent {gap(n):.1f} h", lambda n: f", usual {n['rate_h']:.1f}/h")),
                        "nodes": [n["pk"] for n in unc]})
            out[-1].update(
                title_fr=pl(len(unc), "{n} répéteur important inhabituellement silencieux", "{n} répéteurs importants inhabituellement silencieux"),
                detail_fr=" · ".join(told(unc, lambda n: f"silence de {c1(gap(n))} h", lambda n: f", rythme habituel {c1(n['rate_h'])} relais/h")),
                title_nl=pl(len(unc), "{n} belangrijke repeater ongewoon stil", "{n} belangrijke repeaters ongewoon stil"),
                detail_nl=" · ".join(told(unc, lambda n: f"{c1(gap(n))} u stil", lambda n: f", gewoonlijk {c1(n['rate_h'])} doorgestuurde pakketten/u")),
            )
        return SUM.annotate(out)

    def insights(self, nodes, topo, collisions, clock, traffic, signal, observers):
        out = []
        pl, c1 = SUM._plural, _fr1
        byk = {n["pk"]: n for n in nodes}
        reg = [n for n in nodes if n["region"]]
        imp_cut = _pct([n["importance"] for n in reg if n["status"] != "retired"], 0.75) or 0
        cuts = list(self._spof(topo).items())
        if cuts:
            a, c = cuts[0]
            # most points cut off one or two nodes: worth knowing, not a problem of the day
            serious = len(c) >= 3 or any((byk.get(pk) or {}).get("importance", 0) >= imp_cut for pk, _ in cuts)
            nm = lambda pk: (byk.get(pk) or {}).get("name") or (self.nodes.get(pk).name if pk in self.nodes else pk[:8]) or pk[:8]
            out.append({"kind": "single_points", "n": len(cuts), "severity": "warning" if serious else "info", "title": f"{len(cuts)} repeater(s) alone hold part of the mesh",
                        "detail": f"Worst: if {nm(a)} fails, {len(c)} node(s) lose their only path to the main mesh ({', '.join(nm(x) for x in c[:6])}{'…' if len(c) > 6 else ''}). "
                                  f"No other path was seen in the past 7 days; each of them cuts off at most {len(c)} node(s).",
                        # the points themselves, worst first; the nodes the worst one would cut off apart
                        "nodes": [pk for pk, _ in cuts], "cut_off": list(c)})
            out[-1].update(
                title_fr=pl(len(cuts), "{n} répéteur tient seul une partie du réseau", "{n} répéteurs tiennent seuls une partie du réseau"),
                detail_fr=f"La perte de {nm(a)} isolerait {pl(len(c), '{n} nœud', '{n} nœuds')} du maillage principal, dont {', '.join(nm(x) for x in c[:6])}. Aucun autre chemin n’a été vu en 7 jours ; chacun isole au plus {pl(len(c), '{n} nœud', '{n} nœuds')}.",
                title_nl=pl(len(cuts), "Een deel van het netwerk hangt af van {n} repeater", "Delen van het netwerk hangen af van {n} repeaters"),
                detail_nl=f"Als {nm(a)} uitvalt, {pl(len(c), 'verliest {n} knooppunt', 'verliezen {n} knooppunten')} het enige pad naar de hoofdmesh, waaronder {', '.join(nm(x) for x in c[:6])}. In 7 dagen is geen ander pad gezien; elk ervan snijdt hoogstens {pl(len(c), '{n} knooppunt', '{n} knooppunten')} af.",
            )
        hs = traffic.get("hash_size_mix", {})
        tot = sum(hs.values())
        if tot and hs.get("1", 0) / tot > 0.3:
            hi = [p for p in collisions["pairs"] if p["bytes"] == 1 and p["risk"] == "high"]
            out.append({"kind": "one_byte_hashes", "n": round(hs.get('1', 0) / tot * 100), "severity": "warning", "title": f"{hs.get('1', 0) / tot * 100:.0f}% of regional floods still use 1-byte path hashes",
                        "detail": f"{collisions['region_relays_sharing_1byte']}/{collisions['region_relays']} regional repeaters share their 1-byte hash with another relay nearby "
                                  f"({len(hi)} pairs closer than 15 km). Ambiguous hops are resolved probabilistically here, but analyzers that match prefixes merge these nodes. "
                                  f"2- or 3-byte path hashes remove the ambiguity.", "nodes": []})
            out[-1].update(
                title_fr=f"{hs.get('1', 0) / tot * 100:.0f} % des diffusions régionales utilisent un préfixe d’un octet",
                detail_fr=f"{collisions['region_relays_sharing_1byte']} répéteurs régionaux sur {collisions['region_relays']} partagent leur préfixe. {len(hi)} paires se trouvent à moins de 15 km. Des préfixes de deux ou trois octets réduisent les collisions.",
                title_nl=f"{hs.get('1', 0) / tot * 100:.0f}% van de regionale floods gebruikt nog padhashes van 1 byte",
                detail_nl=f"{collisions['region_relays_sharing_1byte']} van de {collisions['region_relays']} regionale repeaters delen hun prefix van 1 byte. {len(hi)} paren liggen minder dan 15 km uit elkaar. Padhashes van 2 of 3 bytes verminderen de verwarring.",
            )
        two = [p for p in collisions["pairs"] if p["bytes"] == 2]
        if two:
            nm2 = lambda pk: (self.nodes.get(pk).name if pk in self.nodes else None) or pk[:8]
            out.append({"kind": "two_byte_collisions", "n": len(two), "severity": "info", "title": f"{len(two)} pair(s) collide even on 2-byte hashes",
                        "detail": "; ".join(f"{nm2(p['a'])} / {nm2(p['b'])} share {p['prefix'].upper()} ({p['d']} km)" for p in two[:4]) +
                                  ". Only 3-byte path hashes separate them.", "nodes": [x for p in two[:4] for x in (p["a"], p["b"])]})
            out[-1].update(
                title_fr=pl(len(two), "{n} paire partage un préfixe même sur deux octets", "{n} paires partagent un préfixe même sur deux octets"),
                detail_fr=" · ".join(f"{nm2(p['a'])} et {nm2(p['b'])} partagent {p['prefix'].upper()} ({p['d']} km)" for p in two[:4]) + ". Leurs préfixes diffèrent à trois octets.",
                title_nl=pl(len(two), "{n} paar deelt zelfs een prefix van 2 bytes", "{n} paren delen zelfs een prefix van 2 bytes"),
                detail_nl=" · ".join(f"{nm2(p['a'])} en {nm2(p['b'])} delen {p['prefix'].upper()} ({p['d']} km)" for p in two[:4]) + ". Alleen padhashes van 3 bytes onderscheiden ze.",
            )
        ck = defaultdict(list)
        for r in clock["nodes"]:
            ck[r["category"]].append(r)
        def unset_label(r):
            up = "" if r["uptime_h"] is None else (", last advert sent right at boot" if r["uptime_h"] < 1 / 6
                                                    else f", up {_ago_h(r['uptime_h'])} at its last advert")
            return f"{r['name']} ({CK.fmt_offset(r['offset_s'])}{up})"

        if ck["unset"]:
            rs = ck["unset"]
            out.append({"kind": "clock_unset", "n": len(rs), "severity": "info", "title": f"{len(rs)} regional repeater(s) running on a clock never set since boot",
                        "detail": "; ".join(unset_label(r) for r in rs[:6]) +
                                  ". Without a battery-backed RTC the clock restarts at a firmware date on every boot. After each reboot their adverts "
                                  "are dated earlier than the ones companions already stored, so these ignore them as replays, and time-based features break. "
                                  "Sync the clock from the companion app after each reboot, or fit an RTC/GPS.",
                        "nodes": [r["pk"] for r in rs]})
            out[-1].update(
                title_fr=pl(len(rs), "{n} répéteur régional dont l’horloge est restée à la date du micrologiciel",
                            "{n} répéteurs régionaux dont l’horloge est restée à la date du micrologiciel"),
                detail_fr=", ".join(r['name'] for r in rs[:6]) + ". Après un redémarrage, des annonces datées avant celles déjà enregistrées peuvent être ignorées par les compagnons.",
                title_nl=pl(len(rs), "{n} regionale repeater met een klok die sinds het opstarten nooit is ingesteld",
                            "{n} regionale repeaters met een klok die sinds het opstarten nooit is ingesteld"),
                detail_nl=", ".join(r['name'] for r in rs[:6]) + ". Na een herstart kunnen companions adverts negeren die ouder gedateerd zijn dan wat ze al hebben opgeslagen.",
            )
        if ck["wrong"]:
            rs = ck["wrong"]
            ahead = [r for r in rs if r["offset_s"] > 0]
            out.append({"kind": "clock_wrong", "n": len(rs), "severity": "info", "title": f"{len(rs)} regional repeater(s) with a clock off by more than an hour",
                        "detail": "; ".join(f"{r['name']} ({CK.fmt_offset(r['offset_s'])})" for r in rs[:6]) + "." +
                                  (f" A clock set in the future is sticky: once corrected, nodes that stored its future-dated advert ignore its "
                                   f"new adverts until real time catches up (up to {CK.fmt_offset(max(r['offset_s'] for r in ahead)).rsplit(' ', 1)[0]})."
                                   if ahead else ""),
                        "nodes": [r["pk"] for r in rs]})
            out[-1].update(
                title_fr=pl(len(rs), "{n} répéteur régional avec plus d’une heure d’écart d’horloge", "{n} répéteurs régionaux avec plus d’une heure d’écart d’horloge"),
                detail_fr=", ".join(r['name'] for r in rs[:6]) + ". Une annonce datée dans le futur peut retarder la prise en compte des annonces suivantes, même après correction de l’horloge.",
                title_nl=pl(len(rs), "{n} regionale repeater met een klok die meer dan een uur afwijkt", "{n} regionale repeaters met een klok die meer dan een uur afwijkt"),
                detail_nl=", ".join(r['name'] for r in rs[:6]) + ". Een advert met een datum in de toekomst kan de volgende adverts tegenhouden, ook nadat de klok is gelijkgezet.",
            )
        if ck["reset"]:
            rs = ck["reset"]
            out.append({"kind": "clock_reset", "n": len(rs), "severity": "info", "title": f"{len(rs)} regional repeater(s) rebooted and lost the time",
                        "detail": "; ".join(f"{r['name']} (rebooted {_ago_h(r['last_reboot_h'])} ago, clock was {CK.fmt_offset(r['good_before'])} before)"
                                            for r in rs[:6]) +
                                  ". Not a broken clock: the advert sent at boot carries the firmware's default date. It is usually set again "
                                  "soon; the next advert will tell. Until then, companions that already know it ignore its adverts as replays.",
                        "nodes": [r["pk"] for r in rs]})
            out[-1].update(
                title_fr=pl(len(rs), "{n} répéteur régional a perdu l’heure au redémarrage", "{n} répéteurs régionaux ont perdu l’heure au redémarrage"),
                detail_fr=", ".join(r['name'] for r in rs[:6]) + ". L’annonce de démarrage utilise la date du micrologiciel. Une nouvelle annonce permettra de vérifier si l’heure a été réglée.",
                title_nl=pl(len(rs), "{n} regionale repeater is herstart en de tijd kwijt", "{n} regionale repeaters zijn herstart en de tijd kwijt"),
                detail_nl=", ".join(r['name'] for r in rs[:6]) + ". De advert bij het opstarten draagt de standaarddatum van de firmware. De volgende advert zal tonen of de klok is ingesteld.",
            )
        flaky = sorted([r for r in clock["nodes"] if r["reboots"] >= 2], key=lambda r: -r["reboots"])
        if flaky:
            out.append({"kind": "reboots", "n": len(flaky), "severity": "warning", "title": f"{len(flaky)} regional repeater(s) rebooted several times this week",
                        "detail": "; ".join(f"{r['name']} ({r['reboots']}×)" for r in flaky[:6]) +
                                  ". Seen through clock resets in their signed adverts. Repeated reboots usually point to power "
                                  "(solar or battery brown-outs) or a crashing firmware.",
                        "nodes": [r["pk"] for r in flaky]})
            out[-1].update(
                title_fr=pl(len(flaky), "{n} répéteur régional a redémarré plusieurs fois cette semaine", "{n} répéteurs régionaux ont redémarré plusieurs fois cette semaine"),
                detail_fr=" · ".join(f"{r['name']} ({r['reboots']}×)" for r in flaky[:6]) + ". Les remises à zéro de l’horloge signée peuvent signaler une alimentation instable ou un problème de micrologiciel.",
                title_nl=pl(len(flaky), "{n} regionale repeater is deze week meermaals herstart", "{n} regionale repeaters zijn deze week meermaals herstart"),
                detail_nl=" · ".join(f"{r['name']} ({r['reboots']}×)" for r in flaky[:6]) + ". Terugspringende klokken in de ondertekende adverts kunnen wijzen op een onstabiele voeding of een firmwareprobleem.",
            )
        weak = [n for n in reg if n["tx_index"] is not None and n["tx_links"] >= 2 and n["tx_index"] <= -5
                and n["tx_index"] + 1.96 * (n["tx_se"] or 99) < 0]
        if weak:
            weak.sort(key=lambda n: n["tx_index"])
            out.append({"kind": "weak_transmitters", "n": len(weak), "severity": "info", "title": f"{len(weak)} repeater(s) heard ≥5 dB below expectation",
                        "detail": "; ".join(f"{n['name']} ({n['tx_index']:+.1f} dB ±{1.96 * n['tx_se']:.1f})" for n in weak[:5]) +
                                  ". Radio-model transmit effect, corrected for distance, terrain and who is listening: look at antenna, cable, height or TX power.",
                        "nodes": [n["pk"] for n in weak]})
            out[-1].update(
                title_fr=pl(len(weak), "{n} répéteur reçu au moins 5 dB sous la valeur attendue", "{n} répéteurs reçus au moins 5 dB sous la valeur attendue"),
                detail_fr=" · ".join(f"{n['name']} ({c1(n['tx_index'], '+')} dB ±{c1(1.96 * n['tx_se'])})" for n in weak[:5]) + ". Effet d’émission du modèle radio, corrigé de la distance, du relief et des récepteurs : vérifiez l’antenne, le câble, la hauteur ou la puissance.",
                title_nl=pl(len(weak), "{n} repeater minstens 5 dB zwakker ontvangen dan verwacht", "{n} repeaters minstens 5 dB zwakker ontvangen dan verwacht"),
                detail_nl=" · ".join(f"{n['name']} ({c1(n['tx_index'], '+')} dB ±{c1(1.96 * n['tx_se'])})" for n in weak[:5]) + ". Zendeffect uit het radiomodel, gecorrigeerd voor afstand, terrein en ontvangers: controleer antenne, kabel, hoogte of vermogen.",
            )
        strong = sorted([n for n in reg if n["tx_index"] is not None and n["tx_links"] >= 2 and n["tx_index"] >= 2
                         and n["tx_index"] - 1.96 * (n["tx_se"] or 99) > 0], key=lambda n: -n["tx_index"])[:4]
        if strong:
            out.append({"kind": "strong_transmitters", "n": len(strong), "severity": "good", "title": "Best-heard repeaters once observer bias is removed",
                        "detail": "; ".join(f"{n['name']} ({n['tx_index']:+.1f} dB ±{1.96 * n['tx_se']:.1f})" for n in strong) +
                                  " above an average node at the same distance.", "nodes": [n["pk"] for n in strong]})
            out[-1].update(
                title_fr="Répéteurs les mieux reçus après correction du biais des observateurs",
                detail_fr=" · ".join(f"{n['name']} ({c1(n['tx_index'], '+')} dB ±{c1(1.96 * n['tx_se'])})" for n in strong) + " par rapport à un nœud moyen à la même distance.",
                title_nl="Best ontvangen repeaters na correctie voor de observers",
                detail_nl=" · ".join(f"{n['name']} ({c1(n['tx_index'], '+')} dB ±{c1(1.96 * n['tx_se'])})" for n in strong) + " tegenover een gemiddeld knooppunt op dezelfde afstand.",
            )
        hot = sorted([n for n in reg if n["duty_1h"] >= 0.05], key=lambda n: -n["duty_1h"])
        if hot:
            out.append({"kind": "busy_airtime", "n": len(hot), "severity": "warning", "title": f"{len(hot)} repeater(s) above 5% TX duty cycle",
                        "detail": "; ".join(f"{n['name']} {n['duty_1h'] * 100:.1f}%" for n in hot[:5]) + " (observed lower bound; legal limit 10%).",
                        "nodes": [n["pk"] for n in hot]})
            out[-1].update(
                title_fr=pl(len(hot), "{n} répéteur en émission plus de 5 % du temps", "{n} répéteurs en émission plus de 5 % du temps"),
                detail_fr=" · ".join(f"{n['name']} ({c1(n['duty_1h'] * 100)} %)" for n in hot[:5]) + ". Borne inférieure calculée sur la dernière heure.",
                title_nl=pl(len(hot), "{n} repeater zendt meer dan 5% van de tijd", "{n} repeaters zenden meer dan 5% van de tijd"),
                detail_nl=" · ".join(f"{n['name']} ({c1(n['duty_1h'] * 100)}%)" for n in hot[:5]) + ". Ondergrens, berekend over het laatste uur.",
            )
        loo = signal.get("loo", {}).get("items", [])
        if loo:
            wn = max(loo, key=lambda x: abs(x["naive_snr_delta"] or 0))
            wo = max(loo, key=lambda x: abs(x["rf_delta_db"] or 0))
            out.append({"kind": "observer_sensitivity", "severity": "info", "title": "Signal metric sensitivity to single observers (leave-one-out)",
                        "detail": f"Removing one observer shifts the naive 'SNR at observers' median by up to {abs(wn['naive_snr_delta'] or 0):.1f} dB ({wn['name']}) "
                                  f"and the debiased per-repeater margin by up to {abs(wo['rf_delta_db'] or 0):.1f} dB ({wo['name']}). See the Signal tab.", "nodes": []})
            out[-1].update(
                title_fr="Sensibilité des mesures au retrait d’un observateur",
                detail_fr=f"Le retrait d’un observateur déplace le SNR brut médian de {c1(abs(wn['naive_snr_delta'] or 0))} dB au maximum ({wn['name']}) et la marge corrigée de {c1(abs(wo['rf_delta_db'] or 0))} dB ({wo['name']}).",
                title_nl="Gevoeligheid van de metingen voor het wegvallen van één observer",
                detail_nl=f"Zonder één observer verschuift de ruwe mediaan van de SNR met hoogstens {c1(abs(wn['naive_snr_delta'] or 0))} dB ({wn['name']}) en de gecorrigeerde marge met hoogstens {c1(abs(wo['rf_delta_db'] or 0))} dB ({wo['name']}).",
            )
            dep = max(loo, key=lambda x: x["repeaters_degraded"])
            if dep["repeaters_degraded"] > 0:
                out.append({"kind": "observer_dependency", "n": dep['repeaters_degraded'], "severity": "info", "title": f"Most relied-upon observer: {dep['name']}",
                            "detail": f"Without it, {dep['repeaters_degraded']} repeater(s) would lose their 'up' status (liveness Δ {dep['liveness_delta']:+.1f} pts). "
                                      f"A second observer near those repeaters would remove this blind spot.", "nodes": []})
                out[-1].update(
                    title_fr=f"Observateur dont dépend le plus le réseau · {dep['name']}",
                    detail_fr=f"Sans lui, {pl(dep['repeaters_degraded'], '{n} répéteur perdrait', '{n} répéteurs perdraient')} le statut « En service ». Variation du score de disponibilité de {c1(dep['liveness_delta'], '+')} points.",
                    title_nl=f"Observer waar het netwerk het meest op steunt · {dep['name']}",
                    detail_nl=f"Zonder hem {pl(dep['repeaters_degraded'], 'zou {n} repeater', 'zouden {n} repeaters')} de status ‘actief’ verliezen. De bereikbaarheidsscore verandert met {c1(dep['liveness_delta'], '+')} punten.",
                )
        mute = sorted((o for o in observers if o["silent"] and o["region"] and o["last_seen_h"] <= OBSERVER_NEWS_H), key=lambda o: o["last_seen_h"])
        if mute:
            out.append({"kind": "observers_silent", "n": len(mute), "severity": "warning", "title": f"{len(mute)} observer(s) stopped sending packets",
                        "detail": "; ".join(f"{o['name']} (silent {o['last_seen_h']:.1f} h, usually {o['usual_rate_h']:.0f} receptions/h)" for o in mute[:5]) +
                                  ". What only they heard is now unseen: a repeater near them can look quiet without having changed.",
                        "nodes": [o["id"] for o in mute]})
            out[-1].update(
                title_fr=pl(len(mute), "{n} observateur n’envoie plus de paquets", "{n} observateurs n’envoient plus de paquets"),
                detail_fr=" · ".join(f"{o['name']} (silence de {c1(o['last_seen_h'])} h, {o['usual_rate_h']:.0f} réceptions/h d’habitude)" for o in mute[:5]) +
                          ". Ce qu’eux seuls entendaient n’est plus vu : un répéteur proche peut sembler silencieux sans avoir changé.",
                title_nl=pl(len(mute), "{n} observer stuurt geen pakketten meer", "{n} observers sturen geen pakketten meer"),
                detail_nl=" · ".join(f"{o['name']} ({c1(o['last_seen_h'])} u stil, gewoonlijk {o['usual_rate_h']:.0f} ontvangsten/u)" for o in mute[:5]) +
                          ". Wat alleen zij hoorden, zien we niet meer: een repeater in de buurt kan stil lijken zonder dat er iets veranderd is.",
            )
        weak_areas = sorted((a for a, v in traffic["areas"].items() if v["low"]), key=lambda a: traffic["areas"][a]["ratio"])
        if weak_areas:
            told = [(REGIONS[a], traffic["areas"][a]) for a in weak_areas]
            r, v = told[0]
            out.append({"kind": "area_traffic_low", "n": len(told), "severity": "warning", "areas": weak_areas,
                        "title": f"Traffic in {r['en']} is at {v['ratio'] * 100:.0f}% of its usual level",
                        "detail": "; ".join(f"{r['en']}: {v['relays']:.0f} relays over {traffic['recent_hours']} hours vs {v['expected']:.0f} "
                                            "at the same hours of the previous days" for r, v in told) + ".", "nodes": []})
            out[-1].update(
                title_fr=f"Trafic à {v['ratio'] * 100:.0f} % de son niveau habituel · {r['fr']}",
                title_nl=f"Verkeer op {v['ratio'] * 100:.0f}% van het gewone niveau · {r['nl']}",
                detail_fr=" · ".join(f"{r['fr']} : {v['relays']:.0f} relais en {traffic['recent_hours']} h, contre {v['expected']:.0f} "
                                     "aux mêmes heures les jours précédents" for r, v in told) + ".",
                detail_nl=" · ".join(f"{r['nl']}: {v['relays']:.0f} doorgestuurde pakketten in {traffic['recent_hours']} u, tegenover {v['expected']:.0f} "
                                     "op dezelfde uren van de vorige dagen" for r, v in told) + ".",
            )
        fl = traffic.get("flow_ratio")
        if fl is not None and fl < 0.6:
            out.append({"kind": "traffic_low", "n": round(fl * 100), "severity": "warning", "title": f"Regional relaying at {fl * 100:.0f}% of baseline",
                        "detail": f"{traffic['last3h_region_relays']:.0f} relays over {traffic['recent_hours']} complete hours vs {traffic['baseline3h']:.0f} expected ({traffic['baseline_kind']}).", "nodes": []})
            out[-1].update(
                title_fr=f"Relais régionaux à {fl * 100:.0f} % du niveau de référence",
                detail_fr=f"{traffic['last3h_region_relays']:.0f} relais en {traffic['recent_hours']} h complètes, contre {traffic['baseline3h']:.0f} attendus.",
                title_nl=f"Regionaal doorsturen op {fl * 100:.0f}% van het gebruikelijke niveau",
                detail_nl=f"{traffic['last3h_region_relays']:.0f} doorgestuurde pakketten in {traffic['recent_hours']} volledige uren, tegenover {traffic['baseline3h']:.0f} verwacht.",
            )
        rank = {"critical": 0, "warning": 1, "info": 2, "good": 3}
        out.sort(key=lambda x: rank[x["severity"]])
        return out


    def radio_insights(self, out, radio, plan):
        m = radio["model"]
        pl, c1 = SUM._plural, _fr1
        if m.get("ok") and radio.get("naive_exponent") is not None:
            ci = m.get("exponent_ci") or [None, None]
            out.append({"kind": "radio_exponent", "severity": "info", "title": f"Distance slope: path-loss exponent {m['path_loss_exponent']:.1f} once censoring is modelled "
                                                     f"(naive fit {radio['naive_exponent']:.1f})",
                        "detail": f"Saturated SNR readings were replaced by RSSI minus each receiver's noise floor, "
                                  f"{m['failures']:,} failed receptions over {m['attempts']:,} counted attempts and {m['n_never_decoded']} pairs "
                                  f"that never decoded entered the fit. 90% interval {ci[0]}–{ci[1]}; shadowing σ {m['tau']:.1f} dB, "
                                  f"packet-to-packet fading σ {m['omega']:.1f} dB, decoding stops near {radio['decode_threshold']:.1f} dB SNR. "
                                  f"See the Radio model tab.", "nodes": []})
            out[-1].update(
                title_fr=f"Exposant d’atténuation de {c1(m['path_loss_exponent'])} après prise en compte des mesures censurées",
                detail_fr=f"Le modèle brut donne {c1(radio['naive_exponent'])}. Le modèle censuré considère {m['failures']} échecs sur {m['attempts']} tentatives et {m['n_never_decoded']} paires jamais décodées. Intervalle à 90 % de {str(ci[0]).replace('.', ',')} à {str(ci[1]).replace('.', ',')}.",
                title_nl=f"Dempingsexponent van {c1(m['path_loss_exponent'])} zodra gecensureerde metingen meetellen",
                detail_nl=f"Het ruwe model geeft {c1(radio['naive_exponent'])}. Het gecensureerde model telt {m['failures']} mislukkingen op {m['attempts']} pogingen en {m['n_never_decoded']} nooit gedecodeerde paren mee. Interval van 90%: {str(ci[0]).replace('.', ',')} tot {str(ci[1]).replace('.', ',')}.",
            )
        deaf = sorted([r for r in radio["receivers"] if r["noise_basis"] == "rssi" and (r["desense_db"] or 0) >= 10 and r["n"] >= 200],
                      key=lambda r: -r["desense_db"])
        if deaf:
            out.append({"kind": "noisy_observers", "n": len(deaf), "severity": "info", "title": f"{len(deaf)} observer(s) listening through ≥10 dB of local noise",
                        "detail": "; ".join(f"{r['name']} (noise {r['noise_dbm']:.0f} dBm, +{r['desense_db']:.0f} dB over thermal)" for r in deaf[:5]) +
                                  f". Thermal floor for {self.bw:g} kHz is {radio['thermal_dbm']:.0f} dBm. Noise from a computer, power supply or "
                                  f"nearby transmitter costs range dB for dB; a filter, another spot or a feed-line choke usually helps. "
                                  f"RSSI calibration varies by a few dB between boards.", "nodes": []})
            out[-1].update(
                title_fr=pl(len(deaf), "{n} observateur avec un bruit local supérieur d’au moins 10 dB au plancher thermique",
                            "{n} observateurs avec un bruit local supérieur d’au moins 10 dB au plancher thermique"),
                detail_fr=" · ".join(f"{r['name']} ({r['noise_dbm']:.0f} dBm, +{r['desense_db']:.0f} dB)" for r in deaf[:5]) + ". L’étalonnage du RSSI varie selon le matériel.",
                title_nl=pl(len(deaf), "{n} observer met lokale ruis van minstens 10 dB boven de thermische ruisvloer",
                            "{n} observers met lokale ruis van minstens 10 dB boven de thermische ruisvloer"),
                detail_nl=" · ".join(f"{r['name']} ({r['noise_dbm']:.0f} dBm, +{r['desense_db']:.0f} dB)" for r in deaf[:5]) + ". De kalibratie van de RSSI verschilt per toestel.",
            )
        if radio["off_band"]:
            out.append({"kind": "off_band", "n": len(radio['off_band']), "severity": "info", "title": f"{len(radio['off_band'])} observer(s) tuned to another band or preset",
                        "detail": "; ".join(f"{o['name']} ({o['radio']})" for o in radio["off_band"][:4]) +
                                  ". Kept out of the radio model; their paths come from a different network.", "nodes": []})
            out[-1].update(
                title_fr=pl(len(radio["off_band"]), "{n} observateur déclare un autre profil radio", "{n} observateurs déclarent un autre profil radio"),
                detail_fr=" · ".join(f"{o['name']} ({o['radio']})" for o in radio['off_band'][:4]) + ". Le filtrage utilise en priorité le profil déclaré par chaque réception.",
                title_nl=pl(len(radio["off_band"]), "{n} observer meldt een ander radioprofiel", "{n} observers melden een ander radioprofiel"),
                detail_nl=" · ".join(f"{o['name']} ({o['radio']})" for o in radio['off_band'][:4]) + ". Ze blijven buiten het radiomodel: hun paden komen van een ander netwerk.",
            )
        if plan.get("ok"):
            g = plan.get("greedy") or []
            if g:
                s0 = g[0]
                near = s0.get("near") or {}
                parts = []
                if s0["exposed_fixed"]:
                    parts.append(f"takes {s0['exposed_fixed']} repeater(s) off a single point of failure")
                if s0["joined_main"]:
                    parts.append(f"joins {s0['joined_main']} to the main mesh")
                if s0["second_neighbour"]:
                    parts.append(f"gives {s0['second_neighbour']} a second neighbour")
                parts.append(f"adds ~{s0['coverage_km2']:.0f} km² of expected handheld coverage")
                out.append({"kind": "best_site", "severity": "good", "title": f"Best spot for a new repeater: {near.get('km', '?')} km {near.get('dir', '')} of {near.get('name') or '?'}",
                            "detail": f"At {s0['lat']:.4f}, {s0['lon']:.4f} a repeater of average quality would link to {s0['n_links']} live node(s) and "
                                      + ", ".join(parts) + ". See the Planner tab for the predicted links and assumptions.",
                            "nodes": [x[0] for x in s0["links"][:6]]})
                out[-1].update(
                    title_fr=f"Site le mieux classé pour un répéteur · à {str(near.get('km', '?')).replace('.', ',')} km de {near.get('name') or '?'}",
                    detail_fr=f"À {s0['lat']:.4f}, {s0['lon']:.4f}, un nouveau répéteur pourrait relier {pl(s0['n_links'], '{n} nœud', '{n} nœuds')} et ajouter environ {s0['coverage_km2']:.0f} km² de couverture portative. Voir la planification pour le détail.",
                    title_nl=f"Best gerangschikte plek voor een repeater · op {str(near.get('km', '?')).replace('.', ',')} km van {near.get('name') or '?'}",
                    detail_nl=f"Op {s0['lat']:.4f}, {s0['lon']:.4f} zou een nieuwe repeater {pl(s0['n_links'], '{n} knooppunt', '{n} knooppunten')} kunnen verbinden en ongeveer {s0['coverage_km2']:.0f} km² dekking voor handtoestellen toevoegen. Zie de Planner voor de details.",
                )
            ups = [u for u in plan.get("upgrades", []) if u["score"] > 0]
            if ups:
                u = ups[0]
                out.append({"kind": "best_upgrade", "severity": "info", "title": f"Most useful upgrade: {u['name']} (+{plan['assumptions']['upgrade_db']:g} dB)",
                            "detail": f"Better antenna, cable or height there would add {len(u['new_links'])} predicted link(s)"
                                      + (f", take {u['exposed_fixed']} repeater(s) off a single point of failure" if u["exposed_fixed"] else "")
                                      + f" and ~{u['coverage_km2']:.0f} km² of handheld coverage.", "nodes": [u["pk"]] + [x[0] for x in u["new_links"][:5]]})
                out[-1].update(
                    title_fr=f"Répéteur le mieux classé pour une amélioration · {u['name']}",
                    detail_fr=f"Un gain de {plan['assumptions']['upgrade_db']:g} dB ajouterait {pl(len(u['new_links']), '{n} liaison', '{n} liaisons')} et environ {u['coverage_km2']:.0f} km² de couverture portative.",
                    title_nl=f"Best gerangschikte repeater voor een verbetering · {u['name']}",
                    detail_nl=f"Een winst van {plan['assumptions']['upgrade_db']:g} dB zou {pl(len(u['new_links']), '{n} verbinding', '{n} verbindingen')} en ongeveer {u['coverage_km2']:.0f} km² dekking voor handtoestellen toevoegen.",
                )
        rank = {"critical": 0, "warning": 1, "info": 2, "good": 3}
        out.sort(key=lambda x: rank[x["severity"]])
        return out


FAN_EDGES = [1, 2, 3, 5, 10, 20, 50, 100, 200]
FAN_LABELS = ["1", "2", "3–4", "5–9", "10–19", "20–49", "50–99", "100–199", "200+"]


def _fan_bin(n: int) -> int:
    for i in range(len(FAN_EDGES) - 1, -1, -1):
        if n >= FAN_EDGES[i]:
            return i
    return 0


def _r(v, nd=1):
    return None if v is None else round(v, nd)


def _fr1(x, sign=""):
    """One decimal with a French decimal comma (sign="+" keeps the sign of positive values)."""
    return f"{x:{sign}.1f}".replace(".", ",")


def _ago_h(h):
    if h is None:
        return "?"
    if h < 1:
        return f"{h * 60:.0f} min"
    if h < 48:
        return f"{h:.0f} h"
    return f"{h / 24:.0f} d"


def rebuild_link_memory(store: Store, cfg: dict, days: int, now: float | None = None) -> dict:
    """Recount the link memory from the stored packets of the last ``days`` days, one day at a
    time (oldest first, each with a 24 h window), as if every run had happened."""
    now = time.time() if now is None else now
    store.clear_link_memory()
    store.set_cursor("analysis:memory", "0.0")
    store.conn.commit()
    days_out = []
    for k in range(days, 0, -1):
        end = now - (k - 1) * 86400.0
        an = Analyzer(store, {**cfg, "window_hours": 24.0}, now=end)
        an.load()
        jobs = {h: an._tree_jobs(p) for h, p in an.packets.items()}
        an.resolver_base = Resolver(an.nodes)
        prior, p_unk, role_w = an._resolver_learn(jobs)
        day = [h for h, p in an.packets.items() if end - 86400.0 < (p["first_seen"] or 0.0) <= end]
        counts = an._count_links(Resolver(an.nodes, prior, p_unk, role_w), jobs, day)
        store.add_link_evidence({key: tuple(v) for key, v in counts.items()}, end, MEMORY_HALF_LIFE_S)
        store.set_cursor("analysis:memory", repr(max((an.packets[h]["first_seen"] or 0.0 for h in day), default=end)))
        store.put_state("resolver", an.persist_out["resolver"])
        store.conn.commit()
        days_out.append({"until": round(end), "packets": len(day), "links": len(counts)})
    links = store.decayed_links(now, MEMORY_HALF_LIFE_S)
    return {"days": days_out, "pairs": len(links), "weight": round(sum(w for w, _u in links.values()), 1)}


def backfill_link_history(store: Store, cfg: dict, days: int | None = None, now: float | None = None, log=None) -> list[dict]:
    """Replay the 24 h blocks before the oldest day of the link history (or before ``now``) while
    the store holds observations for them, as if every run had kept its day: load, hop
    resolution, evidence and the radio links of each block, oldest last. Returns one line per day."""
    now = time.time() if now is None else now
    ends = store.link_day_ends()
    first = store.conn.execute("SELECT min(ts) FROM observations").fetchone()[0]
    if first is None:
        return []
    end = ends[0] - 86400.0 if ends else now
    out = []
    while end > first + 6 * 3600 and (days is None or len(out) < days):
        t = time.time()
        an = Analyzer(store, {**cfg, "window_hours": 24.0}, now=end)
        an.load()
        an.resolve_all()
        an.evidence()
        R = an.radio_links()
        store.put_link_day(end, [LR.compact_link(L) for L in R["links"]])
        store.conn.commit()
        line = {"day_end": round(end), "links": len(R["links"]), "heard": sum(1 for L in R["links"] if L["y"] or L["rc"]),
                "seconds": round(time.time() - t, 1)}
        out.append(line)
        if log:
            log(line)
        end -= 86400.0
    return out


def without_gone(an, report: dict) -> dict:
    """The report to publish, without the relays in ``an.gone``; the packets and the availability files
    of ``an`` lose them too. Only what is published: call it after persist(), the store keeps
    everything and a repeater heard again comes back with its history."""
    an.history_file = PV.redact(getattr(an, "history_file", None) or {"nodes": {}}, an.gone)
    if getattr(an, "packets_file", None):
        an.packets_file = PV.redact_packets(an.packets_file, an.gone)
    return PV.redact(report, an.gone)


def backfill_sure_hours(store: Store, radio: dict) -> int:
    """Once, for a store older than the hourly 'sure': count it for every tracked hour the observations
    still cover, from the flood paths (a direct path also lists the relays still to come). Without
    it a repeater already dead at the upgrade has no sure relay to miss. ``radio``: the profile of the
    configuration, for receptions the analysis leaves out are left out here. Returns the hours written."""
    c = store.conn
    if c.execute("SELECT 1 FROM hourly WHERE metric='sure' LIMIT 1").fetchone():
        return 0
    first, last = c.execute("SELECT min(hour), max(hour) FROM hourly WHERE metric='events'").fetchone()
    oldest = c.execute("SELECT min(ts) FROM observations").fetchone()[0]
    if first is None or oldest is None:
        return 0
    first = max(first, math.ceil(oldest / 3600))
    owner = defaultdict(list)
    for pk, adv_type in c.execute("SELECT pubkey, adv_type FROM nodes").fetchall():
        if adv_type not in (1, 4):
            for size in (4, 6):
                owner[pk[:size]].append(pk)
    owner = {prefix: pks[0] for prefix, pks in owner.items() if len(pks) == 1}
    presets = {oid: parse_radio(text) for oid, text in c.execute("SELECT id, radio FROM observers").fetchall()}
    profile = (radio["bw_khz"], radio["sf"], radio["cr"])
    bands = Counter(round(p[0], 1) for p in presets.values() if p and p[1:] == profile)
    mhz = bands.most_common(1)[0][0] if bands else None
    off = lambda p: bool(p and (p[1:] != profile or mhz is not None and abs(p[0] - mhz) > 0.1))
    hours, seen = Counter(), set()
    for h in range(first, last + 1, 24):
        # the relays of a packet heard on both sides of midnight count once
        before, seen = seen, set()
        for key, ts, path, observer, direction, text in c.execute(
                "SELECT o.hash, o.ts, o.path, o.observer, o.direction, o.radio FROM observations o JOIN packets p ON p.hash = o.hash WHERE o.ts >= ? AND o.ts < ? "
                "AND o.hash_size BETWEEN 2 AND 3 AND o.path <> '' AND p.route_type IN (0, 1) ORDER BY o.ts",
                (h * 3600, min(h + 24, last + 1) * 3600)):
            if direction == "tx" or off(parse_radio(text) or presets.get(observer)):
                continue
            for hop in set(path.lower().split(",")):
                pk = owner.get(hop)
                if pk and pk != observer and (pk, key) not in seen:
                    seen.add((pk, key))
                    if (pk, key) not in before:
                        hours[int(ts // 3600), pk] += 1
    known = Counter(pk for _hour, pk in hours)
    for pk, ts in c.execute("SELECT pubkey, first_seen FROM adverts WHERE first_seen >= ?", (first * 3600,)).fetchall():
        if known[pk] >= HIST_MIN_ACTIVE:         # as persist() does
            hours[int(ts // 3600), pk] += 1
    tracked = [(hour, pk, "sure", float(hours[hour, pk])) for hour, pk in
               c.execute("SELECT hour, scope FROM hourly WHERE metric='events' AND hour >= ?", (first,)).fetchall()]
    c.executemany("INSERT INTO hourly VALUES (?,?,?,?)", tracked)
    c.commit()
    return len(tracked)


def persist(store: Store, analyzer: Analyzer, report: dict):
    """Save the run, per-node history and hourly aggregates (baselines for later runs)."""
    c = store.conn
    run_id = database.inserted_id(c, "INSERT INTO runs(ts, score, pillars_json, summary_json) VALUES (?,?,?,?)",
                    (report["meta"]["generated"], report["score"]["value"],
                     json.dumps(report["score"]["pillars"]),
                     json.dumps({"counts": report["meta"]["counts"], "ci": report["score"]["ci"],
                                 "score_method": report["score"].get("method"), "liveness": HI.RULES,
                                 **({"now": now["value"], "now_method": now["method"]} if (now := report["score"].get("now")) else {}),
                                 **({"areas": {code: a["value"] for code, a in areas.items()}}
                                    if (areas := report.get("areas")) else {})})))
    c.executemany("""INSERT INTO node_history VALUES (?,?,?,?,?,?,?,?)
                     ON CONFLICT(run_id, pubkey) DO UPDATE SET p_alive=excluded.p_alive,
                       relays_1h=excluded.relays_1h, relays_24h=excluded.relays_24h, tx_index=excluded.tx_index,
                       status=excluded.status, importance=excluded.importance""",
                  [(run_id, n["pk"], n["p_alive"], n["relays_1h"], n["relays_24h"],
                    n["tx_index"], n["status"], n["importance"]) for n in report["nodes"] if n["region"]])
    # hourly aggregates for complete hours inside the window
    t = report["traffic"]
    cur_hour = int(analyzer.data_now // 3600)
    hourly = []
    for i, h in enumerate(t["hours"]):
        hr = h // 3600
        if hr >= cur_hour or h < analyzer.t0 or not t["series"]["network_packets"][i]:
            continue
        for metric, scope, key in (
            ("network_packets", "network", "packets"), ("region_packets", "region", "region_packets"),
            ("region_relays", "region", "region_relays_utc"), ("region_airtime_s", "region", "region_airtime_s"),
        ):
            hourly.append((hr, scope, key, t["series"][metric][i]))
    per_node, sure = analyzer.stored_hours or analyzer.window_hours(), analyzer.sure_hours()
    # the own packets of an identified repeater are signs of life too; they never make one identified
    life = analyzer.life_hours()
    sure.update({pk: life[pk] for pk in life.keys() & analyzer.identified})
    # an hour without a single reception is a hole of the collector, not a silence of the repeaters
    collected = [hr for hr, scope, _key, _v in hourly if scope == "network"]
    for pk in analyzer.region_relays:
        for hr in collected:
            hourly.append((hr, pk, "events", per_node[pk].get(hr, 0.0)))
            hourly.append((hr, pk, "sure", float(sure[pk].get(hr, 0))))
    c.executemany("INSERT INTO hourly VALUES (?,?,?,?) ON CONFLICT(hour, scope, metric) "
                  "DO UPDATE SET value=excluded.value", hourly)
    # learned model state (warm starts): the analysis computes it, only this function writes it
    for name, value in analyzer.persist_out.items():
        if name == "link_day":
            store.put_link_day(*value)
        else:
            store.put_state(name, value)
    links = getattr(analyzer, "persist_out_links", None)
    if links is not None:
        store.add_link_evidence(links["counts"], analyzer.now, MEMORY_HALF_LIFE_S)
        store.set_cursor("analysis:memory", repr(float(links["cursor"])))
    c.commit()
    # Re-analysing unchanged data stores a new run at the same snapshot time.
    # Limit the chart to distinct timestamps, retaining the latest run for each.
    hist = c.execute("""
        SELECT ts, score, pillars_json, summary_json
        FROM runs
        WHERE id IN (SELECT MAX(id) FROM runs GROUP BY ts ORDER BY ts DESC LIMIT 400)
        ORDER BY ts DESC
    """).fetchall()
    report["score"]["history"] = series = []
    for r in reversed(hist):
        summary = json.loads(r[3] or "{}")
        series.append({"ts": r[0], "score": r[1], "pillars": {p["key"]: p["value"] for p in json.loads(r[2] or "[]")},
                       "method": summary.get("score_method", "legacy-signal"),
                       **({"now": summary["now"]} if summary.get("now_method") == H.NOW_METHOD else {}),
                       **({"areas": summary["areas"]} if summary.get("areas") else {})})
    earlier = [r for r in series[:-1] if r["ts"] < series[-1]["ts"] and r["method"] == series[-1]["method"]]
    report["score"]["prev"] = next((r["score"] for r in reversed(earlier) if r["score"] is not None), None)
    # a drop of an area's score below its usual level (health.alarm): the alerts read it
    for code, area in report.get("areas", {}).items():
        area["alert"] = H.alarm([(r["ts"], r.get("areas", {}).get(code)) for r in earlier],
                                area["value"], area.get("ci_sampling") or area["ci"], series[-1]["ts"])
    return run_id
