"""The sky of the 3D map: how often the two services are asked, what never leaves of an aircraft, what a failure or a
bad answer leaves, and the route, closed while it is off. No network: the loaders are given."""
import contextlib
import http.client
import io
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from meshinsight import api, sky
from meshinsight.cli import main
from meshinsight.config import load_config

NOW = 1_798_387_230.0


def headers(**values):
    message = Message()
    for name, value in values.items():
        message[f"x-ratelimit-{name}"] = str(value)
    return message


def places(**current):
    values = {"time": NOW - 30, "interval": 900, **{v: 1 for names, _ in sky.FIELDS.values() for v in names}, **current}
    return [{"current": dict(values)} for _ in range(sky.ROWS * sky.COLS)]


def craft(**values):
    return {"hex": "44ce6f", "r": "OO-SNO", "t": "A320", "flight": "BEL7PC  ", "alt_baro": 11000, "alt_geom": 11500, "gs": 300.0, "track": 90.0,
            "baro_rate": -1200, "category": "A3", "lat": 50.5, "lon": 4.5, "seen_pos": 10.0, **values}


def without(name):
    return {k: v for k, v in craft().items() if k != name}


class Service:
    """A loader that gives, or raises, what the test last put in ``answer``."""

    def __init__(self, answer, head=None):
        self.answer, self.head, self.calls = answer, head, 0

    def __call__(self, points=None):
        self.calls += 1
        self.points = points
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer, self.head


class Base(unittest.TestCase):
    def setUp(self):
        quiet = contextlib.redirect_stderr(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.weather = Service(places())
        self.air = Service({"now": NOW * 1000, "ac": [craft()]}, headers(remaining=498, reset=28770))
        self.sky = sky.Sky(self.weather, self.air)


class TestWeather(Base):
    def test_the_grid_and_its_units(self):
        doc = sky.weather(places(precipitation=9, rain=.1, showers=.15, snowfall=.07, temperature_2m=-3.44, cloud_cover_low=87.0))
        self.assertEqual({k: v for k, v in doc.items() if not isinstance(v, list)},
                         {"time": NOW - 30, "south": 49.25, "west": 2.25, "step": .5, "rows": 6, "cols": 10, "source": "Open-Meteo.com, CC BY 4.0"})
        self.assertEqual([doc[k] for k in ("rain", "snow", "temp", "low")], [[1.0] * 60, [.28] * 60, [-3.4] * 60, [87] * 60])     # per hour
        self.assertEqual({len(doc[k]) for k in sky.FIELDS}, {60})

    def test_it_is_asked_every_half_hour_and_an_incomplete_grid_leaves_the_last_one(self):
        first = self.sky.now(NOW)["weather"]
        self.assertEqual(self.sky.now(NOW + 1799)["weather"], first)
        self.assertEqual(self.weather.calls, 1)
        self.weather.answer = URLError("down")
        self.assertEqual(self.sky.now(NOW + 1800)["weather"], first)
        self.sky.now(NOW + 1859)                                    # not asked again at once
        self.assertEqual(self.weather.calls, 2)
        # an answer that cannot be used has cost as much as a good one
        for at, bad in enumerate((places(visibility=None), places()[1:], TimeoutError("read"), places(rain=float("nan")))):
            self.weather.answer = bad
            when = NOW + 1860 + at * 1800
            self.assertEqual(self.sky.now(when)["weather"], first)
            self.sky.now(when + 1799)
            self.assertEqual(self.weather.calls, at + 3)
        for bad in (places(interval=0), {"error": True}, None):
            self.assertRaises(Exception, sky.weather, bad)
        self.assertIsNone(self.sky.now(NOW + sky.WEATHER_OLD_S)["weather"])
        self.weather.answer = places(time=NOW + 4 * 3600)
        self.assertEqual(self.sky.now(NOW + 4 * 3600)["weather"]["time"], NOW + 4 * 3600)

    def test_the_place_a_reader_looks_at(self):
        self.assertNotIn("near", self.sky.now(NOW))
        self.weather.answer = places(temperature_2m=3.21, rain=.2, showers=0)[0]        # one place is no list
        near = self.sky.now(NOW, (50.8, 4.4))["near"]
        self.assertEqual({k: near[k] for k in ("lat", "lon", "time", "temp", "rain")}, {"lat": 50.8, "lon": 4.4, "time": NOW - 30, "temp": 3.2, "rain": .8})
        self.assertEqual(self.weather.points, [(50.8, 4.4)])
        self.assertEqual(set(near), {"lat", "lon", "time", *sky.FIELDS})
        self.assertEqual(self.sky.now(NOW + 1799, (50.8, 4.4))["near"], near)
        self.assertEqual(self.weather.calls, 2)                             # the grid and the place, for every reader of this half hour
        self.assertIsNone(self.sky.now(NOW, (52.5, 4.4))["near"])
        self.assertIsNone(self.sky.now(NOW, (50.8, 7.4))["near"])
        self.assertEqual(self.weather.calls, 2)
        self.weather.answer = URLError("down")
        self.assertEqual(self.sky.now(NOW + 1800, (50.8, 4.4))["near"], near)
        self.assertIsNone(self.sky.now(NOW + 1800, (50.9, 4.4))["near"])
        self.assertIsNone(self.sky.now(NOW + 3600, (50.8, 4.4))["near"])     # an hour old: the country's is fresher

    def test_the_places_leave_the_grid_its_share_of_the_quota(self):
        self.sky.now(NOW)
        self.weather.answer = places()[0]
        ask = [(49.5 + i // 10 / 10, 3 + i % 10 / 10, f"reader {i}") for i in range(sky.NEAR_HOUR + 5)]
        known = [self.sky.near(NOW, *at) is not None for at in ask]
        self.assertEqual((known.count(True), known[-5:], self.weather.calls), (sky.NEAR_HOUR, [False] * 5, sky.NEAR_HOUR + 1))
        self.assertIsNotNone(self.sky.near(NOW + 1800, *ask[0]))             # kept, though not renewed
        self.assertEqual(self.weather.calls, sky.NEAR_HOUR + 1)
        self.weather.answer = places(time=NOW + 3600)[0]
        self.assertIsNotNone(self.sky.near(NOW + 3600, *ask[-1]))
        day = 24 * 1.3 * (sky.NEAR_HOUR + sky.ROWS * sky.COLS * 3600 / sky.WEATHER_S)
        self.assertLess(day, 7000)                                          # of 10,000, about 1,000 of them for tropo.py

    def test_one_reader_leaves_places_to_the_others(self):
        self.weather.answer = places()[0]
        known = [self.sky.near(NOW, 50.0 + i / 10, 4.4, "one") is not None for i in range(sky.NEAR_MINUTE + 1)]
        self.assertEqual(known, [True] * sky.NEAR_MINUTE + [False])
        self.assertIsNotNone(self.sky.near(NOW, 50.0, 4.4, "one"))          # what is in memory costs nothing
        self.assertIsNotNone(self.sky.near(NOW, 51.0, 4.4, "other"))
        self.assertIsNotNone(self.sky.near(NOW + 60, 51.1, 4.4, "one"))

    def test_the_first_readers_wait_for_the_first_answer(self):
        started, go, load = threading.Event(), threading.Event(), self.sky.weather.load
        self.sky.weather.load = lambda: (started.set(), go.wait(5), load())[2]
        with ThreadPoolExecutor(2) as pool:
            one = pool.submit(self.sky.weather.get, NOW)
            started.wait(5)
            two = pool.submit(self.sky.weather.get, NOW)
            go.set()
            self.assertEqual(one.result(5), two.result(5))
        self.assertIsNotNone(one.result())
        self.assertEqual(self.weather.calls, 1)

    def test_the_date_open_meteo_gives_as_its_reset_is_not_a_delay(self):
        self.weather.answer = HTTPError("", 429, "", headers(remaining=0, reset=int(NOW) + 60), None)
        self.sky.now(NOW)
        self.assertEqual(self.sky.weather.due, NOW + 60)


class TestAircraft(Base):
    def test_a_position_is_brought_to_the_common_second(self):
        doc = sky.aircraft({"now": NOW * 1000 - 500, "ac": [craft()]})
        (name, lat, lon, *rest), = doc["planes"]
        self.assertEqual(doc["time"], NOW)
        self.assertRegex(name, r"^[0-9a-f]{8}$")
        self.assertEqual(lat, 50.5)
        self.assertAlmostEqual((lon - 4.5) * 70_808, 154.33 * 10.5, delta=5)         # 300 knots due east, 10.5 s
        self.assertEqual(rest, [3505, 90, 154, -6.1, 0, "BEL7PC"])

    def test_who_is_left_out(self):
        for a in (craft(alt_baro="ground"), craft(category="C2"), craft(seen_pos=31), craft(lat=48.9), craft(lon=7.3), craft(gs=None), craft(lat="x"),
                  craft(track=float("nan")), without("lat"), without("track"), without("gs"), without("seen_pos"), without("hex"), None,
                  *(craft(dbFlags=flags) for flags in (1, 3, 4, 8, 9, "?"))):
            self.assertEqual(sky.aircraft({"now": NOW * 1000, "ac": [a]})["planes"], [], a)
        self.assertEqual(len(sky.aircraft({"now": NOW * 1000, "ac": [craft(dbFlags=2), None]})["planes"]), 1)      # 2: "interesting"

    def test_nothing_says_whose_aircraft_it_is(self):
        self.air.answer["ac"] = [craft(), craft(flight="OOSNO", category="A1"), craft(flight="OOSNO"), craft(flight="BEL7PC", category="A7"), without("category"),
                                 {**without("category"), "flight": "OOSNO"}, craft(flight="BAF61", dbFlags=1),
                                 craft(flight="OOG87", r="OO-G87", category="A0"), {**without("category"), "flight": "OOG87"}, craft(flight="FJX2C", r="FJX-2C")]
        text = json.dumps(self.sky.now(NOW))
        for secret in ("44ce6f", "44CE6F", "SNO", "A320", "BAF", "G87", "X2C"):
            self.assertNotIn(secret, text)
        planes = json.loads(text)["aircraft"]["planes"]
        self.assertEqual([p[7:] for p in planes], [[0, "BEL7PC"], [1, ""], [0, ""], [2, ""], [0, "BEL7PC"], [1, ""], [0, ""], [1, ""], [0, ""]])
        self.assertEqual(len({p[0] for p in planes}), 1)                    # the same aircraft keeps its id from one answer to the next

    def test_the_quota_sets_the_pace(self):
        self.assertEqual(self.sky.now(NOW)["aircraft"]["every"], 60)
        self.assertEqual(self.sky.now(NOW + 59.5)["aircraft"]["every"], 1)
        self.assertEqual(self.air.calls, 1)
        self.air.answer["now"] += 60_000
        self.air.head = headers(remaining=100, reset=20000)
        self.assertEqual(self.sky.now(NOW + 60)["aircraft"]["every"], 200)
        self.sky.now(NOW + 259)
        self.assertEqual(self.air.calls, 2)
        for wrong in (None, headers(), headers(remaining="x", reset=3), headers(remaining="nan", reset="nan"), headers(remaining=1, reset="inf")):
            self.assertEqual(sky.pace(wrong), 60)
        self.assertEqual(sky.pace(headers(remaining=0, reset=5000)), 5000)

    def test_a_refusal_waits_and_old_aircraft_leave(self):
        first = self.sky.now(NOW)["aircraft"]
        self.air.answer = HTTPError("", 429, "", headers(remaining=0, reset=900), None)
        again = self.sky.now(NOW + 60)["aircraft"]
        self.assertEqual((again["planes"], again["time"], again["every"]), (first["planes"], first["time"], 900))
        self.assertIsNotNone(self.sky.now(NOW + 300)["aircraft"])
        self.assertIsNone(self.sky.now(NOW + 301)["aircraft"])
        self.assertEqual(self.air.calls, 2)
        self.air.answer = {"now": (NOW + 960) * 1000, "ac": None}
        self.assertIsNone(self.sky.now(NOW + 960)["aircraft"])
        self.air.answer["ac"] = []
        self.assertEqual(self.sky.now(NOW + 1020)["aircraft"]["planes"], [])        # an empty sky is news too

    def test_only_one_visitor_waits(self):
        self.sky.now(NOW)
        asked, go = threading.Event(), threading.Event()

        def slow():
            asked.set()
            go.wait(10)
            return {"now": (NOW + 60) * 1000, "ac": []}, None
        self.sky.aircraft.load = slow
        thread = threading.Thread(target=self.sky.now, args=(NOW + 60,))
        thread.start()
        self.assertTrue(asked.wait(10))
        self.assertEqual(len(self.sky.now(NOW + 61)["aircraft"]["planes"]), 1)
        go.set()
        thread.join(10)
        self.assertEqual(self.sky.now(NOW + 62)["aircraft"]["planes"], [])


class TestService(Base):
    def call(self, service, path=sky.API, method="GET"):
        servers = []
        with tempfile.TemporaryDirectory() as folder, patch.object(ThreadingHTTPServer, "serve_forever", lambda server: servers.append(server)), \
                patch.object(ThreadingHTTPServer, "__exit__", lambda *args: None):
            api.serve(api.Snapshot(Path(folder) / "report.json"), "127.0.0.1", 0, sky=service)
        with servers[0] as server, patch.object(BaseHTTPRequestHandler, "log_message", lambda *args: None):
            threading.Thread(target=ThreadingHTTPServer.serve_forever, args=(server,), daemon=True).start()
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            connection.request(method, path)
            response = connection.getresponse()
            out = response.status, response.getheader("Cache-Control"), response.read()
            connection.close()
            server.shutdown()
        return out

    def test_the_route(self):
        self.weather.answer, self.air.answer = places(time=time.time()), {"now": time.time() * 1000, "ac": [craft()]}
        status, cache, body = self.call(self.sky)
        doc = json.loads(body)
        self.assertEqual((status, cache, set(doc), len(doc["aircraft"]["planes"])), (200, "no-store", {"now", "weather", "aircraft"}, 1))
        self.assertAlmostEqual(doc["now"], time.time(), delta=5)            # the reader's clock may be wrong
        self.weather.answer = places(time=time.time())[0]
        self.assertEqual(json.loads(self.call(self.sky, sky.API + "?near=50.8,4.4")[2])["near"]["lat"], 50.8)
        for wrong in ("?lat=50", "?near=50.84,4.41", "?near=50.8,4.4&x=1", "?near=", "?near=nan,4.4"):       # nothing finer than 10 km is taken
            self.assertEqual(self.call(self.sky, sky.API + wrong)[0], 400)
        self.assertEqual(self.call(self.sky, method="POST")[0], 405)

    def test_nothing_known_is_still_an_answer(self):
        self.weather.answer = self.air.answer = URLError("down")
        status, _, body = self.call(self.sky)
        self.assertEqual((status, {**json.loads(body), "now": 0}), (200, {"now": 0, "weather": None, "aircraft": None}))

    def test_off_by_default(self):
        self.assertIs(load_config(None)["sky"]["enabled"], False)
        self.assertEqual(self.call(None)[0], 404)

    def test_the_configuration_opens_it_and_tells_the_map(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            folder = Path(tmp)
            for name, on in (("off", False), ("on", True)):
                (folder / "config.json").write_text(json.dumps({"sky": {"enabled": on}}))
                common = ["--config", str(folder / "config.json"), "--quiet", "--db", str(folder / "mesh.db")]
                main([*common, "analyze", "--out", str(folder / name)])
                self.assertIs(json.loads((folder / name / "report.json").read_text())["meta"]["region"]["sky"], on)
                with patch("meshinsight.api.serve") as serve:
                    main([*common, "serve", "--report", str(folder / name / "report.json")])
                self.assertEqual(isinstance(serve.call_args.kwargs["sky"], sky.Sky), on)


if __name__ == "__main__":
    unittest.main()
