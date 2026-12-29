"""The learned layer's remote training (remote.py): the job round trip, the version check, a fake
Modal client, and the analysis falling back to the local training."""
import math
import random
import sys
import json
import tempfile
import types
import unittest
import zlib
from pathlib import Path

from meshinsight import __version__, remote
from meshinsight import learn as LR

NOW = 1796400000.0


def fake_fit(base, links, locs, geo, cfg=None, prior=None, device=None, pos_sd=None):
    return {"ok": True, "applied": True, "tau": base["tau"], "n_links": len(links), "cfg": cfg,
            "device": len(device or ()), "trees": {"base": 0.5, "trees": [[[-1], [0.0], [0], [-1], [-1], [1.25]]]}}


class FakeModal(types.ModuleType):
    """modal.Function.from_name(app, name).remote(payload), run in this process."""

    def __init__(self, handler):
        super().__init__("modal")
        self.calls = []
        outer = self

        class Function:
            @staticmethod
            def from_name(app, name):
                outer.calls.append((app, name))
                return types.SimpleNamespace(remote=handler)
        self.Function = Function


class Patched:
    def __init__(self, **attrs):
        self.attrs, self.saved = attrs, {}

    def __enter__(self):
        for name, value in self.attrs.items():
            self.saved[name] = getattr(LR, name)
            setattr(LR, name, value)

    def __exit__(self, *exc):
        for name, value in self.saved.items():
            setattr(LR, name, value)


class TestJob(unittest.TestCase):
    ARGS = ({"tau": 8.5}, [{"tx": "a", "rx": "b"}] * 3, {"a": (50.8, 4.3)}, LR.Geo(), {"seed": 5}, [{"tx": "a"}])

    def test_round_trip_returns_learn_fit_result(self):
        with Patched(fit=fake_fit):
            out = remote.read_result(remote.run_job(remote.job(*self.ARGS)))
        self.assertEqual({k: v for k, v in out.items() if k != "remote"}, fake_fit(*self.ARGS[:5], device=self.ARGS[5]))
        self.assertIn("backend", out["remote"]["compute"])

    def test_another_version_is_refused_both_ways(self):
        import json
        import pickle
        import zlib
        old = zlib.compress(pickle.dumps({"version": "0.0.1", "args": self.ARGS[:5], "kwargs": {}}))
        with Patched(fit=fake_fit):
            self.assertIsNone(remote.read_result(remote.run_job(old)))
        stale = zlib.compress(json.dumps({"version": "0.0.1", "result": {"ok": True}}).encode())
        self.assertIsNone(remote.read_result(stale))


class TestClient(unittest.TestCase):
    def setUp(self):
        self.saved = sys.modules.get("modal")

    def tearDown(self):
        if self.saved is None:
            sys.modules.pop("modal", None)
        else:
            sys.modules["modal"] = self.saved

    def test_calls_the_deployed_function(self):
        fake = FakeModal(remote.run_job)
        sys.modules["modal"] = fake
        with Patched(fit=fake_fit):
            out = remote.fit(*TestJob.ARGS)
        self.assertEqual(fake.calls, [(remote.APP, remote.FUNCTION)])
        self.assertEqual(out["n_links"], 3)
        self.assertEqual(out["device"], 1)

    def test_any_failure_returns_none(self):
        def down(payload):
            raise ConnectionError("no route to Modal")
        sys.modules["modal"] = FakeModal(down)
        self.assertIsNone(remote.fit(*TestJob.ARGS))
        sys.modules["modal"] = None          # import modal raises ImportError
        self.assertIsNone(remote.fit(*TestJob.ARGS))
        self.assertIsNone(remote.fit(*TestJob.ARGS, provider="elsewhere"))


class TestPlannerJob(unittest.TestCase):
    def test_round_trip_matches_local_planner(self):
        from meshinsight import planner
        from tests.test_coverage import CENTER, MODEL
        from tests.test_planner import ring
        nodes, adj = ring(planner.Proj(*CENTER), 3)
        args = dict(model={**MODEL, "ok": True}, nodes=nodes, adj=adj, region_alive=set(nodes), center=CENTER,
                    radius_km=5, cfg={"picks": 1}, terrain=None, population=None, workers=1)
        expected = json.loads(json.dumps(planner.plan(**args)))
        payload = remote.plan_job(args)
        actual = json.loads(zlib.decompress(remote.run_plan_job(payload)))
        self.assertEqual(actual["result"], expected)
        data = json.loads(zlib.decompress(payload))
        data["version"] = "0.0.1"
        refusal = json.loads(zlib.decompress(remote.run_plan_job(zlib.compress(json.dumps(data).encode()))))
        self.assertIn("error", refusal)
        self.assertNotIn("result", refusal)


class TestAnalysisFallback(unittest.TestCase):
    def learned(self, remote_out):
        from meshinsight.analysis import Analyzer
        from meshinsight.store import Store
        local = []

        def local_fit(*a, **k):
            local.append(1)
            return {"ok": False, "reason": "local"}
        saved = remote.fit
        remote.fit = lambda *a, **k: remote_out
        try:
            with Patched(fit=local_fit, history_baseline=lambda model, links, **kw: {"tau": model["tau"]}), \
                    tempfile.TemporaryDirectory() as tmp:
                st = Store(Path(tmp) / "m.db")
                an = Analyzer.__new__(Analyzer)
                an.cfg = {"learned": {"remote": "modal"}}
                an.store, an.persist_out, an.now, an.bw = st, {}, NOW, 62.5
                link = {"tx": "a" * 64, "rx": "b" * 64, "d": 4.2, "y": [5.0] * 12, "rc": [], "att": None, "succ": None,
                        "kinds": ["obs"]}
                an.radio = {"model": {"ok": True, "tau": 8.0}, "links": [link]}
                an.terrain_links = an.clutter_links = None
                an.dist = lambda tx, rx: 5.0
                an._link_terrain = lambda links: None
                an.loc_of = lambda pk: (50.85, 4.35)
                out = an.learned_model()
                st.close()
        finally:
            remote.fit = saved
        return out, bool(local)

    def test_the_remote_result_is_used(self):
        out, local = self.learned({"ok": False, "reason": "remote"})
        self.assertFalse(local)
        self.assertEqual(out["reason"], "remote")
        self.assertEqual(out["remote"]["provider"], "modal")

    def test_a_failed_remote_trains_locally(self):
        out, local = self.learned(None)
        self.assertTrue(local)
        self.assertEqual(out, {"ok": False, "reason": "local"})


class TestRetrainTriggers(unittest.TestCase):
    """The stored layer serves until it is due, the street links grew, or the physics under the
    street links moved: the street stage is a residual over the radio model of its training."""
    PK = "a" * 64

    def learned(self, state, tx_eff, now):
        from meshinsight.analysis import Analyzer
        from meshinsight.store import Store
        fits = []

        def local_fit(base, links, locs, geo, cfg=None, device=None, pos_sd=None):
            fits.append(1)
            return {"ok": True, "applied": True, "reason": "applied", "version": LR.VERSION, "tau": base["tau"],
                    "device": {"links": len(device)}}
        device = [{"tx": self.PK, "rx": f"wd:0:{k}:0", "d": 2.0 + 0.1 * k} for k in range(30)]
        with Patched(fit=local_fit, history_baseline=lambda model, links, **kw: {"tau": model["tau"], "new_nodes": 0}), \
                tempfile.TemporaryDirectory() as tmp:
            st = Store(Path(tmp) / "m.db")
            if state:
                st.put_state("learned", state)
            an = Analyzer.__new__(Analyzer)
            an.cfg = {"learned": {}}
            an.store, an.persist_out, an.now, an.bw = st, {}, now, 62.5
            link = {"tx": self.PK, "rx": "b" * 64, "d": 4.2, "y": [5.0] * 12, "rc": [], "att": None, "succ": None,
                    "kinds": ["obs"]}
            an.radio = {"model": {"ok": True, "tau": 8.0, "mu": -35.7, "beta": -23.9, "xbar": 1.46, "c": -12.8,
                                  "tx": {self.PK: tx_eff}}, "links": [link]}
            an.terrain_links = an.clutter_links = None
            an.dist = lambda tx, rx: 5.0
            an._link_terrain = lambda links: None
            an.loc_of = lambda pk: (50.85, 4.35)
            an._device_links = lambda: (device, {self.PK: (50.85, 4.35)})
            out = an.learned_model()
            saved = an.persist_out.get("learned")
            st.close()
        return out, bool(fits), saved

    def test_drift_retrains_once_it_is_large_and_old_enough(self):
        out, fit, state = self.learned(None, 0.0, NOW)
        self.assertTrue(fit)
        self.assertEqual(out["retrain"]["trigger"], "first")
        d, level, n = state["payload"]["street_anchor"][self.PK]
        self.assertEqual((d, n), (3.45, 30))                          # median distance of the street links
        self.assertNotIn("drift", state["payload"])
        # same physics: the stored layer serves, with no drift
        out, fit, _ = self.learned(state, 0.0, NOW + 8 * 3600)
        self.assertFalse(fit)
        self.assertEqual(out["drift"]["rms_db"], 0.0)
        # the repeater's effect moved 5 dB: past retrain_drift_db and retrain_min_hours, retrain
        out, fit, again = self.learned(state, 5.0, NOW + 8 * 3600)
        self.assertTrue(fit)
        self.assertEqual(out["retrain"], {"trigger": "drift", "drift": {"repeaters": 1, "mean_db": 5.0, "rms_db": 5.0,
                                                                        "max_db": 5.0}})
        self.assertAlmostEqual(again["payload"]["street_anchor"][self.PK][1], level + 5.0, places=2)
        # too soon after the last training: the drift is reported, the layer kept
        out, fit, _ = self.learned(state, 5.0, NOW + 2 * 3600)
        self.assertFalse(fit)
        self.assertEqual(out["drift"]["rms_db"], 5.0)
        # small drift: only the schedule retrains
        out, fit, _ = self.learned(state, 1.0, NOW + 20 * 3600)
        self.assertFalse(fit)
        out, fit, _ = self.learned(state, 1.0, NOW + 25 * 3600)
        self.assertEqual((fit, out["retrain"]["trigger"]), (True, "schedule"))
        # a layer without an anchor (before 2.54) keeps its schedule
        old = {**state, "payload": {k: v for k, v in state["payload"].items() if k != "street_anchor"}}
        out, fit, _ = self.learned(old, 5.0, NOW + 8 * 3600)
        self.assertFalse(fit)
        self.assertIsNone(out["drift"])


class TestModelRegistry(unittest.TestCase):
    """Every training of the learned layer leaves one card in the store: what it was fed and how
    it scored held out, never a tree, a position or a contributor."""

    def test_cards_accumulate_and_stay_bounded(self):
        from meshinsight.analysis import Analyzer
        from meshinsight.store import Store
        out = {"ok": True, "applied": True, "reason": "applied", "version": LR.VERSION, "engine": "python",
               "n_links": 40, "n_heard": 30, "tau": 7.5, "trained": NOW, "history": {"days": 12},
               "cv": {"gain_per_link": 0.12, "auc_physical": 0.7, "auc_learned": 0.75,
                      "device": {"gain_per_link": 0.6, "effects": {"prior_db": 6.0, "gain_per_link": 0.4}}},
               "device": {"links": 25, "heard": 9, "repeaters": 4, "sources": {"disc": 10, "tx": 30},
                          "street_applied": True, "street_effects": 3},
               "trees": {"base": 0.5, "trees": [[[-1], [0.0], [0], [-1], [-1], [1.25]]]},
               "street_effects": {"a" * 64: 4.2}}
        with tempfile.TemporaryDirectory() as tmp:
            st = Store(Path(tmp) / "m.db")
            an = Analyzer.__new__(Analyzer)
            an.store, an.persist_out = st, {}
            an._register(out)
            card = an.persist_out["model_registry"]["cards"][-1]
            self.assertEqual((card["trained"], card["app"], card["layer"]), (round(NOW), __version__, LR.VERSION))
            self.assertEqual(card["street"]["sources"], {"disc": 10, "tx": 30})
            self.assertEqual((card["street"]["effects"], card["street"]["effects_prior_db"]), (3, 6.0))
            self.assertNotIn("trees", json.dumps(card))
            self.assertNotIn("a" * 64, json.dumps(card))
            # the store keeps the last REGISTRY_CARDS trainings
            st.put_state("model_registry", {"version": 1, "cards": [{"trained": k} for k in range(an.REGISTRY_CARDS)]})
            an.persist_out = {}
            an._register(out)
            cards = an.persist_out["model_registry"]["cards"]
            self.assertEqual(len(cards), an.REGISTRY_CARDS)
            self.assertEqual((cards[0]["trained"], cards[-1]["trained"]), (1, round(NOW)))
            self.assertEqual(len(an._registry_cards()), 30)
            st.close()


class ProviderChain(unittest.TestCase):
    def test_worker_then_modal_then_nothing(self):
        from unittest.mock import patch
        from meshinsight.compute import offload
        args = ({"tau": 8.0}, [], {}, None, {}, None)
        with patch.object(offload, "run", return_value=None) as worker, patch.dict(sys.modules, {"modal": None}), \
                patch("sys.stderr"):
            self.assertIsNone(remote.fit(*args, provider="worker,modal"))
        self.assertEqual(worker.call_args.args[0], "learned-fit-v1")
        saved = LR.fit
        LR.fit = fake_fit
        try:
            done = remote.run_job(remote.job(*args))
        finally:
            LR.fit = saved
        with patch.object(offload, "run", return_value=done):
            out = remote.fit(*args, provider="worker,modal")
        self.assertEqual((out["ok"], out["remote"]["provider"]), (True, "worker"))

    def test_a_malformed_worker_result_hands_over_to_modal(self):
        from unittest.mock import patch
        from meshinsight.compute import offload
        args = ({"tau": 8.0}, [], {}, None, {}, None)
        with patch.object(offload, "run", return_value=b"not zlib"), \
                patch.object(remote, "_fit_modal", return_value={"ok": True}) as modal, patch("sys.stderr"):
            out = remote.fit(*args, provider="worker,modal")
        modal.assert_called_once()
        self.assertEqual(out["remote"]["provider"], "modal")

    def test_planner_chain_reads_the_worker_result(self):
        from unittest.mock import patch
        from meshinsight.compute import offload
        raw = zlib.compress(json.dumps({"version": __version__, "result": {"ok": True},
                                        "compute": {"backend": "cupy"}}).encode())
        with patch.object(remote, "plan_job", return_value=b"job"), patch.object(offload, "run", return_value=raw):
            plan, compute = remote.plan({}, provider="worker")
        self.assertEqual((plan, compute["provider"], compute["backend"]), ({"ok": True}, "worker", "cupy"))
        with patch.object(remote, "plan_job", return_value=b"job"), patch.object(offload, "run", return_value=None), \
                patch("sys.stderr"):
            self.assertIsNone(remote.plan({}, provider="worker"))


class Stages(unittest.TestCase):
    """The long stages of the analysis on a trusted worker: the site reads back exactly what it would compute."""
    SAMPLE = {"id": 1, "contact": "D873B1F2", "contributor": "alice", "lat": 50.9, "lon": 4.4}

    def trip(self, name, *args, **kwargs):
        """(the result computed here, the one a worker sends back)"""
        from importlib import import_module
        from unittest.mock import patch
        from meshinsight.compute import offload
        module, function = remote.STAGES[name]
        here = getattr(import_module(f"meshinsight.{module}"), function)(*args, **kwargs)
        with patch.object(offload, "run", side_effect=lambda category, raw, **kw: remote.run_stage_job(raw)) as run, \
                patch.object(offload, "takers", return_value=2):
            there, compute = remote.stage(name, args, kwargs)
        self.assertEqual(run.call_args.args[0], "analysis-stage-v1")
        self.assertEqual(compute["provider"], "worker")
        return here, there

    def test_placement(self):
        from meshinsight import placement as PM
        from meshinsight.planner import Proj
        from tests.test_placement import CENTRE, evidence, mesh
        at, names, counts = mesh()
        places = {pk: Proj(*CENTRE).ll(*xy) for pk, xy in at.items()}
        here, there = self.trip("localization", PM.Model(evidence(at, counts), places), {pk: places[pk] for pk in names.values()})
        self.assertTrue(here)
        self.assertEqual(here, there)

    def test_wardrive(self):
        from functools import partial
        from meshinsight import localization as LOC
        from tests.test_fastgrid import scene
        from tests.test_wardrive import NOW as NOW_WD, TestModelCheck
        case = TestModelCheck()
        case.setUp()
        pings = case.pings(-27.0, 300)
        block = LOC.street_block(case.reach.P, pings[0]["lat"], pings[0]["lon"])
        here, there = self.trip("wardrive", pings, model=case.MODEL, reach=case.reach, nodes=case.nodes, base_db=-20.0,
                                spread_db=6.0, center=case.center, radius_km=15, band=(869.618, 62.5, 8), now=NOW_WD,
                                exclude=partial(LOC.trained_on, case.reach.P, {block}), live=set(case.nodes),
                                reach_learned=scene(learned=True)[0])
        self.assertTrue(here["ok"])
        self.assertTrue(here["learned"]["held_out"])
        self.assertGreater(here["counts"]["location_training_excluded"], 0)
        self.assertEqual(here, there)

    def test_radio(self):
        """The fit's design does not cross: the site builds it again, for the refits that leave a receiver out."""
        from meshinsight import radio as RM
        rng, links = random.Random(37), []
        for i in range(120):
            d = rng.uniform(1, 25)
            y = [rng.gauss(23 - 28 * math.log10(d), 2) for _ in range(5 + i % 9)] if i % 4 else []
            counted = i % 3 != 0 or not y
            links.append({"tx": f"tx{i // 12}", "rx": f"rx{i % 12}", "d": d, "y": y, "rc": [12.0] * (i % 3 if y else 0),
                          "succ": len(y) + i % 3 if counted and y else 0 if counted else None,
                          "att": len(y) + i % 40 + 3 if counted else None})
        here, there = self.trip("radio", links, -10.0, boot=5, keep_state=True, workers=1)
        self.assertTrue(here["ok"])
        rx = max(here["rx_n"], key=here["rx_n"].get)
        self.assertEqual(RM.refit_without_rx(here, rx), RM.refit_without_rx(there, rx))
        self.assertEqual(RM.export_state(here), RM.export_state(there))
        ours, theirs = here.pop("_state"), there.pop("_state")
        self.assertEqual(here, there)
        self.assertEqual({k: v for k, v in ours.items() if k != "design"}, {k: v for k, v in theirs.items() if k != "design"})
        self.assertEqual(vars(ours["design"]), vars(theirs["design"]))
        short, back = self.trip("radio", links[:2], -10.0, keep_state=True)
        self.assertEqual((short["ok"], short), (False, back))

    def test_a_contributor_s_name_stays_home_when_the_radio_says_enough(self):
        import pickle
        job = remote.stage_job("wardrive", ([self.SAMPLE, {**self.SAMPLE, "contact": None}],), {})
        named, alone = pickle.loads(zlib.decompress(job))["args"][0]
        self.assertEqual((named["contact"], named["contributor"], alone["contributor"]), ("D873B1F2", "", "alice"))
        self.assertEqual(self.SAMPLE["contributor"], "alice")

    def test_no_answer_or_a_bad_one_leaves_the_stage_to_the_site(self):
        from unittest.mock import patch
        from meshinsight.analysis import Analyzer
        from meshinsight.compute import offload
        stale = zlib.compress(json.dumps({"version": "0.0.1", "result": {"ok": True}}).encode())
        shapeless = zlib.compress(json.dumps({"version": __version__, "result": [1]}).encode())
        halved = zlib.compress(json.dumps({"version": __version__, "result": {"ok": True, "links": 3}}).encode())
        for answer in (None, b"not zlib", stale, shapeless, halved):
            an = Analyzer.__new__(Analyzer)
            an.compute = {}
            with patch.object(offload, "run", return_value=answer) as run, patch("sys.stderr"), \
                    patch.dict("os.environ", MESHINSIGHT_STAGES_REMOTE="worker"):
                self.assertEqual(an._stage("radio", lambda *a, **k: ("here", a, k), 1, two=2), ("here", (1,), {"two": 2}))
                self.assertEqual(an._stage("wardrive", lambda samples: "here too", []), "here too")
            run.assert_called_once()        # the next stage does not wait for the same worker again
            self.assertEqual(an.compute, {})
        an = Analyzer.__new__(Analyzer)
        with patch.object(offload, "run") as run, patch.dict("os.environ", clear=True):
            self.assertEqual(an._stage("radio", lambda: "here"), "here")
        run.assert_not_called()             # off unless the setting names the workers

    def test_the_site_works_while_a_worker_computes(self):
        """What fails beside a stage costs neither its result nor the next stages."""
        from unittest.mock import patch
        from meshinsight.analysis import Analyzer
        from meshinsight.compute import offload
        done = zlib.compress(json.dumps({"version": __version__, "result": {"ok": True}, "compute": {"backend": "cpu"}}).encode())
        for beside in (lambda: calls.append(1), lambda: calls.append(1 / 0)):
            calls, an = [], Analyzer.__new__(Analyzer)
            an.compute = {}
            with patch.object(offload, "run", return_value=done), patch("sys.stderr"), \
                    patch.dict("os.environ", MESHINSIGHT_STAGES_REMOTE="worker"):
                self.assertEqual(an._stage("wardrive", self.fail, [], meanwhile=beside), {"ok": True})
            self.assertFalse(an._stages_stay)
        with patch.dict("os.environ", clear=True):       # nobody to wait for: the caller does it in its turn
            self.assertEqual(an._stage("wardrive", lambda samples: "here", [], meanwhile=self.fail), "here")

    def test_without_a_free_worker_the_site_places_everything_and_the_next_stages_may_leave(self):
        from unittest.mock import patch
        from meshinsight import placement as PM
        from meshinsight.analysis import Analyzer
        from meshinsight.compute import offload
        an = Analyzer.__new__(Analyzer)
        an.compute = {}
        with patch.object(PM, "locate_all", return_value={"a": 1}) as here, patch.object(offload, "takers", return_value=0), \
                patch.object(offload, "run") as run, patch.dict("os.environ", MESHINSIGHT_STAGES_REMOTE="worker"):
            self.assertEqual(an._stage("localization", self.fail, "model", {"a": None, "b": None}), {"a": 1})
        here.assert_called_once_with("model", {"a": None, "b": None})
        run.assert_not_called()
        self.assertEqual((an.compute, an._stages_stay), ({}, False))

    def test_another_version_is_refused(self):
        import pickle
        old = zlib.compress(pickle.dumps({"version": "0.0.1", "stage": "radio", "args": (), "kwargs": {}}))
        self.assertNotIn("result", json.loads(zlib.decompress(remote.run_stage_job(old))))


if __name__ == "__main__":
    unittest.main()
