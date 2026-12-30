"""Several packet feeds in one store: a reception two sources bring is one observation, an observer's word
is checked (topic, clock, text), and one source's trouble stays its own."""
import gzip
import json
import random
import sys
import tempfile
import time
import unittest
from collections import Counter
from contextlib import closing
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests import nokey  # noqa: F401
from meshinsight import cli, decoder
from meshinsight.analysis import Analyzer
from meshinsight.cli import _corescopes, _source_order, live_collect
from meshinsight.config import DEFAULT_CONFIG, enabled_sources, source_label
from meshinsight.render import render_privacy, source_values
from meshinsight.sources import corescope, meshcore_map, mqtt
from meshinsight.sources.common import MAX_AGE_S, ingest_record, received_ts
from meshinsight.sources.corescope import CoreScopeSource
from meshinsight.store import Store
from tests.test_scenarios import flood, raw
from tests.test_wardrive import ADVERT, ADVERT_KEY

NOW = 1_800_000_000.0
KEY = "ab" * 32
FIRST, SECOND = "corescope:first", "corescope:second"


class SourcesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.store = Store(self.folder / "mesh.db")
        self.addCleanup(self.store.close)
        self.store.source_order = [FIRST, SECOND]
        self.payload, self.hops = flood("AB", random.Random(42))
        self.packet = raw(self.payload, self.hops)

    def rows(self, fields="source, ts"):
        return [tuple(r) for r in self.store.conn.execute(f"SELECT {fields} FROM observations ORDER BY id")]


class TestOneReceptionOnce(SourcesTest):
    def offer(self, source, ts=NOW, packet=None, observer=KEY, snr=1.0, **kw):
        return self.store.ingest(packet or self.packet, observer, ts, snr, -90, source, **kw)

    def test_two_sources_ten_seconds_apart_store_one_row(self):
        for first, second in ((FIRST, SECOND), (SECOND, FIRST)):
            with self.subTest(first=first), closing(Store(self.folder / f"{first[10:]}.db")) as st:
                self.store, keep = st, self.store
                self.assertEqual(self.offer(first, ext_id="1"), (True, True))
                self.assertEqual(self.offer(second, NOW + 10, observer=KEY.upper(), ext_id="77"), (False, False))
                self.assertEqual(self.offer(second, NOW + 10, observer=KEY.upper(), ext_id="77"), (False, False))
                self.assertEqual(self.rows(), [(first, NOW)])
                self.store = keep

    def test_what_differs_is_kept(self):
        self.offer(FIRST, ext_id="1", direction="rx")
        self.offer(SECOND, ext_id="1", packet=raw(self.payload, self.hops[:1]))     # the same packet, one hop earlier
        self.offer(SECOND, ext_id="2", observer="cd" * 32)                          # another observer
        self.offer(SECOND, ext_id="3", direction="tx")                              # sent, not heard
        self.assertEqual(len(self.rows()), 4)

    def test_copies_of_one_source_stay_separate(self):
        for i in range(3):
            self.offer(FIRST, NOW + i, ext_id=str(i))
        self.assertEqual(len(self.rows()), 3)
        for i in range(3):
            self.offer(SECOND, NOW + i, ext_id=str(i))
        self.assertEqual({source for source, _ in self.rows()}, {FIRST})        # the first source keeps the path, copies are never mixed
        self.assertEqual(len(self.rows()), 3)

    def test_the_second_copy_fills_what_the_first_lacked(self):
        self.offer(SECOND, ext_id="1", snr=None)
        self.offer(FIRST, NOW + 3, ext_id="9", snr=7.5, direction="rx", radio="869.618,62.5,8,8")
        self.offer(FIRST, NOW + 3, ext_id="9", snr=2.0)
        self.assertEqual(self.rows("snr, rssi, direction, radio"), [(7.5, -90.0, "rx", "869.618,62.5,8,8")])

    def test_who_supplies_whom_survives_the_deduplication(self):
        self.offer(FIRST, ext_id="1")
        self.offer(SECOND, NOW + 10, ext_id="2")
        self.offer(SECOND, NOW - 5, ext_id="3")
        self.store.commit()
        self.assertEqual([tuple(r) for r in self.store.conn.execute(
            "SELECT source, first_seen, last_seen FROM observer_sources WHERE observer=? ORDER BY source", (KEY,))],
            [(FIRST, NOW, NOW), (SECOND, NOW - 5, NOW + 10)])

    def test_a_store_from_before_learns_its_sources_once(self):
        self.offer(FIRST, ext_id="1")
        self.store.commit()
        self.store.conn.execute("DROP TABLE observer_sources")
        self.store.conn.commit()
        with closing(Store(self.folder / "mesh.db")) as st:
            self.assertEqual(tuple(st.conn.execute("SELECT * FROM observer_sources").fetchone()), (KEY, FIRST, NOW, NOW))

    def test_the_first_source_names_the_observer(self):
        entry = {"id": KEY, "last_seen": NOW, "lat": 50.8, "lon": 4.3}
        self.store.upsert_observer({**entry, "name": "Trusted"}, FIRST)
        self.store.upsert_observer({**entry, "name": "Other", "lat": 10.0, "firmware": "1.2", "last_seen": NOW + 5}, SECOND)
        self.assertEqual(tuple(self.store.conn.execute(
            "SELECT name, lat, firmware, source, last_seen FROM observers").fetchone()), ("Trusted", 50.8, "1.2", FIRST, NOW + 5))
        other = {"id": "cd" * 32, "last_seen": NOW}
        self.store.upsert_observer({**other, "name": "Other"}, SECOND)
        self.store.upsert_observer({**other, "name": "Trusted"}, FIRST)
        self.assertEqual(self.store.conn.execute("SELECT name FROM observers WHERE id=?", (other["id"],)).fetchone()[0], "Trusted")

    def test_report_tells_sources_and_window_apart(self):
        for source, observer in ((FIRST, KEY), (SECOND, KEY), (SECOND, "cd" * 32)):
            self.store.upsert_observer({"id": observer, "name": observer[:4], "lat": 50.85, "lon": 4.35, "last_seen": NOW - 9e5}, source)
            self.offer(source, NOW - 60, observer=observer, ext_id=source + observer)
        self.store.log_ingest(FIRST, 500, 1, 1, 0, 0)
        self.store.conn.execute("UPDATE ingest_stats SET ts=?", (NOW - 30,))
        self.store.log_ingest(FIRST, 500, 40, 40, 0, 0)
        self.store.conn.execute("UPDATE ingest_stats SET ts=? WHERE new_packets=40", (NOW - 40 * 86400,))
        self.store.commit()
        report = Analyzer(self.store, DEFAULT_CONFIG, now=NOW).run()
        self.assertNotIn("unheard", report)
        first, second = (next(r for r in report["meta"]["sources"] if r["source"] == name) for name in (FIRST, SECOND))
        self.assertEqual((first["packets"], first["window_new_packets"], first["window_observations"]), (1000, 1, 1))
        self.assertEqual((first["observers"], first["observers_only_here"]), (1, 0))
        self.assertEqual((second["observers"], second["observers_only_here"]), (2, 1))
        self.assertEqual(second["last_reception"], NOW - 60)
        observer = next(o for o in report["observers"] if o["id"] == KEY)
        self.assertEqual(sorted(observer["sources"]), [FIRST, SECOND])
        self.assertLess(observer["last_seen_h"], 0.1)       # it was heard a minute ago, whatever the directory says


class TestObserverClock(unittest.TestCase):
    def test_rules(self):
        iso = lambda ts, tz="": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts)) + tz
        kept = [(NOW - 40, NOW - 40), ((NOW - 40) * 1000, NOW - 40), (iso(NOW - 600), NOW - 600),
                (iso(NOW - 7200, "Z"), NOW - 7200),         # buffered while offline
                (iso(NOW - 40 + 3600, "+01:00"), NOW - 40)]
        for value, ts in kept:
            self.assertEqual(received_ts(value, NOW), (ts, False), value)
        for value in (0, iso(NOW + 3600), iso(NOW - 3600), NOW + 120, NOW - MAX_AGE_S - 1, "yesterday", "nan"):
            self.assertEqual(received_ts(value, NOW), (NOW, True), value)       # naive local time, ahead, reset, nonsense
        self.assertEqual(received_ts(None, NOW), (NOW, False))


class TestMqttSource(SourcesTest):
    def setUp(self):
        super().setUp()
        self.client, module = Mock(), Mock()
        module.Client.return_value = self.client
        patcher = patch.dict(sys.modules, {"paho": SimpleNamespace(mqtt=SimpleNamespace(client=module)),
                                           "paho.mqtt": SimpleNamespace(client=module), "paho.mqtt.client": module})
        patcher.start()
        self.addCleanup(patcher.stop)

    def stream(self, exclude=(), **src):
        streams = mqtt.streams_from_config([{"type": "mqtt", "host": "broker.example", **src}], Queue(maxsize=9), exclude)
        return streams[0] if streams else None

    def send(self, stream, rec, topic=f"meshcore/BRU/{KEY.upper()}/packets", retain=False):
        payload = rec if isinstance(rec, bytes) else json.dumps(rec).encode()
        stream.on_message(None, None, SimpleNamespace(topic=topic, payload=payload, retain=retain))

    def test_the_topic_says_who_heard_the_packet(self):
        stream = self.stream()
        good = {"raw": self.packet, "timestamp": time.time() - 5, "SNR": 3}
        self.send(stream, {**good, "origin_id": "cd" * 32})                      # claims another observer
        self.send(stream, good, topic="meshcore/BRU/abc/packets")                # not a key
        self.send(stream, good, retain=True)
        for broken in (b"\xff{", b"[1]", b"nul", b"[" * 100000):
            self.send(stream, broken)
        self.assertTrue(stream.pending.empty())
        self.send(stream, {**good, "origin_id": KEY, "observer": "cd" * 32, "observer_id": "ef" * 32})
        self.assertEqual(mqtt.drain(self.store, stream.pending, 0), Counter({"mqtt:broker.example": 1}))
        self.assertEqual(self.rows("observer, source"), [(KEY, "mqtt:broker.example")])
        self.assertEqual(self.store.conn.execute("SELECT iata FROM observers").fetchone()[0], "BRU")

    def test_the_private_pilot_stays_out(self):
        stream = self.stream(exclude={KEY})
        self.send(stream, {"raw": self.packet, "timestamp": time.time()})
        self.assertTrue(stream.pending.empty())

    def test_a_message_delivered_twice_is_one_reception(self):
        """meshcoretomqtt stamps local time without a zone, so its clock is refused: the arrival time must not tell copies apart."""
        rec = {"raw": self.packet, "origin": "x"}
        for stamp in ("2026-12-22T18:00:00.123456", 0):
            for received in (NOW, NOW + 7):
                ingest_record(self.store, {**rec, "timestamp": stamp}, "mqtt:own", KEY, received)
        self.assertEqual(self.rows("ts"), [(NOW,), (NOW,)])       # two messages, each once

    def test_a_full_queue_drops_and_counts(self):
        stream = self.stream()
        with patch.object(mqtt, "_log"):
            for _ in range(12):
                self.send(stream, {"raw": self.packet})
        self.assertEqual((stream.pending.qsize(), stream.dropped), (9, 3))

    def test_an_unusable_entry_is_left_out(self):
        with patch.object(mqtt, "_log") as log:
            self.assertIsNone(self.stream(topics=["brumesh/private/#"]))
            self.assertIsNone(self.stream(topics=["meshcore/#"]))
            self.assertIsNone(self.stream(host=None))
            self.assertIsNone(self.stream(password_env="NO_SUCH_VARIABLE_HERE"))
            with patch.dict(sys.modules, {"paho": None, "paho.mqtt": None, "paho.mqtt.client": None}):
                self.assertIsNone(self.stream())
        self.assertEqual(log.call_count, 5)
        self.assertEqual(self.stream(name="own").name, "mqtt:own")        # the live feed reads the prefix

    def test_wrong_clock_and_text_do_not_stop_the_batch(self):
        stream = self.stream()
        self.send(stream, {"raw": self.packet, "timestamp": 0, "origin": "a\0b\ud800", "lat": 999, "lon": 4})
        self.send(stream, {"raw": "zz", "timestamp": 0})
        with patch.object(mqtt, "_log") as log:
            mqtt.drain(self.store, stream.pending, 0)
        self.assertAlmostEqual(self.rows("ts")[0][0], time.time(), delta=60)
        self.assertEqual(tuple(self.store.conn.execute("SELECT name, lat FROM observers").fetchone()), ("ab", None))
        self.assertEqual(log.call_count, 1)       # the first of an observer, then every thousandth
        self.assertEqual((stream.stats["packets"], stream.stats["errors"], stream.stats["refused_clock"]), (2, 1, 2))
        stream.log_stats(self.store, every_s=0)
        self.assertEqual(tuple(self.store.conn.execute(
            "SELECT source, packets, observations, decode_errors FROM ingest_stats").fetchone()), ("mqtt:broker.example", 2, 1, 1))


class Feed:
    """A CoreScope stand-in for live_collect."""

    def __init__(self, name, fail=0, interval_s=0.01):
        self.name, self.interval_s, self.fail, self.calls = name, interval_s, fail, []

    def __call__(self):
        self.calls.append(time.monotonic())
        if len(self.calls) <= self.fail:
            raise [KeyError("raw"), TypeError("NoneType"), RuntimeError("HTTP 502")][len(self.calls) % 3]

    def collect(self, st, **kw):
        self()
        return {"packets": 1, "observations": 1, "new_packets": 1, "errors": 0, "mismatch": 0}


class TestLiveSources(SourcesTest):
    def test_one_source_down_leaves_the_others_running(self):
        down, up = Feed("down", fail=99, interval_s=0.05), Feed("up")
        tasks = Feed("directory", fail=1)
        lines = []
        with patch.object(self.store, "rollback", wraps=self.store.rollback) as rollback:
            live_collect(self.store, [down, up], interval=0.01, duration=0.6, log=lines.append,
                         directories=[("down observers", lambda st: tasks(), 0.05)])
        self.assertGreater(len(up.calls), 15)
        self.assertLess(len(down.calls), 6)                # 0.1, 0.2, 0.4 s: it waits longer after each failure
        self.assertGreater(len(tasks.calls), 3)            # tried again after a failure, then on its own clock
        self.assertGreaterEqual(rollback.call_count, len(down.calls))
        self.assertTrue(any(line.startswith("down: ") for line in lines))

    def test_a_lost_database_connection_ends_the_loop(self):
        def gone():
            raise RuntimeError("The database connection is closed")
        with patch.object(self.store, "rollback", side_effect=gone), self.assertRaises(RuntimeError):
            live_collect(self.store, [Feed("down", fail=9)], interval=0.01, duration=1)

    def test_enabled_entries_only_in_config_order(self):
        cfg = {"sources": [{"type": "corescope", "url": "https://one.example"}, {"type": "mqtt", "host": "two.example"},
                           {"type": "corescope", "url": "https://off.example", "enabled": False},
                           {"type": "corescope", "url": "https://three.example", "interval_s": 60}]}
        self.assertEqual(_source_order(cfg), ["corescope:one.example", "mqtt:two.example", "corescope:three.example"])
        (one, _), (three, _) = _corescopes(cfg, True, live=True)
        self.assertEqual(_source_order({"sources": [{"type": "mqtt", "url": "x"}, {"type": "corescope", "host": "x"}]}), [])
        self.assertEqual((one.attempts, three.attempts, three.interval_s), (1, 1, 60.0))

    def test_the_example_ships_every_other_source_off(self):
        cfg = json.loads((Path(__file__).parent.parent / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual([s["url"] for s in enabled_sources(cfg)], ["https://analyzer.on8ar.eu"])
        everything = [{**s, "enabled": True} for s in cfg["sources"]]
        brokers = [s for s in everything if s["type"] == "mqtt"]
        self.assertEqual(len(brokers), 3)
        for topic in (t for s in brokers for t in s.get("topics", ())):
            self.assertRegex(topic, mqtt.TOPIC)
        self.assertEqual(len(_source_order({"sources": everything})), len(everything) - 1)      # the map brings no packet


class Answer:
    def __init__(self, body, length=None, gzipped=False):
        self.body, self.length, self.status = body, length, 200
        self.headers = {"Content-Encoding": "gzip"} if gzipped else {}

    def read(self, n=-1):
        out, self.body = (self.body, b"") if n is None or n < 0 else (self.body[:n], self.body[n:])
        return out

    read1 = read

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class TestCoreScopeAnswers(SourcesTest):
    def setUp(self):
        super().setUp()
        self.source = CoreScopeSource("https://one.example", verbose=False, attempts=1, polite_delay=0)

    def answer(self, *args, **kw):
        return patch.object(corescope.urllib.request, "urlopen", return_value=Answer(*args, **kw))

    def test_cut_and_broken_answers_are_source_errors(self):
        whole = gzip.compress(b'{"packets": []}')
        for body in ((b'{"packets": [', None, False), (b"{}", 500, False), (whole[:12], None, True),
                     (b"no gzip", None, True), (b"\xff\xfe", None, False)):
            with self.subTest(body=body), self.answer(*body), self.assertRaises(RuntimeError):
                self.source._get("/api/packets")
        with self.answer(whole, None, True):
            self.assertEqual(self.source._get("/api/packets"), {"packets": []})
        with patch.object(corescope, "MAX_BODY", 4), self.answer(b'{"a": 123}'), self.assertRaises(RuntimeError):
            self.source._get("/api/packets")

    def test_rows_of_the_wrong_type_are_counted_and_skipped(self):
        good = {"id": 5, "raw_hex": self.packet, "observer_id": KEY, "timestamp": "2027-01-15T08:00:00Z", "snr": 1, "rssi": -90}
        page = {"packets": [None, 3, {"id": 1, "raw_hex": 7}, {"id": 2, "raw_hex": self.packet, "observer_id": 6, "timestamp": []}, good]}
        with patch.object(self.source, "_get", return_value=page):
            stats = self.source.collect(self.store)
        self.assertEqual(self.rows("observer"), [(KEY,)])
        self.assertEqual(stats["errors"], 2)
        with patch.object(self.source, "_get", return_value={"observers": [None, {"id": 3}, {"id": KEY, "name": 5, "lat": "x"}]}):
            self.assertEqual(self.source.sync_observers(self.store), 1)
        with patch.object(self.source, "_get", return_value={"nodes": [None, {"public_key": 4}, {"public_key": KEY, "lat": []}]}):
            self.source.seed_nodes(self.store)


class TestCoreScopeManners(SourcesTest):
    """What was agreed with the operator who pays for the server: our key, one request a minute at most, a no is a no."""

    def setUp(self):
        super().setUp()
        self.now, self.asked = 1000.0, []
        clock = patch.multiple(corescope.time, monotonic=lambda: self.now, sleep=self.sleep)
        clock.start()
        self.addCleanup(clock.stop)

    def sleep(self, seconds):
        self.now += seconds

    def source(self, answers, **kw):
        def urlopen(req, timeout):
            self.asked.append((self.now, req))
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(answer, Exception):
                raise answer
            return Answer(json.dumps(answer).encode())
        opened = patch.object(corescope.urllib.request, "urlopen", urlopen)
        opened.start()
        self.addCleanup(opened.stop)
        return CoreScopeSource("https://one.example", verbose=False, polite_delay=60, **kw)

    def refusal(self, code, **headers):
        return corescope.urllib.error.HTTPError("https://one.example", code, "no", headers, None)

    def test_a_minute_between_any_two_requests(self):
        page = {"packets": [{"id": 1, "raw_hex": self.packet}], "total": 3}
        source = self.source([page, self.refusal(502), {**page, "packets": [{"id": 2}]}, {**page, "packets": [{"id": 3}]}, {"packets": [], "total": 0}])
        source.fetch_window(self.store, 0, 10)
        source.fetch_window(self.store, 0, 10)
        times = [1000.0] + [at for at, _ in self.asked]      # the start counts as a request: the last process may just have asked
        self.assertEqual(len(self.asked), 5)
        self.assertGreaterEqual(min(b - a for a, b in zip(times, times[1:])), 60)

    def test_a_refusal_stops_every_request_for_an_hour(self):
        source = self.source([self.refusal(403)])
        for _ in range(50):
            with self.assertRaises(RuntimeError):
                source.collect(self.store)
            self.now += 60
        self.assertEqual(len(self.asked), 1)
        self.now += 3600
        with self.assertRaises(RuntimeError):
            source.sync_observers(self.store)
        self.assertEqual(len(self.asked), 2)

    def test_the_wait_the_server_asks_for_is_kept(self):
        source = self.source([self.refusal(429, **{"Retry-After": "600"})])
        with self.assertRaises(RuntimeError):
            source.collect(self.store)
        self.assertEqual(len(self.asked), 1)

    def test_the_key_goes_in_a_header_and_without_it_nothing_is_asked(self):
        source = self.source([{"packets": [], "total": 0}], api_key="secret")
        source.collect(self.store)
        request = self.asked[0][1]
        self.assertEqual(request.unredirected_hdrs, {"Authorization": "Bearer secret"})
        self.assertNotIn("secret", request.full_url)
        with self.assertRaisesRegex(RuntimeError, "key"):
            self.source([{}], api_key="").collect(self.store)
        self.assertEqual(len(self.asked), 1)

    def test_the_default_source_keeps_to_the_agreement(self):
        with patch.dict("os.environ", {"MESHINSIGHT_ON8AR_KEY": ""}):
            [(source, entry)] = _corescopes(DEFAULT_CONFIG, True, live=True)
        self.assertEqual((source.api_key, source.delay, entry["observers"], entry["seed_nodes"]), ("", 60.0, False, False))
        old = {"sources": [{"type": "corescope", "url": "https://analyzer.on8ar.eu/", "seed_nodes": True, "interval_s": 10, "gap_s": 1}]}
        with patch.dict("os.environ", {"MESHINSIGHT_ON8AR_KEY": "k"}):
            [(source, entry)] = _corescopes(old, True, live=True)        # an entry written before the terms
        self.assertEqual((source.api_key, source.delay, source.interval_s, entry["observers"], entry["seed_nodes"]), ("k", 60.0, 300.0, False, False))
        with patch.object(cli, "live_collect") as live, patch.object(cli, "_store"):
            cli.main(["--quiet", "live"])
        self.assertEqual((live.call_args.kwargs["directories"], live.call_args.kwargs["interval"]), ([], 300.0))

    def test_a_catch_up_cut_short_goes_on_where_it_was(self):
        source = self.source([{"packets": [], "total": 0}, self.refusal(403)])
        start = time.time() - 20 * 3600
        self.store.set_cursor(source.name + ":packets", str(start))
        with self.assertRaises(RuntimeError):
            source.collect(self.store, overlap_min=0)
        self.assertAlmostEqual(float(self.store.get_cursor(source.name + ":packets")), start + 6 * 3600, delta=1)

    def test_packets_name_their_observers(self):
        heard = {"id": 5, "observer_id": KEY, "observer_name": "Toit", "observer_iata": "BRU", "timestamp": "2027-01-15T08:00:00Z"}
        source = self.source([{"packets": [{"raw_hex": self.packet, "observation_count": 1, "observations": [heard]}], "total": 1}])
        source.collect(self.store)
        self.assertEqual(tuple(self.store.conn.execute("SELECT id, name, iata FROM observers").fetchone()), (KEY.lower(), "Toit", "BRU"))


class TestMeshcoreMap(SourcesTest):
    def item(self, **kw):
        f = decoder.decode(ADVERT).fields
        return {"public_key": ADVERT_KEY, "type": f["adv_type"], "adv_lat": f["lat"], "adv_lon": f["lon"],
                "link": "meshcore://" + ADVERT, "params": {"sf": 8, "freq": 869.618}, **kw}

    def test_only_what_the_signature_backs(self):
        self.assertEqual(list(meshcore_map.select([self.item()])), [ADVERT_KEY])
        forged = ADVERT[:-2] + "8c"
        for bad in (self.item(link="meshcore://" + forged), self.item(adv_lat=51.2), self.item(public_key=KEY),
                    self.item(type=1), self.item(link=None), self.item(adv_lat="nan"), None, "x"):
            self.assertEqual(meshcore_map.select([bad]), {}, bad)

    def test_an_unchanged_entry_is_not_checked_again(self):
        known = meshcore_map.select([self.item()])
        with patch.object(meshcore_map, "verify", side_effect=AssertionError):
            self.assertEqual(meshcore_map.select([self.item()], known), known)

    def sync(self, items, now):
        with patch.object(CoreScopeSource, "_get", return_value=items):
            return meshcore_map.sync(self.store, {}, now)

    def test_report_lists_the_announced_and_unidentified(self):
        claimed = decoder.decode(ADVERT).fields["timestamp"]
        now = claimed + 3600.0
        self.sync([self.item()], now)
        off = {**DEFAULT_CONFIG, "sources": []}
        on = {**off, "region": {**DEFAULT_CONFIG["region"], "radius_km": 300.0}, "sources": [{"type": "meshcore_map"}]}
        report = lambda cfg, at=now: Analyzer(self.store, cfg, now=at).run().get("unheard")
        self.assertIsNone(report(off))
        found = report(on)
        self.assertEqual((found["listed"], found["count"], found["source"], found["days"]), (1, 1, "MeshCore map", Analyzer.UNHEARD_DAYS))
        self.assertEqual((found["items"][0]["pk"], found["items"][0]["advert_h"]), (ADVERT_KEY, 1.0))
        self.assertEqual(sum(found["areas"].values()), 1)
        self.assertIsNone(report(on, now + 4 * 86400))       # a list no longer refreshed is not shown
        self.store.ingest(ADVERT, KEY, now - 60, 5, -80, FIRST)
        self.store.commit()
        self.assertEqual(report(on)["count"], 0)             # an observer identified it since

    def test_an_entry_removed_from_the_map_leaves_the_store(self):
        self.sync([self.item()], NOW)
        self.sync([self.item(public_key=KEY)], NOW + 1)
        self.assertEqual(self.store.get_state(meshcore_map.STATE)["nodes"], {})
        with self.assertRaises(RuntimeError):                # an empty answer is an error, not an empty map
            self.sync([], NOW + 2)


class TestPrivacyNamesTheSources(unittest.TestCase):
    def test_the_page_follows_the_config(self):
        own = {"type": "mqtt", "host": "127.0.0.1"}
        others = [{"type": "corescope", "url": "https://live.example", "label": "Lux <b>", "controller": "ASBL", "link": "javascript:x"},
                  {"type": "mqtt", "host": "off.example", "enabled": False}]
        for lang in ("fr", "nl", "en"):
            usual = render_privacy(lang, DEFAULT_CONFIG)
            self.assertIn("analyzer.on8ar.eu", usual)
            self.assertIn(source_values(lang, DEFAULT_CONFIG)["mqtt_journal"], usual)
            page = render_privacy(lang, {**DEFAULT_CONFIG, "sources": [*DEFAULT_CONFIG["sources"], own, *others, {"type": "meshcore_map"}]})
            for text in ("Lux &lt;b&gt;", "live.example", "ASBL", "map.meshcore.io"):
                self.assertIn(text, page)
            for text in ("Lux <b>", "javascript:", "off.example", source_values(lang, DEFAULT_CONFIG)["mqtt_journal"], "{{"):
                self.assertNotIn(text, page)
        self.assertEqual(source_label(own), "mqtt.bemeshlink.app")


class TestTextForPostgres(SourcesTest):
    def test_nul_and_surrogates_never_reach_the_store(self):
        self.assertTrue(ingest_record(self.store, {"raw": self.packet, "ts": NOW, "observer": "a\0b", "observer_name": "x\ud800\0",
                                                   "radio": "8\0", "iata": "\0"}, "jsonl"))
        self.assertEqual(tuple(self.store.conn.execute("SELECT id, name, radio, iata FROM observers").fetchone()), ("ab", "x", "8", None))


if __name__ == "__main__":
    unittest.main()
