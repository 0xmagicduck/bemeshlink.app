"""Exercise real spawn workers and compare outputs with the serial algorithms."""
import os
import tempfile
import unittest
from unittest.mock import patch

from tests import nokey  # noqa: F401
from meshinsight import accel, coverage, planner
from meshinsight.analysis import Analyzer
from meshinsight.parallel import ordered_map, worker_count
from tests.test_coverage import CENTER, MODEL, place
from tests.test_planner import ring
from tests.test_scenarios import T_END, cfg, make_store


def identify(state, value):
    return value * state, os.getpid()


def fail(state, value):
    if value == 4:
        raise ValueError("worker failure")
    return value


class TestParallel(unittest.TestCase):
    def test_spawn_runs_outside_parent_and_preserves_order(self):
        got = list(ordered_map(identify, 3, range(256), workers=2))
        self.assertEqual([x for x, _ in got], [x * 3 for x in range(256)])
        self.assertTrue(all(pid != os.getpid() for _, pid in got))

    def test_small_and_serial_jobs_do_not_spawn(self):
        for workers, size in ((2, 5), (1, 150)):
            got = list(ordered_map(identify, 1, range(size), workers=workers))
            self.assertTrue(all(pid == os.getpid() for _, pid in got))

    def test_worker_failure_is_propagated(self):
        with self.assertRaisesRegex(ValueError, "worker failure"):
            list(ordered_map(fail, None, range(150), workers=2))

    def test_configuration(self):
        with patch.dict(os.environ, {"MESHINSIGHT_WORKERS": "2"}):
            self.assertEqual(worker_count(), 2)
            self.assertEqual(worker_count(1), 1)
            self.assertTrue(1 <= worker_count(0) <= 4)
        for value in (-1, 1.5, True):
            with self.assertRaises(ValueError):
                worker_count(value)
        with patch("meshinsight.parallel.os.sched_getaffinity", return_value={0, 1, 2, 3}), \
             patch("meshinsight.parallel.Path.read_text", return_value="150000 100000"):
            self.assertEqual(worker_count(0), 2)

    def test_cli_workers_override_reaches_validation_before_store(self):
        from meshinsight.cli import main
        with patch("meshinsight.parallel.worker_count", side_effect=ValueError("stop")) as count, \
             patch("meshinsight.cli._store") as store:
            with self.assertRaisesRegex(ValueError, "stop"):
                main(["analyze", "--workers", "2"])
            count.assert_called_once_with(2)
            store.assert_not_called()

    def test_resolver_passes_and_link_counts_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = make_store(os.path.join(tmp, "mesh.db"))
            try:
                out = []
                for workers in (1, 2):
                    conf = cfg()
                    conf["workers"] = workers
                    an = Analyzer(st, conf, now=T_END)
                    an.load()
                    an.resolve_all()
                    out.append((an.packets, an.persist_out_links, an.memory_stats, an.validation))
                self.assertGreater(len(out[0][0]), 128)
                self.assertEqual(out[0], out[1])
            finally:
                st.close()

    def test_python_and_numpy_coverage_match_serial_with_same_backend(self):
        nodes = place({"a": (-1, 0, 0, 0), "b": (2, 1, -3, 2)})
        reach = coverage.Reach(MODEL, nodes, sorted(nodes), CENTER, sigma_db=4)
        for B in (None, accel.backend("cpu")):
            with self.subTest(backend=B.name if B else "python"):
                want = reach.grid(5, .5, backend=B, workers=1)
                got = reach.grid(5, .5, backend=B, workers=2)
                self.assertEqual(want, got)

    def test_coverage_with_terrain_clutter_learned_and_field_matches(self):
        from tests.test_fastgrid import scene
        reach, _ = scene(field=True)
        for B in (None, accel.backend("cpu")):
            want = reach.grid(5, .5, backend=B, workers=1)
            self.assertEqual(want, reach.grid(5, .5, backend=B, workers=2))

    def test_planner_greedy_rounds_match(self):
        nodes, adj = ring(planner.Proj(*CENTER), 3)
        model = {**MODEL, "ok": True}
        settings = {"grid_km": .7, "margin_km": 0, "picks": 3, "spacing_km": 1}
        want = planner.plan(model, nodes, adj, set(nodes), CENTER, 5, settings, workers=1)
        got = planner.plan(model, nodes, adj, set(nodes), CENTER, 5, settings, workers=2)
        self.assertGreater(len(want["coverage"]["cells"]), 128)
        self.assertEqual(want, got)
