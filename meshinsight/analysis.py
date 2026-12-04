"""Packet-level analysis pipeline: store -> evidence -> metrics -> report dict."""
from __future__ import annotations

import bisect
import json
import math
import random
import re
import statistics
import time
from collections import Counter, defaultdict

from . import __version__
from . import clock as CK
from . import graph as G
from . import signal as S
from .decoder import ADV_TYPES, PAYLOAD_NAMES, PT_ADVERT, PT_CONTROL, PT_TRACE
from .geo import SNR_FLOOR, haversine_km, lora_airtime_ms
from .resolve import NodeInfo, Resolver
from .store import Store, text_to_path

STANDALONE_BRU = re.compile(r"(?<![A-Z0-9])BRU(?![A-Z0-9])")
CONF_CERTAIN = 0.6        # posterior needed to call a hop "this node"
EDGE_MIN_W = 2.0          # expected packets for a link to count in topology
FAILURES_PER_DAY = 1 / 30.0  # prior outage rate of a repeater: a failure must have happened *during* the silence,
                             # so P(down) grows with its wall-clock length instead of being a flat 3 % at every run
SETTLE_S = 300.0          # late observations keep arriving: judge silences up to 5 min before data end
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
    def __init__(self, store: Store, cfg: dict, now: float | None = None):
        self.store = store
        self.cfg = cfg
        self.now = now or time.time()
        self.W = float(cfg.get("window_hours", 24.0))
        self.t0 = self.now - self.W * 3600
        r = cfg["radio"]
        self.sf, self.bw, self.cr = int(r["sf"]), float(r["bw_khz"]), int(r["cr"])
        self.floor = SNR_FLOOR.get(self.sf, -10.0)
        self._toa_cache: dict[int, float] = {}

    def toa(self, nbytes: int) -> float:
        v = self._toa_cache.get(nbytes)
        if v is None:
            v = self._toa_cache[nbytes] = lora_airtime_ms(nbytes, self.sf, self.bw, self.cr) / 1000.0
        return v

    # ------------------------------------------------------------------ load
    def load(self):
        c = self.store.conn
        self.nodes: dict[str, NodeInfo] = {}
        self.node_meta: dict[str, dict] = {}
        for row in c.execute("SELECT * FROM nodes"):
            d = dict(row)
            self.nodes[d["pubkey"]] = NodeInfo(d["pubkey"], d["name"], d["adv_type"], d["lat"], d["lon"])
            self.node_meta[d["pubkey"]] = d
        self.observers: dict[str, dict] = {}
        for row in c.execute("SELECT * FROM observers"):
            d = dict(row)
            nd = self.nodes.get(d["id"])
            if nd and nd.loc:
                d["lat"], d["lon"] = nd.lat, nd.lon   # prefer the location signed in its own advert
            self.observers[d["id"]] = d
        # observers that are also nodes but unknown to the directory: add them (they are repeaters/rooms)
        for oid, o in self.observers.items():
            if oid not in self.nodes and len(oid) == 64:
                self.nodes[oid] = NodeInfo(oid, o.get("name"), None, o.get("lat"), o.get("lon"))
                self.node_meta[oid] = {"pubkey": oid, "name": o.get("name"), "source": "observer"}
        reg = self.cfg["region"]
        self.region_center = (reg["lat"], reg["lon"])
        self.region_radius = float(reg["radius_km"])
        self.region_nodes = {pk for pk, n in self.nodes.items() if self._in_region(n.name, n.loc)}
        self.region_relays = {pk for pk in self.region_nodes if self.nodes[pk].adv_type in (2, 3, None)}
        self.region_observers = {oid for oid, o in self.observers.items()
                                 if self._in_region(o.get("name"), (o["lat"], o["lon"]) if o.get("lat") is not None else None)}
        rows = c.execute(
            """SELECT o.hash, o.observer, o.ts, o.snr, o.rssi, o.path, o.hops, o.hash_size,
                      p.route_type, p.payload_type, p.payload_len, p.transport, p.origin, p.fields_json, p.first_seen
               FROM observations o JOIN packets p ON p.hash = o.hash
               WHERE o.ts >= ? AND o.ts <= ? ORDER BY o.ts""", (self.t0, self.now + 300)).fetchall()
        self.packets: dict[str, dict] = {}
        for r in rows:
            p = self.packets.get(r["hash"])
            if p is None:
                p = self.packets[r["hash"]] = {
                    "hash": r["hash"], "route": r["route_type"], "type": r["payload_type"],
                    "payload_len": r["payload_len"], "transport": r["transport"], "origin": r["origin"],
                    "fields": json.loads(r["fields_json"] or "{}"), "first_seen": r["first_seen"], "obs": [],
                }
            p["obs"].append((r["observer"], r["ts"], r["snr"], r["rssi"], text_to_path(r["path"])))
        self.n_obs = len(rows)

    def _in_region(self, name: str | None, loc) -> bool:
        nm = (name or "").upper().strip()
        reg = self.cfg["region"]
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

    def dist(self, a: str | None, b: str | None):
        la, lb = self.loc_of(a), self.loc_of(b)
        if not la or not lb:
            return None
        return haversine_km(la[0], la[1], lb[0], lb[1])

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
            return ("chain", list(range(-1, len(hops) - 1)), list(hops), {}, None, None, None)
        if p["route"] in (0, 1):
            index: dict[tuple, int] = {}
            parents, hexes, anchors = [], [], defaultdict(list)
            for (obs, ts, snr, rssi, path) in p["obs"]:
                for k in range(1, len(path) + 1):
                    key = tuple(path[:k])
                    if key not in index:
                        index[key] = len(hexes)
                        parents.append(index[key[:-1]] if k > 1 else -1)
                        hexes.append(path[k - 1])
                if path:
                    loc = self.loc_of(obs)
                    if loc:
                        anchors[index[tuple(path)]].append(loc)
            return ("tree", parents, hexes, anchors, self.loc_of(origin), origin, index)
        longest = max((o[4] for o in p["obs"]), key=len, default=[])
        anchors = defaultdict(list)
        for (obs, ts, snr, rssi, path) in p["obs"]:
            k = len(longest) - len(path)
            if k >= 1 and longest[k:] == path:
                loc = self.loc_of(obs)
                if loc:
                    anchors[k - 1].append(loc)
        return ("chain", list(range(-1, len(longest) - 1)), list(longest), anchors, None, None, None)

    def resolve_all(self):
        self.resolver = Resolver(self.nodes)
        jobs = {h: self._tree_jobs(p) for h, p in self.packets.items()}
        # pass 1: geography only -> learn confident links
        edge_counts: dict[tuple[str, str], float] = defaultdict(float)
        ambiguous = set()
        for h, (kind, parents, hexes, anchors, root, ex, index) in jobs.items():
            if not hexes:
                continue
            res = self.resolver.resolve_tree(parents, hexes, anchors, root, ex)
            if any(r[2] != 1 for r in res):
                ambiguous.add(h)
            for i, par in enumerate(parents):
                if par >= 0:
                    (u, cu, _), (v, cv, _) = res[par], res[i]
                    if u and v and cu * cv >= 0.8:
                        edge_counts[(u, v)] += 1.0
            self.packets[h]["res"] = res
        # pass 2: geography + learned link prior, only where something was ambiguous
        self.resolver.set_edge_prior(dict(edge_counts))
        for h in ambiguous:
            kind, parents, hexes, anchors, root, ex, index = jobs[h]
            self.packets[h]["res"] = self.resolver.resolve_tree(parents, hexes, anchors, root, ex)
        for h, (kind, parents, hexes, anchors, root, ex, index) in jobs.items():
            p = self.packets[h]
            res = p.pop("res", [])
            if kind == "tree":
                p["res_tree"] = {key: res[i] for key, i in index.items()}
            else:
                p["res_chain"] = res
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
        self.own_tx: dict[str, list[tuple[float, set]]] = defaultdict(list)  # node -> (ts, observers) of own packets
        obs_first: dict[str, dict[str, float]] = defaultdict(dict)          # observer -> packet -> first ts
        self.airtime: dict[str, list[tuple[float, float]]] = defaultdict(list)  # node -> (ts, seconds)
        self.edges: dict[tuple[str, str], dict] = {}
        self.links = S.LinkSamples()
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
                    self.discover_links += 1
            ptype, route = p["type"], p["route"]
            first_ts = min(o[1] for o in p["obs"])
            touched_region = origin in region if origin else False
            region_relays: set[str] = set()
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
                hops = fields.get("trace_hops") or []
                snrs = fields.get("hop_snr") or []
                res = p.get("res_chain", [])
                for i in range(min(len(snrs), len(res))):
                    pk, cf, _ = res[i]
                    if pk and cf >= CONF_CERTAIN:
                        self._relay(pk, p["hash"], first_ts, cf, None)
                        if pk in region:
                            touched_region = True
                            region_relays.add(pk)
                    if i >= 1:
                        u, cu, _ = res[i - 1]
                        if u and pk and cu >= CONF_CERTAIN and cf >= CONF_CERTAIN:
                            self.links.add(u, pk, snrs[i], "trace", self.dist(u, pk))
                            self._edge(u, pk, cu * cf, p["hash"], first_ts)
                hop_counts.append(len(snrs))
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
                    tree = p["res_tree"]
                    res = [tree[tuple(path[:k + 1])] for k in range(len(path))]
                    prev, prev_c = origin, 1.0 if origin else 0.0
                    for k, (pk, cf, _) in enumerate(res):
                        if pk:
                            self._relay(pk, p["hash"], ts, cf, obs)
                            if pk in region and cf >= 0.5:
                                touched_region = True
                                region_relays.add(pk)
                        transmitters.setdefault(tuple(path[:k + 1]), (pk, cf, k + 1))
                        if prev and pk and prev_c * cf >= 0.5:
                            self._edge(prev, pk, prev_c * cf, p["hash"], ts)
                        prev, prev_c = pk, cf
                    transmitters.setdefault((), (origin, 1.0 if origin else 0.0, 0))
                    last, lc, _ = res[-1]
                    if last and lc >= 0.7 and snr is not None and last != obs:
                        self.links.add(last, obs, snr, "obs", self.dist(last, obs))
                        if obs in self.nodes:
                            self._edge(last, obs, lc, p["hash"], ts)
            else:  # direct routes: path shrinks as each hop removes itself
                longest = max((o[4] for o in p["obs"]), key=len, default=[])
                res = p.get("res_chain", [])
                for i in range(len(res) - 1):
                    (u, cu, _), (v, cv, _) = res[i], res[i + 1]
                    if u and v and cu * cv >= 0.5:
                        self._edge(u, v, cu * cv, p["hash"], first_ts, direct=True)
                for (obs, ts, snr, rssi, path) in p["obs"]:
                    hop_counts.append(len(path))
                    k = len(longest) - len(path)
                    if obs in region:
                        touched_region = True
                    if k >= 1 and longest[k:] == path:
                        for j in range(k):
                            pk, cf, _ = res[j]
                            if pk:
                                self._relay(pk, p["hash"], ts, cf, obs)
                                if pk in region and cf >= 0.5:
                                    touched_region = True
                                    region_relays.add(pk)
                        tx, tcf, _ = res[k - 1]
                        transmitters.setdefault(tuple(path) + ("#d",), (tx, tcf, len(path)))
                        if tx and tcf >= 0.7 and snr is not None and tx != obs:
                            self.links.add(tx, obs, snr, "obs", self.dist(tx, obs))
                    elif k == 0 and not path and origin and snr is not None:
                        self.links.add(origin, obs, snr, "obs", self.dist(origin, obs))
                        transmitters.setdefault(("#o",), (origin, 1.0, 0))
            # airtime per distinct transmission
            fan = 0
            for key, (tx, cf, nh) in transmitters.items():
                fan += 1
                nbytes = 2 + (4 if p["transport"] else 0) + nh * self._hash_size_of(p, key) + p["payload_len"]
                if ptype == PT_TRACE:
                    nbytes = 2 + nh + p["payload_len"]
                if tx and cf >= CONF_CERTAIN:
                    self.airtime[tx].append((first_ts, self.toa(nbytes)))
            self.pkt_stats.append({
                "hash": p["hash"], "ts": first_ts, "type": ptype, "route": route,
                "hops": max(hop_counts) if hop_counts else 0, "region": touched_region,
                "region_relays": len(region_relays), "fanout": fan, "n_obs": len(p["obs"]),
                "hash_size": self._hash_size_of(p, None), "origin_region": bool(origin and origin in region),
                "observers": {o[0] for o in p["obs"]}, "transport": p["transport"],
            })

        self.obs_clock = {o: sorted(d.values()) for o, d in obs_first.items()}
        self.data_now = max((t for ts in self.obs_clock.values() for t in ts[-1:]), default=self.now)

    def _obs_count(self, o: str, t_from: float, t_to: float | None = None) -> int:
        ts = self.obs_clock.get(o)
        if not ts:
            return 0
        hi = len(ts) if t_to is None else bisect.bisect_right(ts, t_to)
        return hi - bisect.bisect_right(ts, t_from)

    def _hash_size_of(self, p, key):
        for o in p["obs"]:
            if o[4]:
                return max(1, len(o[4][0]) // 2)
        return 1

    def _relay(self, pk, h, ts, cf, obs):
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

    def liveness(self, exclude_observer: str | None = None, nodes=None) -> dict[str, dict]:
        """P(alive) from the silence since the last evidence, measured in *observer exposure*
        rather than wall-clock time: a silence only counts against a node if the observers that
        normally capture its traffic kept capturing packets meanwhile. An observer outage (or the
        collector lagging) therefore never looks like a repeater outage."""
        out = {}
        nodes = self.region_relays if nodes is None else nodes
        for pk in nodes:
            evs = list(self.relay_events.get(pk, {}).values()) + [[t, 1.0, o] for (t, o) in self.own_tx.get(pk, ())]
            times, n = [], 0.0
            share: dict[str, float] = defaultdict(float)
            for (ts, cf, obss) in evs:
                if exclude_observer and obss and obss <= {exclude_observer}:
                    continue
                if cf >= CONF_CERTAIN:
                    times.append(ts)
                n += cf
                kept = [o for o in obss if o != exclude_observer]
                for o in kept:
                    share[o] += cf / len(kept)
            meta = self.node_meta.get(pk, {})
            last_adv = meta.get("last_advert")
            last = max(times) if times else None
            tot = sum(share.values())
            if last is not None and tot > 0:
                w = {o: v / tot for o, v in share.items()}
                expo = lambda a, b=None: sum(wi * self._obs_count(o, a, b) for o, wi in w.items())
                horizon = self.data_now - SETTLE_S
                x = expo(last, horizon) if last < horizon else 0.0   # exposure since the last evidence
                ts_sorted = sorted(set(times))
                gaps = [expo(self.t0, ts_sorted[0])] + [expo(a_, b_) for a_, b_ in zip(ts_sorted, ts_sorted[1:])]
                gaps = [g for g in gaps if g > 0]
                if len(gaps) >= 4:
                    # length-biased residual life of the node's own (bursty) inter-evidence process:
                    # P(silence already >= x | alive) = sum(max(g - x, 0)) / sum(g), with a smooth tail
                    mean_g, max_g = sum(gaps) / len(gaps), max(gaps)
                    p_quiet = (sum(max(g - x, 0.0) for g in gaps) + mean_g * math.exp(-x / max(max_g, mean_g))) / (sum(gaps) + mean_g)
                    expected = x / mean_g if mean_g > 0 else None
                else:
                    X = expo(self.t0)
                    rate = n / X if X > 0 else 0.0
                    expected = rate * x
                    n_eff = max(1.0, min(n, 10.0))
                    p_quiet = (1.0 + expected / n_eff) ** (-n_eff)
                q = self._p_failed(self.data_now - last)
                p = (1 - q) * p_quiet / ((1 - q) * p_quiet + q)
                if self.data_now - last < MIN_SILENCE_S:
                    p = max(p, 0.9)
                basis = "packets"
            elif last is not None:
                expected, p, basis = None, 0.8, "packets"
            else:
                expected = None
                adv_age = (self.data_now - last_adv) / 3600.0 if last_adv else None
                if adv_age is not None and adv_age <= 50:
                    p, basis = 0.6, "advert-only"
                elif adv_age is not None and adv_age <= 72:
                    p, basis = 0.3, "advert-only"
                else:
                    p, basis = 0.05, "none"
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
            gap = max(0.0, (self.data_now - last) / 3600.0) if last is not None else None
            out[pk] = {
                "p_alive": p, "status": status, "basis": basis, "last": last, "gap_h": gap,
                "rate_h": n / self.W, "events": n, "observers": len(share),
                "expected_missing": expected,
            }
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
        for (u, v), e in self.edges.items():
            if e["w"] >= EDGE_MIN_W and u in wide and v in wide:
                adj[u].add(v)
                adj[v].add(u)
        adj = dict(adj)
        bc = G.betweenness(adj) if adj else {}
        core = G.core_number(adj) if adj else {}
        # resilience is judged on live region repeaters (+ their live neighbours as transit)
        live_adj = {u: {v for v in vs if (v in alive or v not in self.region_relays)} for u, vs in adj.items()
                    if u in alive or u not in self.region_relays}
        aps, bridges = G.articulation_points(live_adj) if live_adj else (set(), set())
        impact = G.isolation_impact(live_adj, aps, focus=alive) if live_adj else {}
        comps = G.components(live_adj) if live_adj else []
        main = comps[0] if comps else set()
        region_alive = alive & self.region_relays
        in_main = len(region_alive & main)
        deg2 = sum(1 for pk in region_alive if len([v for v in live_adj.get(pk, ()) if v in alive or v not in self.region_relays]) >= 2)
        exposed = set()
        for a, cut in impact.items():
            exposed |= set(cut) & region_alive
        return {
            "adj": adj, "betweenness": bc, "core": core, "aps": aps, "bridges": bridges,
            "impact": impact, "main_share": in_main / len(region_alive) if region_alive else 0.0,
            "deg2_share": deg2 / len(region_alive) if region_alive else 0.0,
            "exposed_share": len(exposed) / len(region_alive) if region_alive else 0.0,
            "exposed": exposed, "n_region_alive": len(region_alive), "wide": wide,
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

    @staticmethod
    def _wmedian(vals: list[tuple[float, float]]):
        if not vals:
            return None
        vals = sorted(vals)
        half = sum(w for _, w in vals) / 2.0
        acc = 0.0
        for v, w in vals:
            acc += w
            if acc >= half:
                return v
        return vals[-1][0]

    def rf_score(self, margins: dict[str, float], importance: dict[str, float]):
        m = self._wmedian([(v, importance.get(pk, 0.2)) for pk, v in margins.items()])
        return None if m is None else 100.0 * _clip((m - 3.0) / 12.0)

    # ------------------------------------------------------------------- run
    def run(self) -> dict:
        t_start = time.time()
        self.load()
        self.resolve_all()
        self.evidence()
        live = self.liveness()
        topo = self.topology(live)
        model, links = self.signal_model()
        report = self.build_report(live, topo, model, links)
        report["meta"]["compute_s"] = round(time.time() - t_start, 2)
        return report

    # --------------------------------------------------------------- report
    def build_report(self, live, topo, model, links) -> dict:
        now = self.data_now
        cfg = self.cfg
        region = self.region_nodes
        weights = cfg["weights"]
        h1 = now - 3600
        # ---------------- per-node metrics
        bc = topo["betweenness"]
        bc_max = max((bc.get(pk, 0) for pk in self.region_relays), default=0) or 1.0
        relays24 = {pk: sum(cf for (_t, cf, _o) in self.relay_events.get(pk, {}).values()) for pk in self.region_relays}
        r_max = max(relays24.values(), default=0) or 1.0
        importance = {}
        for pk in self.region_relays:
            cut = len(topo["impact"].get(pk, []))
            importance[pk] = 0.2 + 0.4 * bc.get(pk, 0) / bc_max + 0.3 * math.sqrt(relays24[pk] / r_max) + 0.1 * min(cut, 5) / 5
        meas = {(lk["tx"], lk["rx"]): lk for lk in links}
        self.clock_state = self.clock_assess()
        nodes_out = []
        spark_hours = 24
        for pk in sorted(self.region_relays | (topo["wide"] & set(self.nodes))):
            n = self.nodes.get(pk)
            meta = self.node_meta.get(pk, {})
            in_reg = pk in self.region_relays
            lv = live.get(pk) or (self.liveness(nodes={pk})[pk])
            evs = self.relay_events.get(pk, {})
            r1 = sum(cf for (t, cf, _o) in evs.values() if t >= h1)
            r24 = sum(cf for (_t, cf, _o) in evs.values())
            spark = [0.0] * spark_hours
            for (t, cf, _o) in evs.values():
                k = int((now - t) // 3600)
                if 0 <= k < spark_hours:
                    spark[spark_hours - 1 - k] += cf
            at = self.airtime.get(pk, [])
            air1 = sum(s for (t, s) in at if t >= h1)
            air24 = sum(s for (_t, s) in at)
            neigh = []
            for v in topo["adj"].get(pk, ()):
                e = self.edges[(pk, v) if pk < v else (v, pk)]
                d = self.dist(pk, v)
                m_out, m_in = meas.get((pk, v)), meas.get((v, pk))
                neigh.append({
                    "pk": v, "w": round(e["w"], 1), "d": round(d, 1) if d is not None else None,
                    "snr_out": round(m_out["median"], 1) if m_out else None,
                    "snr_in": round(m_in["median"], 1) if m_in else None,
                    "pred_out": _r(S.predict(model, pk, v, d)), "pred_in": _r(S.predict(model, v, pk, d)),
                })
            neigh.sort(key=lambda x: -x["w"])
            ck = self.clock_state.get(pk)
            naive_x, bias_w = [], []
            for (tx_, rx_), xs in self.links.samples.items():
                if tx_ == pk and "obs" in self.links.kinds[(tx_, rx_)]:
                    naive_x.extend(xs)
                    if model.get("ok"):
                        bias_w.append((model["rx"].get(rx_, 0.0), len(xs)))
            obs_bias = (sum(b * n_ for b, n_ in bias_w) / sum(n_ for _, n_ in bias_w)) if bias_w else None
            ref_m = (min(S.predict(model, pk, None, self.REF_KM), 15.0) - self.floor) if model.get("ok") and model["tx_n"].get(pk) else None
            nodes_out.append({
                "pk": pk, "name": (n.name if n else None) or pk[:8], "type": ADV_TYPES.get(n.adv_type if n else None, "?"),
                "lat": n.lat if n else None, "lon": n.lon if n else None, "region": in_reg,
                "id_source": meta.get("source"), "status": lv["status"], "p_alive": round(lv["p_alive"], 3),
                "basis": lv["basis"], "gap_h": _r(lv["gap_h"], 2), "rate_h": _r(lv["rate_h"], 2),
                "relays_1h": round(r1, 1), "relays_24h": round(r24, 1), "observers": lv["observers"],
                "own_tx_24h": len(self.own_tx.get(pk, [])),
                "last_advert_h": _r((now - meta["last_advert"]) / 3600, 1) if meta.get("last_advert") else None,
                "adverts_seen": meta.get("advert_count"),
                "clock": ({"category": ck["category"], "offset_s": round(ck["offset_s"]), "last_offset_s": round(ck["last_offset_s"]),
                           "reboots": ck["reboots"], "drift_s_day": _r(ck["drift_s_per_day"], 1),
                           "uptime_h": _r(ck["uptime_s"] / 3600, 2) if ck["uptime_s"] is not None else None,
                           "good_before": round(ck["last_good"]["offset_s"]) if ck["last_good"] else None} if ck else None),
                "sig_bad": meta.get("sig_bad") or 0,
                "tx_index": _r(model.get("tx", {}).get(pk) if model.get("ok") else None, 2),
                "tx_se": _r(model.get("tx_se", {}).get(pk) if model.get("ok") else None, 2),
                "tx_links": model.get("tx_n", {}).get(pk, 0) if model.get("ok") else 0,
                "rx_index": _r(model.get("rx", {}).get(pk) if model.get("ok") else None, 2),
                "rx_links": model.get("rx_n", {}).get(pk, 0) if model.get("ok") else 0,
                "naive_snr": _r(_median(naive_x), 1), "naive_n": len(naive_x), "observer_bias": _r(obs_bias, 2),
                "ref_margin": _r(ref_m, 2),
                "expected_missing": _r(lv.get("expected_missing"), 2),
                "betweenness": round(bc.get(pk, 0.0), 4), "core": topo["core"].get(pk, 0),
                "degree": len(topo["adj"].get(pk, ())), "articulation": pk in topo["aps"],
                "cuts_off": [x for x in topo["impact"].get(pk, [])][:20],
                "importance": round(importance.get(pk, 0.0), 3),
                "airtime_1h_s": round(air1, 2), "airtime_24h_s": round(air24, 1),
                "duty_1h": round(air1 / 3600.0, 4), "duty_24h": round(air24 / (self.W * 3600.0), 4),
                "neighbors": neigh[:25], "spark": [round(x, 1) for x in spark],
            })
        # ---------------- collisions among relay-capable nodes near the region
        collisions = self.collisions()
        # ---------------- traffic
        traffic = self.traffic()
        # ---------------- clock
        clock = self.clock()
        # ---------------- observers & robustness
        obs_report, loo = self.observer_analysis(live, topo, model, importance)
        # ---------------- pillars
        pillars = self.pillars(live, topo, model, traffic, importance, nodes_out)
        total_w = sum(weights.values())
        score = sum(p["value"] * weights[p["key"]] for p in pillars if p["value"] is not None) / total_w
        lo = sum((p["ci"][0] if p.get("ci") else p["value"]) * weights[p["key"]] for p in pillars) / total_w
        hi = sum((p["ci"][1] if p.get("ci") else p["value"]) * weights[p["key"]] for p in pillars) / total_w
        signal = self.signal_report(model, links, loo)
        insights = self.insights(nodes_out, topo, collisions, clock, traffic, signal, obs_report, pillars)
        edges_out = []
        for u, vs in topo["adj"].items():
            for v in vs:
                if u < v:
                    e = self.edges[(u, v)]
                    d = self.dist(u, v)
                    mu_, mv_ = meas.get((u, v)), meas.get((v, u))
                    pr = [x for x in (S.predict(model, u, v, d), S.predict(model, v, u, d)) if x is not None]
                    edges_out.append({
                        "a": u, "b": v, "w": round(e["w"], 1), "d": _r(d, 1),
                        "snr_ab": _r(mu_["median"] if mu_ else None, 1), "snr_ba": _r(mv_["median"] if mv_ else None, 1),
                        "pred_min": _r(min(pr) if pr else None, 1), "bridge": tuple(sorted((u, v))) in topo["bridges"],
                        "last_h": round((now - e["last"]) / 3600, 1),
                    })
        q = dict(self.resolution_quality)
        ing = self.store.conn.execute(
            "SELECT source, SUM(packets), SUM(observations), SUM(decode_errors), SUM(hash_mismatch) FROM ingest_stats GROUP BY source").fetchall()
        sources = [{"source": r[0], "packets": r[1], "observations": r[2], "decode_errors": r[3], "hash_mismatch": r[4]} for r in ing]
        id_src = Counter(self.node_meta.get(pk, {}).get("source", "?").split(":")[0] for pk in self.region_relays)
        return {
            "meta": {
                "generated": now, "window_h": self.W, "version": __version__,
                "region": {"name": cfg["region"]["name"], "lat": self.region_center[0], "lon": self.region_center[1],
                           "radius_km": self.region_radius},
                "radio": {"sf": self.sf, "bw_khz": self.bw, "cr": self.cr, "snr_floor": self.floor},
                "counts": {
                    "packets": len(self.packets), "observations": self.n_obs,
                    "observers": len({o for p in self.packets.values() for (o, *_r2) in p["obs"]}),
                    "region_observers": len(self.region_observers), "nodes_known": len(self.nodes),
                    "region_relays": len(self.region_relays),
                    "region_relays_identity": dict(id_src),
                },
                "sources": sources, "node_link_template": cfg.get("node_link_template"),
                "weights": weights,
            },
            "score": {"value": round(score, 1), "ci": [round(lo, 1), round(hi, 1)], "pillars": pillars},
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
            "clock": clock,
            "quality": q,
        }

    # ------------------------------------------------------------ collisions
    def collisions(self):
        center, R = self.region_center, self.region_radius
        near = []
        for pk, n in self.nodes.items():
            if n.adv_type in (1, 4):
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
                        d = self.dist(a, b)
                        pairs.append({"bytes": s, "prefix": pref, "a": a, "b": b, "d": _r(d, 1),
                                      "risk": "high" if (d is not None and d < 15) or d is None else ("medium" if d < 35 else "low")})
        pairs.sort(key=lambda x: (-x["bytes"], x["d"] if x["d"] is not None else -1))
        region_list = [pk for pk in near if pk in self.region_relays]
        n1 = sum(1 for pk in region_list if len(groups[1][pk[:2]]) > 1)
        n2 = sum(1 for pk in region_list if len(groups[2][pk[:4]]) > 1)
        return {"pairs": pairs[:200], "region_relays_sharing_1byte": n1, "region_relays_sharing_2byte": n2,
                "region_relays": len(region_list), "nearby_relay_capable": len(near)}

    # --------------------------------------------------------------- traffic
    def traffic(self):
        now = self.data_now
        H = int(math.ceil(self.W))
        bins = lambda: [0.0] * H
        series = {"network_packets": bins(), "region_packets": bins(), "region_relays": bins(),
                  "region_airtime_s": bins(), "region_floods": bins()}
        type_mix, route_mix, hops_hist, hs_mix, fan_hist = Counter(), Counter(), Counter(), Counter(), Counter()
        relayed_once = total_floods = 0
        for ps in self.pkt_stats:
            k = H - 1 - int((now - ps["ts"]) // 3600)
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
        for pk in self.region_relays:
            for (t, s) in self.airtime.get(pk, ()):
                k = H - 1 - int((now - t) // 3600)
                if 0 <= k < H:
                    series["region_airtime_s"][k] += s
        hours = [int((now // 3600 - (H - 1 - i)) * 3600) for i in range(H)]
        # baseline from stored hourly history (same hour of day, previous days)
        base = self._baseline(hours, "region_relays")
        last3 = sum(series["region_relays"][-4:-1]) if H >= 4 else sum(series["region_relays"])
        base3 = sum(b for b in base[-4:-1] if b is not None) if base and all(b is not None for b in base[-4:-1]) else None
        if base3 is None:
            full = [x for x in series["region_relays"][:-1] if x > 0]
            base3 = (statistics.fmean(full) * 3) if full else None
            base_kind = "window-mean"
        else:
            base_kind = "same-hours-previous-days"
        ratio = (last3 / base3) if base3 else None
        hop_vals = [h for h, c in hops_hist.items() for _ in range(c)]
        return {
            "hours": hours, "series": {k: [round(x, 2) for x in v] for k, v in series.items()},
            "baseline_region_relays": base, "baseline_kind": base_kind,
            "last3h_region_relays": round(last3, 1), "baseline3h": _r(base3, 1), "flow_ratio": _r(ratio, 3),
            "type_mix": dict(type_mix.most_common()), "route_mix": dict(route_mix),
            "hops_hist": {str(k): v for k, v in sorted(hops_hist.items())},
            "hash_size_mix": {str(k): v for k, v in sorted(hs_mix.items())},
            "fanout_hist": {FAN_LABELS[k]: fan_hist.get(k, 0) for k in range(len(FAN_LABELS))},
            "median_fanout": _median([ps["fanout"] for ps in self.pkt_stats if ps["region"] and ps["route"] in (0, 1) and ps["type"] != PT_CONTROL]),
            "median_hops": _median(hop_vals), "p90_hops": _pct(hop_vals, 0.9),
            "relayed_share": relayed_once / total_floods if total_floods else None,
            "region_floods": total_floods,
        }

    def _baseline(self, hours, metric):
        rows = self.store.conn.execute(
            "SELECT hour, value FROM hourly WHERE scope='region' AND metric=? AND hour >= ?",
            (metric, int(hours[0] // 3600) - 28 * 24)).fetchall()
        by_hod = defaultdict(list)
        cur = {int(h // 3600) for h in hours}
        for h, v in rows:
            if h not in cur:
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
            adverts[h] = [pk, seen, claimed, []]
        for h, o, ts, hops in c.execute(
                "SELECT o.hash, o.observer, o.ts, o.hops FROM observations o JOIN adverts a ON a.hash = o.hash "
                "WHERE a.first_seen >= ? AND a.first_seen <= ?", (since, until)):
            if h in adverts:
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
        per = defaultdict(lambda: {"obs": 0, "packets": set(), "region_ev": 0, "unique_region_ev": 0, "snr": []})
        for p in self.packets.values():
            for (o, ts, snr, rssi, path) in p["obs"]:
                d = per[o]
                d["obs"] += 1
                d["packets"].add(p["hash"])
                if snr is not None:
                    d["snr"].append(snr)
        pkt_obs = Counter()
        for p in self.packets.values():
            for o in {x[0] for x in p["obs"]}:
                pkt_obs[o] += 0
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
        base_rf = self.rf_score(self.ref_margins(model), importance)
        base_rf_db = self._wmedian([(v, importance.get(k, 0.2)) for k, v in self.ref_margins(model).items()])
        naive_by_obs = self._naive_samples()
        naive_base = _median([x for xs in naive_by_obs.values() for x in xs])
        ranked = sorted(per.items(), key=lambda kv: -kv[1]["region_ev"])
        loo = []
        for oid, d in ranked[:12]:
            if d["region_ev"] == 0:
                continue
            lv2 = self.liveness(exclude_observer=oid)
            s_live = self._liveness_pillar(lv2, importance)[0]
            m2, _ = self.signal_model(exclude_rx=oid)
            s_rf = self.rf_score(self.ref_margins(m2), importance) if m2.get("ok") else None
            naive2 = _median([x for o, xs in naive_by_obs.items() if o != oid for x in xs])
            degraded = sum(1 for pk in self.region_relays if live[pk]["status"] == "up" and lv2[pk]["status"] != "up")
            loo.append({
                "observer": oid, "name": self.observers.get(oid, {}).get("name"),
                "liveness_delta": _r(s_live - base_live, 2), "rf_delta": _r((s_rf - base_rf) if (s_rf is not None and base_rf is not None) else None, 2),
                "naive_snr_delta": _r((naive2 - naive_base) if (naive2 is not None and naive_base is not None) else None, 2),
                "rf_delta_db": _r((self._wmedian([(v, importance.get(k, 0.2)) for k, v in self.ref_margins(m2).items()]) - base_rf_db)
                                  if (m2.get("ok") and base_rf_db is not None and self.ref_margins(m2)) else None, 2),
                "repeaters_degraded": degraded,
            })
        out = []
        for oid, d in ranked:
            o = self.observers.get(oid, {})
            out.append({
                "id": oid, "name": o.get("name") or oid[:8], "iata": o.get("iata"), "lat": o.get("lat"), "lon": o.get("lon"),
                "region": oid in self.region_observers, "observations": d["obs"], "packets": len(d["packets"]),
                "unique_packets": uniq.get(oid, 0), "region_evidence": d["region_ev"],
                "unique_region_evidence": d["unique_region_ev"],
                "median_snr": _r(_median(d["snr"]), 1), "rx_index": _r(model.get("rx", {}).get(oid) if model.get("ok") else None, 2),
                "rx_se": _r(model.get("rx_se", {}).get(oid) if model.get("ok") else None, 2),
                "noise_floor": o.get("noise_floor"),
                "last_seen_h": _r((self.now - o["last_seen"]) / 3600, 2) if o.get("last_seen") else None,
                "firmware": o.get("firmware"), "model": o.get("model"),
            })
        return out, {"items": loo, "naive_median_snr": _r(naive_base, 2), "naive_score": _r(self._naive_score(naive_base), 2),
                     "base_rf": _r(base_rf, 2), "base_liveness": _r(base_live, 2)}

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

    def pillars(self, live, topo, model, traffic, importance, nodes_out):
        rng = random.Random(42)
        w = self.cfg["weights"]
        # Liveness
        s_live, keys = self._liveness_pillar(live, importance)
        boots = []
        for _ in range(300):
            idx = [rng.randrange(len(keys)) for _ in keys] if keys else []
            boots.append(self._liveness_pillar(live, importance, idx)[0] if keys else 0.0)
        ci_live = [_pct(boots, 0.05), _pct(boots, 0.95)] if boots else None
        retired = sum(1 for pk in self.region_relays if live[pk]["basis"] == "none")
        st = Counter(live[pk]["status"] for pk in keys)
        # Resilience
        s_res = 100.0 * (0.4 * topo["deg2_share"] + 0.3 * (1 - topo["exposed_share"]) + 0.3 * topo["main_share"])
        # RF (debiased)
        refm = self.ref_margins(model)
        s_rf = self.rf_score(refm, importance)
        ci_rf = None
        if refm:
            items = list(refm.items())
            bs = []
            for _ in range(300):
                smp = [items[rng.randrange(len(items))] for _ in items]
                bs.append(100.0 * _clip(((self._wmedian([(v, importance.get(k, 0.2)) for k, v in smp]) or 0) - 3.0) / 12.0))
            ci_rf = [_pct(bs, 0.05), _pct(bs, 0.95)]
        margins = list(refm.values())
        # Flow
        ratio = traffic["flow_ratio"]
        relayed = traffic["relayed_share"]
        s_flow = 100.0 * (0.7 * _clip((ratio or 0) / 0.8) + 0.3 * _clip((relayed or 0) / 0.9)) if ratio is not None else None
        # Congestion
        duties = sorted(n["duty_1h"] for n in nodes_out if n["region"] and n["status"] in ("up", "uncertain"))
        p90_dc = _pct(duties, 0.9) or 0.0
        med_hops = traffic["median_hops"] or 0
        limit = float(self.cfg.get("duty_cycle_limit", 0.10))
        s_cong = 100.0 * (0.6 * (1 - _clip((p90_dc - 0.02) / (limit - 0.02))) + 0.4 * (1 - _clip((med_hops - 4) / 8)))
        def P(key, name, val, ci, detail, inputs):
            return {"key": key, "name": name, "weight": w[key], "value": _r(val, 1), "ci": [_r(ci[0], 1), _r(ci[1], 1)] if ci and ci[0] is not None else None,
                    "detail": detail, "inputs": inputs}
        return [
            P("liveness", "Repeater liveness", s_live, ci_live,
              f"Importance-weighted P(alive) over {len(keys)} in-service repeaters ({st.get('up', 0)} up, {st.get('uncertain', 0)} uncertain, "
              f"{st.get('likely-down', 0) + st.get('down', 0)} likely down or down, {st.get('idle', 0)} advert-only); {retired} retired (no evidence ≥72 h) excluded.",
              {"in_service": len(keys), "status": dict(st), "retired": retired}),
            P("resilience", "Topology resilience", s_res, None,
              f"{topo['deg2_share'] * 100:.0f}% of live repeaters have ≥2 live neighbours; {topo['exposed_share'] * 100:.0f}% hang on a single cut vertex; "
              f"{topo['main_share'] * 100:.0f}% in the main component.",
              {"deg2_share": topo["deg2_share"], "exposed_share": topo["exposed_share"], "main_share": topo["main_share"]}),
            P("rf", "RF link margin (observer-debiased)", s_rf, ci_rf,
              (f"Importance-weighted median of the debiased margin at {self.REF_KM:.0f} km: "
               f"{(self._wmedian([(v, importance.get(k, 0.2)) for k, v in refm.items()]) or 0):.1f} dB over the SF{self.sf} floor ({self.floor:.1f} dB), "
               f"{len(margins)} repeaters with ≥1 measured link (ridge-shrunk toward typical). Receiver (observer) bias and distance are removed by the model.") if margins else "Not enough links.",
              {"repeaters": len(margins), "median_margin_db": _r(self._wmedian([(v, importance.get(k, 0.2)) for k, v in refm.items()]), 2)}),
            P("flow", "Traffic continuity", s_flow, None,
              (f"Last 3 h region relays = {traffic['last3h_region_relays']:.0f} vs baseline {traffic['baseline3h'] or 0:.0f} ({traffic['baseline_kind']}); "
               f"{(relayed or 0) * 100:.0f}% of region floods relayed at least once.") if ratio is not None else "Baseline not available yet.",
              {"ratio": ratio, "relayed_share": relayed}),
            P("congestion", "Airtime & congestion", s_cong, None,
              f"p90 repeater TX duty cycle (last hour, observed lower bound) {p90_dc * 100:.2f}% vs {limit * 100:.0f}% legal limit; median flood hops {med_hops}.",
              {"p90_duty": p90_dc, "median_hops": med_hops}),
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
                scatter.append([round(lk["d"], 2), round(lk["median"], 1), lk["n"], "trace" in lk["kinds"]])
        m = {k: model.get(k) for k in ("ok", "mu", "beta", "sigma", "r2", "n_links", "path_loss_exponent", "xbar", "reason")}
        m["ref_km"] = self.REF_KM
        m["discover_samples"] = getattr(self, "discover_links", 0)
        return {
            "model": {k: (_r(v, 3) if isinstance(v, float) else v) for k, v in m.items()},
            "links_by_kind": dict(kinds), "samples_by_kind": dict(samples_by_kind),
            "scatter": scatter[:3000], "loo": loo,
        }

    # --------------------------------------------------------------- insights
    def insights(self, nodes, topo, collisions, clock, traffic, signal, observers, pillars):
        out = []
        byk = {n["pk"]: n for n in nodes}
        reg = [n for n in nodes if n["region"]]
        imp_cut = _pct([n["importance"] for n in reg], 0.75) or 0
        down = [n for n in reg if n["status"] in ("down", "likely-down") and n["importance"] >= imp_cut and n["basis"] == "packets"]
        if down:
            out.append({"severity": "critical", "title": f"{len(down)} important repeater(s) probably down",
                        "detail": "; ".join(f"{n['name']} (P(alive)={n['p_alive']:.2f}, silent {n['gap_h']:.1f} h vs {n['rate_h']:.1f} relays/h usual)" for n in down[:5]),
                        "nodes": [n["pk"] for n in down]})
        unc = [n for n in reg if n["status"] == "uncertain" and n["importance"] >= imp_cut]
        if unc:
            out.append({"severity": "warning", "title": f"{len(unc)} key repeater(s) unusually quiet",
                        "detail": "; ".join(f"{n['name']} (silent {n['gap_h']:.1f} h, usual {n['rate_h']:.1f}/h)" for n in unc[:5]),
                        "nodes": [n["pk"] for n in unc]})
        cuts = list(self._spof(topo).items())
        if cuts:
            a, c = cuts[0]
            nm = lambda pk: (byk.get(pk) or {}).get("name") or (self.nodes.get(pk).name if pk in self.nodes else pk[:8]) or pk[:8]
            out.append({"severity": "warning", "title": f"{len(cuts)} single point(s) of failure in the relay graph",
                        "detail": f"Worst: if {nm(a)} fails, {len(c)} node(s) lose their only path to the main mesh ({', '.join(nm(x) for x in c[:6])}{'…' if len(c) > 6 else ''}).",
                        "nodes": [a] + list(c)})
        hs = traffic.get("hash_size_mix", {})
        tot = sum(hs.values())
        if tot and hs.get("1", 0) / tot > 0.3:
            hi = [p for p in collisions["pairs"] if p["bytes"] == 1 and p["risk"] == "high"]
            out.append({"severity": "warning", "title": f"{hs.get('1', 0) / tot * 100:.0f}% of regional floods still use 1-byte path hashes",
                        "detail": f"{collisions['region_relays_sharing_1byte']}/{collisions['region_relays']} regional repeaters share their 1-byte hash with another relay nearby "
                                  f"({len(hi)} pairs closer than 15 km). Ambiguous hops are resolved probabilistically here, but analyzers that match prefixes merge these nodes. "
                                  f"2- or 3-byte path hashes remove the ambiguity.", "nodes": []})
        two = [p for p in collisions["pairs"] if p["bytes"] == 2]
        if two:
            nm2 = lambda pk: (self.nodes.get(pk).name if pk in self.nodes else None) or pk[:8]
            out.append({"severity": "info", "title": f"{len(two)} pair(s) collide even on 2-byte hashes",
                        "detail": "; ".join(f"{nm2(p['a'])} / {nm2(p['b'])} share {p['prefix'].upper()} ({p['d']} km)" for p in two[:4]) +
                                  ". Only 3-byte path hashes separate them.", "nodes": [x for p in two[:4] for x in (p["a"], p["b"])]})
        ck = defaultdict(list)
        for r in clock["nodes"]:
            ck[r["category"]].append(r)
        def unset_label(r):
            up = "" if r["uptime_h"] is None else (", last advert sent right at boot" if r["uptime_h"] < 1 / 6
                                                    else f", up {_ago_h(r['uptime_h'])} at its last advert")
            return f"{r['name']} ({CK.fmt_offset(r['offset_s'])}{up})"

        if ck["unset"]:
            rs = ck["unset"]
            out.append({"severity": "info", "title": f"{len(rs)} regional repeater(s) running on a clock never set since boot",
                        "detail": "; ".join(unset_label(r) for r in rs[:6]) +
                                  ". Without a battery-backed RTC the clock restarts at a firmware date on every boot. After each reboot their adverts "
                                  "are dated earlier than the ones companions already stored, so these ignore them as replays, and time-based features break. "
                                  "Sync the clock from the companion app after each reboot, or fit an RTC/GPS.",
                        "nodes": [r["pk"] for r in rs]})
        if ck["wrong"]:
            rs = ck["wrong"]
            ahead = [r for r in rs if r["offset_s"] > 0]
            out.append({"severity": "info", "title": f"{len(rs)} regional repeater(s) with a clock off by more than an hour",
                        "detail": "; ".join(f"{r['name']} ({CK.fmt_offset(r['offset_s'])})" for r in rs[:6]) + "." +
                                  (f" A clock set in the future is sticky: once corrected, nodes that stored its future-dated advert ignore its "
                                   f"new adverts until real time catches up (up to {CK.fmt_offset(max(r['offset_s'] for r in ahead)).rsplit(' ', 1)[0]})."
                                   if ahead else ""),
                        "nodes": [r["pk"] for r in rs]})
        if ck["reset"]:
            rs = ck["reset"]
            out.append({"severity": "info", "title": f"{len(rs)} regional repeater(s) rebooted and lost the time",
                        "detail": "; ".join(f"{r['name']} (rebooted {_ago_h(r['last_reboot_h'])} ago, clock was {CK.fmt_offset(r['good_before'])} before)"
                                            for r in rs[:6]) +
                                  ". Not a broken clock: the advert sent at boot carries the firmware's default date. It is usually set again "
                                  "soon; the next advert will tell. Until then, companions that already know it ignore its adverts as replays.",
                        "nodes": [r["pk"] for r in rs]})
        flaky = sorted([r for r in clock["nodes"] if r["reboots"] >= 2], key=lambda r: -r["reboots"])
        if flaky:
            out.append({"severity": "warning", "title": f"{len(flaky)} regional repeater(s) rebooted several times this week",
                        "detail": "; ".join(f"{r['name']} ({r['reboots']}×)" for r in flaky[:6]) +
                                  ". Seen through clock resets in their signed adverts. Repeated reboots usually point to power "
                                  "(solar or battery brown-outs) or a crashing firmware.",
                        "nodes": [r["pk"] for r in flaky]})
        weak = [n for n in reg if n["tx_index"] is not None and n["tx_links"] >= 2 and n["tx_index"] <= -5
                and n["tx_index"] + 1.96 * (n["tx_se"] or 99) < 0]
        if weak:
            weak.sort(key=lambda n: n["tx_index"])
            out.append({"severity": "info", "title": f"{len(weak)} repeater(s) heard ≥5 dB below expectation",
                        "detail": "; ".join(f"{n['name']} ({n['tx_index']:+.1f} dB ±{n['tx_se']:.1f})" for n in weak[:5]) +
                                  ". Debiased for distance and for who is listening: look at antenna, cable, height or TX power.",
                        "nodes": [n["pk"] for n in weak]})
        strong = sorted([n for n in reg if n["tx_index"] is not None and n["tx_links"] >= 2 and n["tx_index"] >= 2
                         and n["tx_index"] - 1.96 * (n["tx_se"] or 99) > 0], key=lambda n: -n["tx_index"])[:4]
        if strong:
            out.append({"severity": "good", "title": "Best-heard repeaters once observer bias is removed",
                        "detail": "; ".join(f"{n['name']} ({n['tx_index']:+.1f} dB ±{1.96 * n['tx_se']:.1f})" for n in strong) +
                                  " above an average node at the same distance.", "nodes": [n["pk"] for n in strong]})
        hot = sorted([n for n in reg if n["duty_1h"] >= 0.05], key=lambda n: -n["duty_1h"])
        if hot:
            out.append({"severity": "warning", "title": f"{len(hot)} repeater(s) above 5% TX duty cycle",
                        "detail": "; ".join(f"{n['name']} {n['duty_1h'] * 100:.1f}%" for n in hot[:5]) + " (observed lower bound; legal limit 10%).",
                        "nodes": [n["pk"] for n in hot]})
        loo = signal.get("loo", {}).get("items", [])
        if loo:
            wn = max(loo, key=lambda x: abs(x["naive_snr_delta"] or 0))
            wo = max(loo, key=lambda x: abs(x["rf_delta_db"] or 0))
            out.append({"severity": "info", "title": "Signal metric sensitivity to single observers (leave-one-out)",
                        "detail": f"Removing one observer shifts the naive 'SNR at observers' median by up to {abs(wn['naive_snr_delta'] or 0):.1f} dB ({wn['name']}) "
                                  f"and the debiased per-repeater margin by up to {abs(wo['rf_delta_db'] or 0):.1f} dB ({wo['name']}). See the Signal tab.", "nodes": []})
            dep = max(loo, key=lambda x: x["repeaters_degraded"])
            if dep["repeaters_degraded"] > 0:
                out.append({"severity": "info", "title": f"Most relied-upon observer: {dep['name']}",
                            "detail": f"Without it, {dep['repeaters_degraded']} repeater(s) would lose their 'up' status (liveness Δ {dep['liveness_delta']:+.1f} pts). "
                                      f"A second observer near those repeaters would remove this blind spot.", "nodes": []})
        fl = traffic.get("flow_ratio")
        if fl is not None and fl < 0.6:
            out.append({"severity": "warning", "title": f"Regional relaying at {fl * 100:.0f}% of baseline",
                        "detail": f"{traffic['last3h_region_relays']:.0f} relays in the last 3 h vs {traffic['baseline3h']:.0f} expected ({traffic['baseline_kind']}).", "nodes": []})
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


def _ago_h(h):
    if h is None:
        return "?"
    if h < 1:
        return f"{h * 60:.0f} min"
    if h < 48:
        return f"{h:.0f} h"
    return f"{h / 24:.0f} d"


def persist(store: Store, analyzer: Analyzer, report: dict):
    """Save the run, per-node history and hourly aggregates (baselines for later runs)."""
    c = store.conn
    cur = c.execute("INSERT INTO runs(ts, score, pillars_json, summary_json) VALUES (?,?,?,?)",
                    (report["meta"]["generated"], report["score"]["value"],
                     json.dumps(report["score"]["pillars"]),
                     json.dumps({"counts": report["meta"]["counts"], "ci": report["score"]["ci"]})))
    run_id = cur.lastrowid
    for n in report["nodes"]:
        if n["region"]:
            c.execute("INSERT OR REPLACE INTO node_history VALUES (?,?,?,?,?,?,?,?)",
                      (run_id, n["pk"], n["p_alive"], n["relays_1h"], n["relays_24h"], n["tx_index"], n["status"], n["importance"]))
    # hourly aggregates for complete hours inside the window
    t = report["traffic"]
    cur_hour = int(analyzer.now // 3600)
    for i, h in enumerate(t["hours"]):
        hr = h // 3600
        if hr >= cur_hour or h < analyzer.t0 + 3600:
            continue
        for metric in ("network_packets", "region_packets", "region_relays", "region_airtime_s"):
            c.execute("INSERT OR REPLACE INTO hourly VALUES (?,?,?,?)", (hr, "region" if metric != "network_packets" else "network",
                                                                        metric if metric != "network_packets" else "packets", t["series"][metric][i]))
    per_node = defaultdict(lambda: defaultdict(float))
    for pk in analyzer.region_relays:
        for (ts, cf, _o) in analyzer.relay_events.get(pk, {}).values():
            per_node[pk][int(ts // 3600)] += cf
        for (ts, _o) in analyzer.own_tx.get(pk, ()):
            per_node[pk][int(ts // 3600)] += 1
    first_full = int(analyzer.t0 // 3600) + 1
    for pk in analyzer.region_relays:
        for hr in range(first_full, cur_hour):
            c.execute("INSERT OR REPLACE INTO hourly VALUES (?,?,?,?)", (hr, pk, "events", per_node[pk].get(hr, 0.0)))
    c.commit()
    hist = c.execute("SELECT ts, score, pillars_json FROM runs ORDER BY ts DESC LIMIT 400").fetchall()
    report["score"]["history"] = [
        {"ts": r[0], "score": r[1], "pillars": {p["key"]: p["value"] for p in json.loads(r[2] or "[]")}} for r in reversed(hist)
    ]
    prev = hist[1] if len(hist) > 1 else None
    report["score"]["prev"] = prev[1] if prev else None
    return run_id
