"""End-to-end scenarios on a synthetic mesh: the liveness model must catch a real
outage and must NOT turn an observer outage into repeater outages."""
import copy
import json
import math
import os
import random
import shutil
import tempfile
import unittest
from unittest import mock

from tests import nokey  # noqa: F401
from meshinsight.analysis import Analyzer, persist
from meshinsight import health, history, radio
from meshinsight.geo import haversine_km
from meshinsight.config import DEFAULT_CONFIG
from meshinsight.render import render
from meshinsight.store import Store

T_END = 1_800_000_000.0
LON = {"A": 4.30, "B": 4.34, "C": 4.38, "D": 4.42, "E": 4.46, "F": 4.50, "G": 4.54}
PK = {k: f"{p}{k * 0}" + (p * 31) for k, p in zip(LON, ["a1", "b2", "c3", "d4", "e5", "f6", "07"])}
OBS = {"O1": 4.29, "O2": 4.51, "O3": 4.385}
OBS_ID = {k: (str(i + 1) * 64)[:64] for i, k in enumerate(OBS)}


def flood(path_keys, rng):
    payload = bytes([0x11]) + rng.randbytes(2) + rng.randbytes(16)   # GRP_TXT: channel, mac, cipher
    hops = [PK[k][:2] for k in path_keys]
    return payload, hops


def raw(payload, hops):
    return (bytes([0x01 | (5 << 2), len(hops)]) + b"".join(bytes.fromhex(h) for h in hops) + payload).hex()


def make_store(path, dead_from=None, dead_node=None, obs_off_from=None, obs_off=None, seed=7):
    st = Store(path, verify_signatures=False)
    for k, lon in LON.items():
        st.seed_node(PK[k], f"BE-BRU-{k}", 2, 50.85, lon, T_END - 86400, "seed:test")
    for k, lon in OBS.items():
        st.upsert_observer({"id": OBS_ID[k], "name": k, "lat": 50.851, "lon": lon, "last_seen": T_END}, "test")
    rng = random.Random(seed)
    t = T_END - 26 * 3600
    while t < T_END:
        t += rng.expovariate(1 / 90.0)
        alive = lambda n: not (dead_node == n and dead_from is not None and t >= dead_from)
        hears = lambda o: not (obs_off == o and obs_off_from is not None and t >= obs_off_from)
        # westward-origin flood A -> F
        chain = []
        for n in "ABCDEF":
            if not alive(n):
                break
            chain.append(n)
        payload, _ = flood(chain, rng)
        obs = []
        if chain:
            obs.append(("O1", chain[:1]))
        if len(chain) >= 2:
            obs.append(("O1", chain[:2]))
        if len(chain) >= 3:
            obs.append(("O3", chain[:3]))
        if len(chain) == 6:
            obs.append(("O2", chain))
        for o, keys in obs:
            if hears(o):
                hops = [PK[k][:2] for k in keys]
                st.ingest(raw(payload, hops), OBS_ID[o], t + len(keys) * 0.8, rng.uniform(-5, 10), -100, "test", path=hops)
        # eastward-origin flood F -> A, G hangs off F and is only heard by O2
        chain = []
        for n in "FEDCBA":
            if not alive(n):
                break
            chain.append(n)
        payload, _ = flood(chain, rng)
        obs = [("O2", chain[:1]), ("O2", chain[:2])] if len(chain) >= 2 else [("O2", chain[:1])] if chain else []
        if len(chain) >= 3:
            obs.append(("O3", chain[:3]))
        if len(chain) == 6:
            obs.append(("O1", chain))
        if chain and alive("G"):
            obs.append(("O2", [chain[0], "G"]))
        for o, keys in obs:
            if hears(o) and keys:
                hops = [PK[k][:2] for k in keys]
                st.ingest(raw(payload, hops), OBS_ID[o], t + 30 + len(keys) * 0.8, rng.uniform(-5, 10), -100, "test", path=hops)
    st.commit()
    return st


def cfg():
    c = copy.deepcopy(DEFAULT_CONFIG)
    c["region"].update({"lat": 50.85, "lon": 4.42, "radius_km": 18.0})
    return c


class TestScenarios(unittest.TestCase):
    def run_case(self, **kw):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(lambda: [os.path.exists(p) and os.remove(p) for p in (path, path + "-wal", path + "-shm")])
        st = make_store(path, **kw)
        self.addCleanup(st.close)
        an = Analyzer(st, cfg(), now=T_END)
        rep = an.run()
        return st, an, rep, {n["name"][-1]: n for n in rep["nodes"] if n["name"].startswith("BE-BRU-")}

    def test_the_report_is_the_same_whoever_computes_its_stages(self):
        """The placement, radio, wardriving and planner stages on other machines, one of which loses its part."""
        from unittest.mock import patch
        from meshinsight import remote
        from meshinsight.compute import offload
        remote_side = {"plan-sites-v1": remote.run_plan_job, "analysis-stage-v1": remote.run_stage_job}
        sent, lose = [], []

        def worker(category, payload, **kw):
            sent.append(category)
            return None if len(sent) in lose else remote_side[category](payload)

        def report(where, **env):
            path = os.path.join(where, "m.db")
            st = make_store(path)
            self.addCleanup(st.close)
            with patch.dict(os.environ, env), patch.object(offload, "run", side_effect=worker), \
                    patch.object(offload, "takers", return_value=2), patch("sys.stderr"):
                an = Analyzer(st, {**cfg(), "terrain_file": os.path.join(os.path.dirname(health.__file__), "brussels-eudem.json")}, now=T_END)
                an.load = lambda load=an.load: (load(), setattr(an.terrain, "mhz", 869.618))     # as load() does once the band is known
                rep = an.run()
            for k in ("timings", "compute", "compute_s"):
                rep["meta"].pop(k)
            return an, json.loads(json.dumps(rep)), json.loads(json.dumps(an.history_file))
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        homes = [tempfile.mkdtemp(dir=folder) for _ in range(3)]
        _, *here = report(homes[0])
        self.assertEqual(sent, [])

        def check(an, topo, meanwhile):      # no field data here: only what this machine does while a worker checks it
            meanwhile()
            return {"ok": False, "reason": "not-configured"}
        with patch.object(Analyzer, "_wardrive_check", check):
            an, *shared = report(homes[1], MESHINSIGHT_STAGES_REMOTE="worker", MESHINSIGHT_PLANNER_REMOTE="worker")
        self.assertEqual(sent, ["analysis-stage-v1"] * 3 + ["plan-sites-v1"])      # two parts of the placement, the radio
        self.assertEqual((an.compute["stages"]["localization"]["parts"], an.compute["stages"]["localization"]["lost"]), (3, 0))
        self.assertEqual(here, shared)
        sent.clear()
        lose[:] = 2, 3                                  # a part of the placement, and the planner
        an, *patched = report(homes[2], MESHINSIGHT_STAGES_REMOTE="worker", MESHINSIGHT_PLANNER_REMOTE="worker")
        self.assertEqual(sent, ["analysis-stage-v1"] * 2 + ["plan-sites-v1"])      # the radio stayed
        self.assertEqual((an.compute["stages"]["localization"]["lost"], an.compute.get("planner")), (1, None))
        self.assertEqual(here, patched)

    def test_the_history_of_another_process_or_its_failure_changes_nothing(self):
        from concurrent.futures import Future
        _, an, rep, _ = self.run_case()
        self.assertIsNone(an.history_apart(an.live))                # SQLite: read in place
        here, args = an.history_file, an._history_args(an.live)
        with mock.patch.object(an.store, "schema", "mesh"), mock.patch("sys.stderr"), \
                mock.patch("meshinsight.analysis.ProcessPoolExecutor.submit", side_effect=BlockingIOError):
            self.assertIsNone(an.history_apart(an.live))            # no room for a process
        for outcome in (history.build(an.store.conn, *args[0], **args[1]), OSError("no connection left")):
            apart = Future()
            (apart.set_exception if isinstance(outcome, Exception) else apart.set_result)(outcome)
            with mock.patch("sys.stderr"):
                an.history_section(copy.deepcopy(rep), an.live, apart)
            self.assertEqual(an.history_file, here)

    def test_healthy(self):
        st, an, rep, n = self.run_case()
        for k in "ABCDEFG":
            self.assertEqual(n[k]["status"], "up", (k, n[k]))
        self.assertGreater(rep["quality"]["share_confident"], 0.95)

    def test_floods_give_relay_attempts_between_repeaters(self):
        _, an, _, _ = self.run_case()
        links = {(L["tx"], L["rx"]): L for L in an.radio["links"] if "relay" in L["kinds"]}
        ab, ac = links[PK["A"], PK["B"]], links[PK["A"], PK["C"]]
        self.assertGreater(ab["succ"], 100)
        self.assertEqual(ab["att"], ab["succ"])                 # B always relays A's copy
        self.assertEqual(ac["succ"], 0)                         # C never does: it waits for B's
        self.assertGreater(ac["att"], 100)
        self.assertNotIn((PK["E"], PK["F"]), links)             # known only through F's own relay

    def test_a_travelling_repeater_has_no_place_in_the_radio_model(self):
        path = os.path.join(tempfile.mkdtemp(), "m.db")
        self.addCleanup(shutil.rmtree, os.path.dirname(path))
        st = make_store(path)
        self.addCleanup(st.close)
        places = {"D": [(50.85, 4.42), (51.40, 4.42), (50.85, 4.42)],         # 60 km away and back
                  "E": [(51.40, 4.46), (50.85, 4.46)]}                        # moved once, to its final place
        for k, locs in places.items():
            for i, (lat, lon) in enumerate(locs):
                h, seen = f"{k}{i}", T_END - (5 - i) * 86400
                st.conn.execute("INSERT INTO adverts(hash, pubkey, first_seen, claimed_ts, sig_ok) VALUES (?,?,?,?,1)", (h, PK[k], seen, seen))
                st.conn.execute("INSERT INTO packets(hash, first_seen, raw_hex, fields_json) VALUES (?,?,'',?)",
                                (h, seen, json.dumps({"lat": lat, "lon": lon})))
        an = Analyzer(st, cfg(), now=T_END)
        rep = an.run()
        self.assertEqual({n["name"][-1]: n["position_status"] for n in rep["nodes"] if "position_status" in n}, {"D": "mobile"})
        self.assertFalse([L for L in an.radio["links"] if PK["D"] in (L["tx"], L["rx"]) and L["d"] is not None])
        self.assertNotIn(PK["D"], rep["planner"]["nodes"])
        self.assertIn(PK["E"], rep["planner"]["nodes"])
        node = next(n for n in rep["nodes"] if n["pk"] == PK["D"])
        self.assertIsNone(node["area"])
        self.assertEqual(node["status"], "up")
        an.nodes[PK["E"]].lat = 51.40                                         # every neighbour 60 km away
        an._distances.clear()
        an.DOUBTFUL_LINKS = 1
        self.assertEqual(an.position_status(an._topo).get(PK["E"]), "doubtful")

    def test_real_outage_is_detected(self):
        st, an, rep, n = self.run_case(dead_node="D", dead_from=T_END - 3 * 3600)
        self.assertIn(n["D"]["status"], ("down", "likely-down"), n["D"])
        self.assertLess(n["D"]["p_alive"], 0.2)
        for k in "ABC":
            self.assertEqual(n[k]["status"], "up", (k, n[k]))
        self.assertTrue(any("probably down" in i["title"] or "quiet" in i["title"] for i in rep["insights"]))

    def test_the_critical_finding_counts_declared_outages_only(self):
        _, an, rep, _ = self.run_case(dead_node="D", dead_from=T_END - 3 * 3600)
        found = {i["kind"]: i for i in rep["insights"]}
        self.assertNotIn("repeaters_down", found)                       # one analysis is not enough, as on every page
        self.assertIn(PK["D"], found["repeaters_quiet"]["nodes"])
        node = lambda pk, **kw: {"pk": pk, "name": pk, "region": True, "status": "down", "importance": 1.0, "measurable": True,
                                 "gap_h": 5.0, "rate_h": 2.0, "outage_start": T_END - 3600, **kw}
        down, quiet = an.outage_insights([node("told"), node("old", gap_h=55.4, rate_h=0.0), node("new", outage_start=None),
                                          node("rare", measurable=False), node("gone", status="retired")])
        self.assertEqual((down["nodes"], quiet["nodes"]), (["told", "old"], ["new"]))
        self.assertEqual(down["detail"], "told (silent 5.0 h, usual 2.0 relays/h); old (silent 55.4 h)")      # no pace of zero
        self.assertIn("old (silence de 55,4 h)", down["detail_fr"])

    def test_no_published_length_gives_a_companion_away(self):
        path = os.path.join(tempfile.mkdtemp(), "m.db")
        self.addCleanup(shutil.rmtree, os.path.dirname(path))
        st = make_store(path)
        self.addCleanup(st.close)
        phone = OBS_ID["O3"]                                            # a companion that feeds an observer
        st.seed_node(phone, "Phone", 1, 50.8537, 4.3862, T_END - 86400, "seed:test")
        an = Analyzer(st, cfg(), now=T_END)
        rep = an.run()
        exact = {round(an.dist(phone, pk), 2) for pk in an.nodes if pk != phone}
        at = {n["pk"]: (n["lat"], n["lon"]) for n in rep["nodes"]}
        self.assertEqual(at[phone], (50.85, 4.39))
        edges = [e for e in rep["edges"] if phone in (e["a"], e["b"])]
        self.assertTrue(edges)
        for e in edges:
            self.assertEqual(e["d"], round(haversine_km(*at[e["a"]], *at[e["b"]]), 1))
        lengths = {row[0] for section in ("signal", "radio") for row in rep[section]["scatter"]}
        self.assertTrue(lengths)
        self.assertFalse(lengths & exact)

    def test_observer_outage_is_not_a_repeater_outage(self):
        # O2 is the only observer that can hear G; it goes offline for the last 3 hours
        st, an, rep, n = self.run_case(obs_off="O2", obs_off_from=T_END - 3 * 3600)
        self.assertGreaterEqual(n["G"]["p_alive"], 0.5, n["G"])
        self.assertNotIn(n["G"]["status"], ("down", "likely-down"))
        self.assertGreater(n["G"]["gap_h"], 2.5)   # wall-clock thresholds would have flagged it

    def test_empty_window_has_no_composite_score_or_hourly_history(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        an = Analyzer(store, cfg(), now=T_END + 1800)
        rep = an.run()
        self.assertIsNone(rep["meta"]["last_reception"])
        self.assertIsNone(rep["score"]["value"])
        self.assertEqual(rep["score"]["ci"], [None, None])
        persist(store, an, rep)
        self.assertEqual(store.conn.execute("SELECT COUNT(*) FROM hourly").fetchone()[0], 0)

    def test_traffic_uses_utc_boundaries_and_skips_partial_hours(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        window = cfg()
        window["window_hours"] = 5
        now = T_END + 1800
        an = Analyzer(store, window, now=now)
        an.data_now = now
        an.pkt_stats = []
        for offset in (-3601, -3599, -1, 1, 1600):
            an.pkt_stats.append({"ts": T_END + offset, "region": True, "region_relays": 1,
                                 "type": 5, "route": 1, "hops": 1, "fanout": 1, "hash_size": 1})
        an.airtime = {}
        an.region_relays = set()
        traffic = an.traffic()
        self.assertEqual(traffic["hours"][-1], T_END)
        self.assertEqual(traffic["series"]["region_relays"][-3:], [1, 2, 2])
        self.assertEqual(traffic["last3h_region_relays"], 3)
        self.assertEqual(traffic["recent_hours"], 3)

    def test_continuity_separates_local_blackout_from_a_missing_feed(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        an = Analyzer(store, cfg(), now=T_END + 60)
        an.data_now, an.airtime, an.region_relays = an.now, {}, set()
        # Older and partial hours have plenty of local relays. In the last three
        # complete hours the only hops heard here were all outside the region.
        an.pkt_stats = [{"ts": T_END + h * 3600 + 1, "region": True,
                         "region_relays": 0 if -3 <= h < 0 else 4,
                         "type": 5, "route": 1, "hops": 4, "fanout": 1, "hash_size": 1}
                        for h in range(-23, 1)]
        t = an.traffic()
        self.assertEqual(t["relayed_share"], 1.0)   # whole-window diagnostic is unchanged
        self.assertEqual((t["recent_floods"], t["recent_relayed"], t["recent_relayed_share"]), (3, 0, 0.0))
        self.assertEqual(health.continuity(t["flow_ratio"], t["recent_relayed_share"]), 0)
        an.pkt_stats.pop(-2)
        t = an.traffic()
        self.assertEqual(t["missing_hours"], 1)
        self.assertIsNone(t["flow_ratio"])

    def test_listener_and_failed_external_repeater_cannot_join_two_islands(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        for i, key in enumerate("ABCD"):
            role = 1 if key == "C" else 2
            store.seed_node(PK[key], key, role, 50.85, 4.42 + i * 0.01, T_END - 5 * 86400, "seed:test")
        an = Analyzer(store, cfg(), now=T_END)
        an.load()
        an.evidence()
        an.region_relays = {PK["A"], PK["B"]}
        for key in "CD":
            for other in "AB":
                for h in ("first", "second"):
                    an._edge(PK[key], PK[other], 1, h, T_END)
        live = {k: {"p_alive": 1.0} for k in an.region_relays}
        an.own_tx[PK["C"]].append((T_END, set()))
        before = an.topology(live)
        self.assertFalse(any(before["live_adj"].values()))
        an.own_tx[PK["D"]].append((T_END, set()))
        after = an.topology(live)
        self.assertEqual(after["peer_paths"][PK["A"]], (1, 0))

    def test_a_forwarder_seen_too_rarely_hangs_on_its_best_link_instead_of_being_cut_off(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        for i, key in enumerate("ABCD"):
            store.seed_node(PK[key], key, 2, 50.85, 4.42 + i * 0.01, T_END - 5 * 86400, "seed:test")
        an = Analyzer(store, cfg(), now=T_END)
        an.load()
        an.evidence()
        an.region_relays = {PK[k] for k in "ABCD"}
        for u, v in ("AB", "BC", "CA"):                     # a ring well above the two-packet threshold
            for h in ("first", "second", "third"):
                an._edge(PK[u], PK[v], 1, h, T_END)
        an._edge(PK["D"], PK["A"], 0.4, "weak", T_END)      # D relayed once, through A or B
        an._edge(PK["D"], PK["B"], 0.9, "once", T_END)
        an.relay_events[PK["D"]]["once"] = (T_END, 1.0, None)
        topo = an.topology({k: {"p_alive": 1.0} for k in an.region_relays})
        self.assertNotIn(PK["D"], topo["live_adj"])          # the map and the cut vertices keep the threshold
        self.assertEqual(topo["n_hung"], 1)
        self.assertEqual(topo["peer_paths"][PK["D"]], (1, 0))            # reachable, with no second route
        self.assertEqual(topo["peer_paths"][PK["A"]], (1, 2 / 3))

    def test_a_link_seen_this_week_still_counts_as_a_second_route(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        for i, key in enumerate("ABCD"):
            store.seed_node(PK[key], key, 2, 50.85, 4.42 + i * 0.01, T_END - 5 * 86400, "seed:test")
        an = Analyzer(store, cfg(), now=T_END)
        an.load()
        an.evidence()
        an.region_relays = {PK[k] for k in "ABCD"}
        for u, v in ("AB", "BC", "CA", "DA"):               # today's floods reached D through A only
            for h in ("first", "second", "third"):
                an._edge(PK[u], PK[v], 1, h, T_END)
        alive = {k: {"p_alive": 1.0} for k in an.region_relays}
        self.assertEqual(an.topology(alive)["peer_paths"][PK["D"]], (1, 0))
        an.link_memory = {(PK["B"], PK["D"]): 5.0}          # the resolver saw B-D on other days
        for age_d, second_route in ((3, 1), (8, 0)):
            an.link_seen = {(PK["B"], PK["D"]): T_END - age_d * 86400}
            topo = an.topology(alive)
            self.assertEqual(topo["n_recalled"], second_route)
            self.assertEqual(topo["peer_paths"][PK["D"]], (1, second_route))
            self.assertNotIn(PK["B"], topo["live_adj"][PK["D"]])     # the map shows today's links only
            # A alone carried D today: a single point of failure only if no other path was seen this week
            self.assertEqual(PK["A"] in topo["aps"], not second_route)
            self.assertEqual(bool(an._spof(topo)), not second_route)

    def test_a_link_longer_than_a_radio_hop_never_makes_a_single_point_of_failure(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        for key, lat, lon in (("A", 50.85, 4.42), ("B", 50.85, 4.43), ("C", 50.86, 4.43), ("D", 50.85, 8.0)):
            store.seed_node(PK[key], key, 2, lat, lon, T_END - 5 * 86400, "seed:test")   # D declares 250 km away
        an = Analyzer(store, cfg(), now=T_END)
        an.load()
        an.evidence()
        an.region_relays, an.region_radius = {PK[k] for k in "ABCD"}, 200.0      # the country, not a city
        for u, v in ("AB", "BC", "CA", "AD"):
            for h in ("first", "second", "third"):
                an._edge(PK[u], PK[v], 1, h, T_END)
        an.relay_events[PK["D"]]["first"] = (T_END, 1.0, None)
        an.link_memory = {(PK["A"], PK["D"]): 5.0}
        an.link_seen = {(PK["A"], PK["D"]): T_END}
        topo = an.topology({k: {"p_alive": 1.0} for k in an.region_relays})
        self.assertEqual((topo["aps"], topo["bridges"], topo["n_recalled"], topo["n_hung"]), (set(), set(), 0, 0))
        self.assertNotIn(PK["D"], topo["adj"])
        self.assertEqual(topo["far"][PK["D"]], {PK["A"]})        # still told to the check of declared positions

    def test_congestion_is_the_channel_load_heard_near_each_repeater(self):
        st, an, rep, n = self.run_case()
        load = an.channel_load()
        self.assertTrue(load)                               # observers that log every copy
        self.assertTrue(all(0 < g < 1 for g in load.values()))
        pillar = next(p for p in rep["score"]["pillars"] if p["key"] == "congestion")
        self.assertEqual(pillar["inputs"]["observers"], len(load))
        self.assertEqual(pillar["measured_share"], 1.0)     # every repeater is within reach of one
        free = [100 * health.math.exp(-2 * g) for g in load.values()]
        self.assertTrue(min(free) - 0.05 <= pillar["value"] <= max(free) + 0.05)
        self.assertLess(pillar["value"], 100)

    def test_the_channel_model_adds_up_the_transmitters_and_takes_its_scale_from_the_observers(self):
        st, an, rep, n = self.run_case()
        m, raw = an.radio["model"], an.channel_raw()
        sites = list(OBS_ID.values())
        # by hand at one observer: each repeater's share of the day on air x the chance it is heard there
        o, by_hand = sites[2], 0.0
        for k in LON:
            on_air = sum(seconds for _ts, seconds in an.airtime.get(PK[k], ())) / (24 * 3600)
            by_hand += on_air * radio.p_link(m, haversine_km(50.85, LON[k], 50.851, OBS["O3"]), m["tx"].get(PK[k], 0.0), 1.5)
        self.assertGreater(by_hand, 0)
        self.assertAlmostEqual(raw(o, 1.5), by_hand)
        self.assertGreater(raw(PK["C"], 3.0), raw(PK["C"], -3.0))               # a better receiver hears more of it
        # observers that hear half of what the model says: the model is halved, with nothing left over
        own = {o: raw(o, m["rx"].get(o, 0.0)) for o in sites}
        heard, fit = an.channel_model({o: 0.5 * own[o] for o in sites})
        self.assertEqual(fit, {"slope": 0.5, "se": 0.0, "sites": 3, "r": 1.0, "local": 0.0})
        self.assertAlmostEqual(heard(PK["C"], 0.0), 0.5 * raw(PK["C"], 0.0))
        # no scale from two sites, from measures that go against the model, or from one site alone
        self.assertEqual(an.channel_model({o: 0.1 for o in sites[:2]}), (None, None))
        against = dict(zip(sorted(sites, key=own.get), sorted((0.5 * v for v in own.values()), reverse=True)))
        self.assertEqual(an.channel_model(against), (None, None))
        an.channel_raw = lambda: (lambda site, rx: 0.2 if site == sites[0] else 0.0)
        self.assertEqual(an.channel_model({o: 0.1 * (k + 1) for k, o in enumerate(sites)}), (None, None))

    def test_with_a_channel_model_every_repeater_gets_the_load_at_its_own_receiver(self):
        class Modelled(Analyzer):                           # three observers that log every copy
            OFF = (1.0, 1.0, 1.0)                           # what each hears, against what the model says
            def channel_load(self):
                raw, rx = self.channel_raw(), self.radio["model"]["rx"]
                return {o: 0.5 * off * raw(o, rx.get(o, 0.0)) for o, off in zip(OBS_ID.values(), self.OFF)}
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(lambda: [os.path.exists(p) and os.remove(p) for p in (path, path + "-wal", path + "-shm")])
        st = make_store(path)
        self.addCleanup(st.close)
        an = Modelled(st, cfg(), now=T_END)
        rep = an.run()
        pillar = next(p for p in rep["score"]["pillars"] if p["key"] == "congestion")
        self.assertEqual(pillar["inputs"]["model"], {"slope": 0.5, "se": 0.0, "sites": 3, "r": 1.0, "local": 0.0})
        # observers the model misses by a quarter: the range holds half of that miss for where these repeaters are
        Modelled.OFF = (0.8, 1.0, 1.25)
        congestion = lambda: next(p for p in Modelled(st, cfg(), now=T_END).run()["score"]["pillars"] if p["key"] == "congestion")
        missed = congestion()
        with mock.patch("meshinsight.analysis.CHANNEL_LOCAL_SHARE", 0.0):
            bare = congestion()
        se, se0 = ((p["ci"][1] - p["ci"][0]) / 2 / health.Z90 for p in (missed, bare))
        local = missed["inputs"]["model"]["local"]
        self.assertGreater(local, 0.15)
        self.assertEqual(bare["value"], missed["value"])
        self.assertAlmostEqual(math.sqrt(se ** 2 - se0 ** 2), -missed["value"] * math.log(missed["value"] / 100) * 0.5 * local, delta=0.15)
        self.assertIsNone(pillar["inputs"]["radius_km"])
        self.assertEqual(pillar["measured_share"], 1.0)
        self.assertIn("correlation 1.00 over 3 sites", pillar["detail"])
        raw, rx = an.channel_raw(), an.radio["model"]["rx"]
        own = [100 * health.math.exp(-2 * 0.5 * raw(PK[k], rx.get(PK[k], 0.0))) for k in LON]
        self.assertGreater(max(own) - min(own), 0.1)        # not one level for all
        self.assertTrue(min(own) - 0.05 <= pillar["value"] <= max(own) + 0.05)

    def test_the_rf_pillar_keeps_the_terrain_of_the_past_weeks(self):
        st, an, rep, n = self.run_case()
        rf = lambda r: next(p for p in r["score"]["pillars"] if p["key"] == "rf")
        self.assertEqual(rf(rep)["inputs"]["method"], "link-probability")
        # no past: the window's own fit, an average repeater in the middle of the curve
        curve = an.persist_out["rf_environment"]["curve"]
        self.assertAlmostEqual(curve[20], 100 * radio.p_link(an.radio["model"], an.REF_KM))
        self.assertEqual(curve, sorted(curve))

        def with_past(age):
            st.put_state("rf_environment", {"version": radio.FIT_VERSION, "t": T_END - age, "curve": [40.0] * 41})
            return rf(Analyzer(st, cfg(), now=T_END).run())["value"]
        self.assertEqual(with_past(0), 40.0)                                    # the past runs all said 40
        self.assertAlmostEqual(with_past(7 * 86400), (40.0 + rf(rep)["value"]) / 2, delta=0.11)   # a week on, half of it
        self.assertEqual(with_past(-900), rf(rep)["value"])                     # a state from the future is not a past

    def test_a_dead_hub_keeps_the_weight_it_had(self):
        st, an, rep, n = self.run_case()
        persist(st, an, rep)
        weight = n["C"]["importance"]
        st.conn.execute("DELETE FROM observations")
        later = Analyzer(st, cfg(), now=T_END + 30 * 3600)
        later.data_now = later.now
        later.load(), later.localize(), later.resolve_all(), later.evidence()
        later.region_relays = set(PK.values())
        live = {pk: {"p_alive": 0.0, "status": "down", "basis": "packets"} for pk in PK.values()}
        self.assertAlmostEqual(later._report_importance(later.topology(live), live)[PK["C"]], weight, places=3)
        live[PK["C"]]["basis"] = "none"                     # retired: no longer part of the mesh
        self.assertLess(later._report_importance(later.topology(live), live)[PK["C"]], weight)

    def test_single_points_name_the_points_themselves(self):
        _, an, rep, n = self.run_case()
        found = next(i for i in rep["insights"] if i["kind"] == "single_points")
        self.assertEqual(set(found["nodes"]), {pk for pk in found["nodes"] if pk in rep["resilience"]["impact"]})
        self.assertIn(PK["F"], found["nodes"])
        self.assertEqual(found["cut_off"], rep["resilience"]["impact"][found["nodes"][0]])

    def test_an_observer_that_stops_stays_listed_and_is_a_finding(self):
        st, *_ = self.run_case(obs_off="O2", obs_off_from=T_END - 4 * 3600)
        st.conn.execute("UPDATE observers SET last_seen = ?", (T_END - 21 * 3600,))     # a copy of the directory, made once
        an = Analyzer(st, cfg(), now=T_END)
        rep = an.run()
        o1, o2 = (next(o for o in rep["observers"] if o["name"] == name) for name in ("O1", "O2"))
        self.assertLess(o1["last_seen_h"], 0.5)
        self.assertFalse(o1["silent"])
        self.assertAlmostEqual(o2["last_seen_h"], 4.0, delta=0.2)
        self.assertTrue(o2["silent"])
        found = next(i for i in rep["insights"] if i["kind"] == "observers_silent")
        self.assertEqual((found["nodes"], found["audience"]), ([OBS_ID["O2"]], "expert"))
        persist(st, an, rep)
        # days later nothing of it is left in the window
        for days, listed in ((3, True), (40, False)):
            now = T_END + days * 86400
            st.ingest(raw(*flood("AB", random.Random(days))), OBS_ID["O1"], now - 60, 5, -100, "test",
                      path=[PK[k][:2] for k in "AB"])
            st.commit()
            after = Analyzer(st, cfg(), now=now).run()
            row = next((o for o in after["observers"] if o["id"] == OBS_ID["O2"]), None)
            self.assertEqual(row is not None, listed, days)
            if listed:
                self.assertEqual((row["silent"], row["observations"]), (True, 0))
                self.assertAlmostEqual(row["last_seen_h"], days * 24 + 4, delta=0.2)

    def test_an_hour_without_any_reception_is_not_stored_as_silence(self):
        st, an, rep, _ = self.run_case()
        empty = int(T_END // 3600) - 5
        hours = rep["traffic"]["hours"]
        rep["traffic"]["series"]["network_packets"][hours.index(empty * 3600)] = 0
        persist(st, an, rep)
        rows = {h for h, in st.conn.execute("SELECT hour FROM hourly WHERE metric = 'events'")}
        self.assertNotIn(empty, rows)
        self.assertIn(empty - 1, rows)

    def quiet_province(self, **kw):
        """A mesh whose province usually relays ten times today's traffic, from a week of stored hours."""
        st, an, rep, _ = self.run_case(**kw)
        c, cur = st.conn, int(an.data_now // 3600)
        for h in range(cur - 8 * 24, cur - 24):
            c.execute("INSERT OR REPLACE INTO hourly VALUES (?, 'network', 'packets', 90)", (h,))
            c.executemany("INSERT OR REPLACE INTO hourly VALUES (?, ?, 'events', 400)", [(h, PK[k]) for k in LON])
        return st

    def test_a_quiet_province_is_told_after_two_runs(self):
        st = self.quiet_province()
        seen = []
        for _ in range(2):
            an = Analyzer(st, cfg(), now=T_END)
            rep = an.run()
            seen.append((rep["traffic"]["areas"]["be-bru"], [i for i in rep["insights"] if i["kind"] == "area_traffic_low"]))
            st.put_state("area_flow_low", an.persist_out["area_flow_low"])
        self.assertLess(seen[0][0]["ratio"], 0.35)
        self.assertEqual([v["low"] for v, _ in seen], [False, True])
        self.assertEqual([len(found) for _, found in seen], [0, 1])
        self.assertIn("be-bru", seen[1][1][0]["areas"])
        self.assertTrue(seen[1][1][0]["title_nl"])

    def test_a_province_is_not_quiet_because_its_observer_stopped(self):
        st = self.quiet_province(obs_off="O2", obs_off_from=T_END - 4 * 3600)
        area = Analyzer(st, cfg(), now=T_END).run()["traffic"]["areas"]["be-bru"]
        self.assertEqual((area["reason"], area["ratio"]), ("observer", None))

    def test_topology_and_render(self):
        st, an, rep, n = self.run_case()
        self.assertGreaterEqual(n["C"]["degree"], 2)
        self.assertTrue(n["F"]["articulation"])           # G hangs off F only
        self.assertIn(PK["G"], n["F"]["cuts_off"])
        persist(st, an, rep)
        fd, out = tempfile.mkstemp(suffix=".html")
        os.close(fd)
        self.addCleanup(os.remove, out)
        render(rep, out)
        with open(out, encoding="utf-8") as fh:
            html = fh.read()
        self.assertNotIn("__DATA__", html)
        self.assertNotIn("__JS__", html)
        self.assertIn('id="report"', html)
        self.assertIn("vendor/maplibre-gl-", html)        # MapLibre loads from the site's own vendor/, never a CDN
        self.assertNotIn("<script src=", html)
        self.assertEqual(len(rep["score"]["history"]), 1)

    def test_score_history_uses_latest_run_at_each_timestamp_before_limiting(self):
        store, analyzer, report, _ = self.run_case()
        ts = report["meta"]["generated"]
        c = store.conn
        # Older measurements must survive more than 400 reruns of the same snapshot.
        c.executemany("INSERT INTO runs(ts, score, pillars_json, summary_json) VALUES (?,?,?,?)", [
            (ts - 1800, 68.0, "[]", '{"score_method":"terrain-radio"}'),
            (ts - 900, 81.0, "[]", '{"score_method":"legacy-signal"}'),
            *((ts, 42.0, "[]", '{"score_method":"legacy-signal"}') for _ in range(401)),
        ])
        report["score"].update(value=70.0, method="terrain-radio")
        persist(store, analyzer, report)

        series = report["score"]["history"]
        self.assertEqual([(point["ts"], point["score"], point["method"]) for point in series], [
            (ts - 1800, 68.0, "terrain-radio"),
            (ts - 900, 81.0, "legacy-signal"),
            (ts, 70.0, "terrain-radio"),
        ])
        self.assertEqual(report["score"]["prev"], 68.0)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM runs WHERE ts = ?", (ts,)).fetchone()[0], 402)

    def test_vendored_leaflet_matches_official_sri(self):
        import base64, hashlib
        from meshinsight.render import WEB
        sri = {"leaflet.js": "20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=",
               "leaflet.css": "p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY="}
        for f, want in sri.items():
            got = base64.b64encode(hashlib.sha256((WEB / "vendor" / f).read_bytes()).digest()).decode()
            self.assertEqual(got, want, f)

    def test_hash_mismatch_rejected(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(lambda: [os.path.exists(p) and os.remove(p) for p in (path, path + "-wal", path + "-shm")])
        st = Store(path)
        self.addCleanup(st.close)
        from meshinsight.decoder import DecodeError
        with self.assertRaises(DecodeError):
            st.ingest(raw(b"\x11" + bytes(18), ["a1"]), OBS_ID["O1"], T_END, 1, -90, "t", expected_hash="00" * 8)


if __name__ == "__main__":
    unittest.main()
