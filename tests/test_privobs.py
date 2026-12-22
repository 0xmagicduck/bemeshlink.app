"""Private observers pilot (privobs.py): packets, emissions and receptions kept apart."""
import hashlib
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from random import Random
from types import SimpleNamespace
from unittest.mock import patch

from tests import nokey  # noqa: F401
from meshinsight import cli
from meshinsight import privobs as P
from meshinsight.config import load_config
from meshinsight.store import Store

ON8AR = "corescope:analyzer.on8ar.eu"
A, B = "a1" * 32, "b2" * 32
HELTEC = "bru-terrasse-heltec"
DAY = 86400.0
T0 = 20428 * DAY + 3600.0          # 01:00 UTC, inside block 20428
RADIO = {"radio_freq": 869.618, "radio_bw": 62.5, "radio_sf": 8, "radio_cr": 8, "public_key": "C0" * 32}


def flood(i: int, path: list[str], ptype: int = 5) -> str:
    """A flood packet (GRP_TXT by default): the hash covers type and payload, not the path."""
    payload = hashlib.sha256(f"packet-{i}".encode()).digest()[:24]
    size = len(path[0]) // 2 if path else 1
    return (bytes([(ptype << 2) | 1, ((size - 1) << 6) | len(path)]) + bytes.fromhex("".join(path)) + payload).hex()


def conf(**over) -> dict:
    return P.settings({"private_observers": {"enabled": True, "observers": [
        {"id": HELTEC, "name": "terrasse", "placement": "fixed", "lat": 50.84, "lon": 4.36, "height_m": 10,
         "antenna": "McGill 9 dBi", "gain_dbi": 9}], **over}})


class Scenario:
    """ON8AR receptions in a mesh.db and a Heltec publishing through MQTT into a private.db. The Heltec's
    host clock runs ``offset`` seconds ahead; ON8AR stamps whole seconds."""

    def __init__(self, root: Path, offset: float = 2.4, seed: int = 42):
        self.root = root
        self.mesh = Store(root / "mesh.db", verify_signatures=False)
        self.priv = P.PrivateStore(root / "private.db")
        self.offset, self.rng, self.n, self.counter = offset, Random(seed), 0, 0
        self.now = T0
        self.sent = []
        self.session = 0
        self.restart()

    def close(self):
        self.mesh.close()
        self.priv.close()

    def restart(self):
        self.session += 1
        self.pub = P.Publisher(HELTEC, lambda topic, payload, qos, retain: self.sent.append((topic, payload)),
                               clock=lambda: self.now + self.offset, session=f"s{self.session}")

    def deliver(self, times: int = 1) -> list[str]:
        out = [self.priv.ingest(topic, payload, "mqtt:test", self.now + self.offset + 0.3)
               for _ in range(times) for topic, payload in self.sent]
        self.sent.clear()
        return out

    def ref(self, raw: str, observer: str, t: float):
        self.n += 1
        self.mesh.ingest(raw, observer, float(int(t)), -6.0, -101.0, ON8AR, ext_id=f"obs-{self.n}")

    def heltec(self, raw: str, t: float, times: int = 1) -> list[str]:
        self.now = t
        self.pub.on_rx({"payload": raw, "raw_hex": "0cb4" + raw, "snr": -3.25, "rssi": -96})
        return self.deliver(times)

    def listen(self, a: float, b: float, every: float = 30.0):
        t = a
        while t <= b:
            self.now, self.counter = t, self.counter + 1
            self.pub.heartbeat({"connected": True, "self_info": RADIO, "core": {"uptime_secs": t - T0 + 600},
                                "packets": {"recv": self.counter}})
            t += every
        self.deliver()

    def calibrate(self, n: int = 30, start: float = T0 + 60, step: float = 60.0):
        for i in range(n):
            raw = flood(1000 + i, ["aa11"])
            t = start + i * step + self.rng.random()
            self.ref(raw, A, t + 0.1)
            self.ref(raw, B, t + 0.2)
            self.heltec(raw, t + 0.15 + self.rng.gauss(0, 0.05))

    def match(self, opts=None):
        self.mesh.commit()
        self.priv.commit()
        ref = P.load_ref(self.mesh.conn, T0 - 3600, T0 + DAY)
        return P.match(ref, self.priv.receptions(T0 - 3600, T0 + DAY), opts), ref

    def compare(self, hours: float = 6.0, **over):
        self.mesh.commit()
        self.priv.commit()
        manifest = P.make_split(T0, T0 + hours * 3600, "test", 1.0, 24)
        return P.compare(self.mesh.conn, self.priv, manifest, conf(**over))


def block(report) -> dict:
    return report["blocks"][str(int(T0 // DAY))]


class TestPublisher(unittest.TestCase):
    def setUp(self):
        self.sent, self.now = [], [T0]
        self.pub = P.Publisher(HELTEC, lambda *a: self.sent.append(a), clock=lambda: self.now[0], session="s1",
                               expected_radio="869.618,62.5,8,8", stall_s=900)
        self.pub.set_radio(RADIO)

    def probe(self, recv=1, uptime=600.0, **over):
        return {"connected": True, "self_info": RADIO, "core": {"uptime_secs": uptime, "battery_mv": 4100},
                "radio": {"noise_floor": -118, "rx_air_secs": 30}, "packets": {"recv": recv}, **over}

    def test_reception_carries_stable_id_collector_time_and_packet_bytes(self):
        raw = flood(1, ["aa11"])
        # the library's raw_hex puts the SNR and RSSI bytes in front of the packet: never published
        self.assertTrue(self.pub.on_rx({"payload": raw, "raw_hex": "0cb4" + raw, "snr": -3.25, "rssi": -96}))
        self.assertTrue(self.pub.on_rx({"payload": raw, "snr": -3.0, "rssi": -95}))
        (topic, payload, qos, retain), second = self.sent[0], json.loads(self.sent[1][1])
        msg = json.loads(payload)
        self.assertEqual((topic, qos, retain), (f"brumesh/private/{HELTEC}/rx", 1, False))
        self.assertEqual((msg["observer"], msg["session"], msg["seq"], second["seq"]), (HELTEC, "s1", 1, 2))
        self.assertEqual((msg["raw"], msg["snr"], msg["rssi"], msg["ts"]), (raw, -3.25, -96, T0))
        self.assertEqual(msg["ts_source"], "collector")
        self.assertEqual((msg["radio"], msg["radio_pubkey"]), ("869.618,62.5,8,8", "c0" * 32))

    def test_undecodable_frame_is_counted_not_published(self):
        self.assertFalse(self.pub.on_rx({"raw_hex": "0cb4"}))
        self.assertFalse(self.pub.on_rx({"payload": "01"}))
        self.assertEqual((self.sent, self.pub.counts), ([], {"rx": 0, "rejected": 2}))

    def test_heartbeat_says_listening_only_with_answer_profile_and_moving_counter(self):
        beat = self.pub.heartbeat(self.probe(recv=10))
        self.assertTrue(beat["listening"])
        self.assertEqual((beat["noise_floor"], beat["uptime_s"], beat["rx_counter"]), (-118, 600.0, 10))
        self.assertEqual(self.sent[-1][2:], (1, True))         # QoS 1, retained
        self.now[0] += 30
        self.assertEqual(self.pub.heartbeat({"connected": True, "self_info": RADIO})["reasons"], ["no_reply"])
        self.assertIn("disconnected", self.pub.heartbeat({"connected": False})["reasons"])
        other = dict(RADIO, radio_freq=868.1)
        self.assertEqual(self.pub.heartbeat(self.probe(recv=11, self_info=other))["reasons"], ["radio_profile"])
        self.pub.set_radio(RADIO)
        self.now[0] += 1000                                    # counter frozen for more than stall_s
        beat = self.pub.heartbeat(self.probe(recv=11, uptime=1700))
        self.assertEqual((beat["listening"], beat["reasons"]), (False, ["rx_stalled"]))
        self.now[0] += 30
        beat = self.pub.heartbeat(self.probe(recv=3, uptime=20))
        self.assertTrue(beat["listening"] and beat["rebooted"])

    def test_last_will_is_an_offline_status_without_time(self):
        topic, payload = self.pub.will()
        msg = json.loads(payload)
        self.assertEqual(topic, f"brumesh/private/{HELTEC}/status")
        self.assertEqual((msg["listening"], msg["lwt"], msg["ts"], msg["session"]), (False, True, None, "s1"))


class TestIngest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = P.PrivateStore(Path(tmp.name) / "private.db")
        self.addCleanup(self.store.close)
        self.sent = []
        self.pub = P.Publisher(HELTEC, lambda t, p, q, r: self.sent.append((t, p)), clock=lambda: T0, session="s1")

    def test_mqtt_redelivery_is_one_reception(self):
        self.pub.on_rx({"payload": flood(1, ["aa11"]), "snr": -3.0, "rssi": -95})
        self.pub.heartbeat({"connected": True, "self_info": RADIO, "packets": {"recv": 1}})
        (rx_topic, rx), (st_topic, st) = self.sent
        got = [self.store.ingest(rx_topic, rx, "mqtt:test", T0 + 1), self.store.ingest(rx_topic, rx, "mqtt:test", T0 + 9),
               self.store.ingest(st_topic, st, "mqtt:test", T0 + 1), self.store.ingest(st_topic, st, "mqtt:test", T0 + 60)]
        self.assertEqual(got, ["new", "duplicate", "new", "duplicate"])
        rows = self.store.conn.execute("SELECT deliveries, received, source, collector FROM receptions").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(2, T0 + 1, "mqtt:test", P.COLLECTOR)])
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM heartbeats").fetchone()[0], 1)
        self.assertEqual(self.store.counters()["duplicate:rx"], 1)

    def test_same_key_with_other_content_keeps_the_first(self):
        self.pub.on_rx({"payload": flood(1, ["aa11"]), "snr": -3.0, "rssi": -95})
        topic, payload = self.sent[0]
        forged = json.loads(payload)
        forged["snr"] = 12.0
        self.assertEqual(self.store.ingest(topic, payload, "mqtt:test", T0 + 1), "new")
        self.assertEqual(self.store.ingest(topic, json.dumps(forged), "mqtt:test", T0 + 2), "conflict")
        self.assertEqual(self.store.conn.execute("SELECT snr FROM receptions").fetchone()[0], -3.0)

    def test_a_topic_speaks_only_for_its_observer(self):
        self.pub.on_rx({"payload": flood(1, ["aa11"]), "snr": -3.0, "rssi": -95})
        _, payload = self.sent[0]
        self.assertEqual(self.store.ingest("brumesh/private/other-obs/rx", payload, "mqtt:test", T0), "rejected:topic")
        self.assertEqual(self.store.ingest(f"brumesh/private/{HELTEC}/rx", payload, "mqtt:test", T0, allowed={"x1"}),
                         "rejected:unknown_observer")
        self.assertEqual(self.store.ingest(f"brumesh/private/{HELTEC}/rx", b"{", "mqtt:test", T0), "rejected:json")

    def test_subscriber_stores_a_broker_redelivery_once(self):
        self.pub.clock = time.time          # the subscriber stamps arrivals with the wall clock
        self.pub.on_rx({"payload": flood(1, ["aa11"]), "snr": -3.0, "rssi": -95})
        topic, payload = self.sent[0]
        client = FakeMqttClient()
        msg = SimpleNamespace(topic=topic, payload=payload.encode())

        def deliver():
            client.on_connect(client, None, {}, 0)
            for _ in range(2):          # QoS 1: the broker sends it again when the PUBACK was lost
                thread = threading.Thread(target=client.on_message, args=(client, None, msg))
                thread.start()
                thread.join()

        client.on_loop_start = deliver
        with patch.dict(sys.modules, fake_paho(client)):
            out = P.run_ingest(self.store, conf(broker={"host": "broker.test"}), duration_s=0)
        self.assertEqual(out, {"new": 1, "duplicate": 1})
        self.assertEqual(client.subscribed, [("brumesh/private/+/rx", 1), ("brumesh/private/+/status", 1),
                                             ("brumesh/private/+/packets", 1)])
        self.assertEqual(client.kwargs["clean_session"], False)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*), MAX(deliveries) FROM receptions").fetchone()[:], (1, 2))


FW, FW_PK = "be-bru-arb-obs01", "9F" * 32
FW_PACKETS, FW_STATUS = f"brumesh/private/{FW_PK}/packets", f"brumesh/private/{FW_PK}/status"


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="microseconds")


def fw_conf(**over) -> dict:
    return P.settings({"private_observers": {"enabled": True, "radio": "869.618,62.5,8,8", "stall_s": 300, "observers": [
        {"id": FW, "name": "BE-BRU-ARB-OBS01", "placement": "fixed", "pubkey": FW_PK, "status_interval_s": 60,
         "antenna": "McGill 9 dBi", "gain_dbi": 9}], **over}})


def fw_packet(t: float, raw: str, snr=-4.25, rssi=-97, direction="rx") -> str:
    """A packet message of the MeshCore observer firmware: numbers as strings, stamped when published."""
    return json.dumps({"origin": "BE-BRU-ARB-OBS01", "origin_id": FW_PK, "timestamp": iso(t), "type": "PACKET",
                       "direction": direction, "len": str(len(raw) // 2), "packet_type": "5", "route": "F",
                       "raw": raw.upper(), "SNR": str(snr), "RSSI": str(rssi), "score": "500"})


def fw_status(t: float, uptime: float, recv, status="online", radio="869.617981,62.5,8,8", stats=True) -> str:
    msg = {"status": status, "timestamp": iso(t), "origin": "BE-BRU-ARB-OBS01", "origin_id": FW_PK,
           "model": "Heltec V3", "firmware_version": "v1.19.0.9", "radio": radio, "repeat": "off"}
    if stats:
        msg["stats"] = {"battery_mv": 4100, "uptime_secs": uptime, "packets_received": recv, "noise_floor": -112,
                        "rx_air_secs": 30, "queue_len": 0}
    return json.dumps(msg)


class TestFirmware(unittest.TestCase):
    """An observer on the MeshCore observer firmware publishes straight to the private broker."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = P.PrivateStore(Path(tmp.name) / "private.db")
        self.addCleanup(self.store.close)
        self.fw = P.firmware_observers(fw_conf())

    def put(self, topic, payload, at=None):
        return self.store.ingest(topic, payload, "mqtt:test", (at or T0) + 0.2, P.observer_ids(fw_conf()), self.fw)

    def test_packet_is_a_reception_stamped_when_published(self):
        raw = flood(1, ["aa11"])
        self.assertEqual(self.put(FW_PACKETS, fw_packet(T0, raw)), "new")
        row = self.store.conn.execute("SELECT * FROM receptions").fetchone()
        self.assertEqual((row["observer"], row["ts"], row["ts_source"], row["collector"], row["radio_pubkey"]),
                         (FW, round(T0, 3), "publish", P.FIRMWARE, FW_PK))
        self.assertEqual((row["raw_hex"], row["path"], row["snr"], row["rssi"]), (raw, "aa11", -4.25, -97.0))
        # only the configured public keys are accepted
        self.assertEqual(self.store.ingest(FW_PACKETS, fw_packet(T0, raw), "mqtt:test", T0), "rejected:unknown_observer")

    def test_redelivery_and_republication_are_one_reception(self):
        raw = flood(1, ["aa11"])
        got = [self.put(FW_PACKETS, fw_packet(T0, raw)),
               self.put(FW_PACKETS, fw_packet(T0, raw)),                 # QoS 1 redelivery: the same message
               self.put(FW_PACKETS, fw_packet(T0 + 0.8, raw)),           # sent again after a failed publish
               self.put(FW_PACKETS, fw_packet(T0 + 0.8, raw, snr=-7.5)),  # other measurements: another reception
               self.put(FW_PACKETS, fw_packet(T0 + 45, raw))]            # much later: another reception
        self.assertEqual(got, ["new", "duplicate", "duplicate", "new", "new"])
        rows = self.store.conn.execute("SELECT deliveries FROM receptions ORDER BY id").fetchall()
        self.assertEqual([r[0] for r in rows], [3, 1, 1])
        self.assertEqual(self.store.counters()["duplicate:rx"], 2)

    def test_old_receptions_go_only_when_a_retention_is_set(self):
        self.assertIsNone(fw_conf()["retention_days"])
        with self.assertRaises(ValueError):
            fw_conf(retention_days=0)
        self.put(FW_PACKETS, fw_packet(T0, flood(1, ["aa11"])))
        self.put(FW_PACKETS, fw_packet(T0 + 5 * 86400, flood(2, ["aa11"])), at=T0 + 5 * 86400)
        self.assertEqual(self.store.prune(T0 + 6 * 86400, 3), 1)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM receptions").fetchone()[0], 1)

    def test_own_transmissions_are_not_receptions(self):
        self.assertEqual(self.put(FW_PACKETS, fw_packet(T0, flood(1, []), direction="tx")), "ignored")
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM receptions").fetchone()[0], 0)
        self.assertEqual(self.store.counters(), {"ignored:tx": 1})

    def test_topic_must_name_its_origin(self):
        raw = flood(1, ["aa11"])
        self.assertEqual(self.put(f"brumesh/private/{'AB' * 32}/packets", fw_packet(T0, raw)), "rejected:topic")
        self.assertEqual(self.put(f"brumesh/private/{FW_PK}/raw", fw_packet(T0, raw)), "rejected:topic")
        naive = json.loads(fw_packet(T0, raw))
        naive["timestamp"] = "2025-12-08T12:00:00"
        self.assertEqual(self.put(FW_PACKETS, json.dumps(naive)), "rejected:ts")

    def test_status_says_listening_only_while_the_counter_moves(self):
        beats = [(T0, 600, 10), (T0 + 60, 660, 12)] + [(T0 + 60 * i, 600 + 60 * i, 12) for i in range(2, 8)]
        got = [self.put(FW_STATUS, fw_status(t, up, n)) for t, up, n in beats]
        got.append(self.put(FW_STATUS, fw_status(T0, 600, 10), at=T0 + 600))    # retained, sent on resubscribe
        self.assertEqual(got, ["new"] * 8 + ["duplicate"])
        self.put(FW_STATUS, fw_status(T0 + 480, 1080, 12, status="offline"))
        self.put(FW_STATUS, fw_status(T0 + 540, 1140, 20, radio="869.525,250.0,11,5"))
        self.put(FW_STATUS, fw_status(T0 + 600, 1200, 21, stats=False))
        rows = self.store.conn.execute("SELECT ts, listening, state, interval_s, detail_json FROM heartbeats ORDER BY ts")
        seen = [(r["ts"] - T0, r["listening"], r["state"], json.loads(r["detail_json"])["reasons"]) for r in rows]
        self.assertEqual(seen[:7], [(60.0 * i, 1, "listening", []) for i in range(7)])
        self.assertEqual(seen[7:], [(420.0, 0, "not_listening", ["rx_stalled"]), (480.0, 0, "offline", ["offline", "rx_stalled"]),
                                    (540.0, 0, "not_listening", ["radio_profile"]),
                                    (600.0, 0, "not_listening", ["no_stats"])])
        # exposure: consecutive listening statuses, less the stall before the counter was found frozen
        self.assertEqual(P.exposure(self.store.statuses()[FW]), [(T0, T0 + 120)])

    def test_reboot_breaks_exposure(self):
        for t, up, n in ((T0, 5000, 10), (T0 + 60, 5060, 15), (T0 + 120, 20, 1), (T0 + 180, 80, 4)):
            self.put(FW_STATUS, fw_status(t, up, n))
        details = [json.loads(r[0]) for r in self.store.conn.execute("SELECT detail_json FROM heartbeats ORDER BY ts")]
        self.assertEqual([d["rebooted"] for d in details], [False, False, True, False])
        self.assertEqual(P.exposure(self.store.statuses()[FW]), [(T0, T0 + 60), (T0 + 120, T0 + 180)])

    def test_late_publication_is_ambiguous_not_a_new_emission(self):
        ref, private = [], []
        for i in range(25):            # calibration: the firmware clock 0.3 s ahead of ON8AR
            raw, t = flood(100 + i, ["aa11"]), T0 + 60 * i
            h = P.decoder.decode(raw).hash
            ref.append({"key": f"r{i}", "observer": A, "hash": h, "path": "aa11", "ts": float(int(t)), "ptype": 5})
            private.append({"key": f"p{i}", "observer": FW, "hash": h, "path": "aa11", "ts": int(t) + 0.3,
                            "ptype": 5, "ts_source": "publish"})
        h = P.decoder.decode(flood(7, ["bb22"])).hash
        t = T0 + 3000
        ref.append({"key": "r-late", "observer": A, "hash": h, "path": "bb22", "ts": t, "ptype": 5})
        late = {"key": "p-late", "observer": FW, "hash": h, "path": "bb22", "ts": t + 75, "ptype": 5,
                "ts_source": "publish"}
        classes = P.match(ref, private + [late])["classes"]
        self.assertEqual(classes["p0"]["class"], "shared")
        self.assertEqual(classes["p-late"], {"class": "ambiguous", "reason": "late_publish"})
        # a collector stamp is the time of reception: the same gap is another emission
        classes = P.match(ref, private + [{**late, "ts_source": "collector"}])["classes"]
        self.assertEqual(classes["p-late"]["class"], "new_emission")
        # and beyond late_s the firmware frame starts its own emission too
        classes = P.match(ref, private + [{**late, "ts": t + 400}])["classes"]
        self.assertEqual(classes["p-late"]["class"], "new_emission")

    def test_subscriber_takes_firmware_topics(self):
        client = FakeMqttClient()
        raw = flood(1, ["aa11"])
        now = time.time()
        msgs = [SimpleNamespace(topic=FW_STATUS, payload=fw_status(now - 1, 600, 5).encode()),
                SimpleNamespace(topic=FW_PACKETS, payload=fw_packet(now, raw).encode()),
                SimpleNamespace(topic=FW_PACKETS, payload=fw_packet(now, flood(2, []), direction="tx").encode())]

        def deliver():
            client.on_connect(client, None, {}, 0)
            for m in msgs:
                client.on_message(client, None, m)

        client.on_loop_start = deliver
        with patch.dict(sys.modules, fake_paho(client)):
            out = P.run_ingest(self.store, fw_conf(broker={"host": "broker.test"}), duration_s=0)
        self.assertEqual(out, {"new": 2, "ignored": 1})
        self.assertEqual(self.store.conn.execute("SELECT radio FROM receptions").fetchone()[0], "869.617981,62.5,8,8")

    def test_settings_check_firmware_observers(self):
        self.assertEqual(set(self.fw), {FW_PK})
        self.assertEqual(self.fw[FW_PK]["interval_s"], 60.0)
        base = {"id": FW, "placement": "fixed"}
        for bad in ({**base, "pubkey": "9F" * 31}, {**base, "pubkey": FW_PK, "status_interval_s": 30}):
            with self.assertRaises(ValueError):
                P.settings({"private_observers": {"observers": [bad]}})
        with self.assertRaises(ValueError):
            P.settings({"private_observers": {"observers": [{**base, "pubkey": FW_PK},
                                                            {"id": "other-obs", "pubkey": FW_PK.lower()}]}})


class TestEmissions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def scenario(self, **kw) -> Scenario:
        s = Scenario(self.root, **kw)
        self.addCleanup(s.close)
        return s

    def test_one_emission_heard_by_on8ar_and_heltec_is_one_emission_two_receptions(self):
        s = self.scenario()
        s.listen(T0, T0 + 6 * 3600)
        s.calibrate()
        raw, t = flood(1, ["bb22"]), T0 + 3 * 3600 + 0.4
        s.ref(raw, A, t + 0.1)
        s.heltec(raw, t + 0.2)
        res, _ = s.match()
        mine = [e for e in res["emissions"] if e["path"] == "bb22"]
        self.assertEqual(len(mine), 1)
        self.assertEqual((mine[0]["kind"], len(mine[0]["ref"]), len(mine[0]["private"])), ("shared", 1, 1))
        self.assertTrue(res["offsets"][HELTEC]["calibrated"])
        self.assertAlmostEqual(res["offsets"][HELTEC]["offset_s"], 2.4 + 0.5, delta=0.6)
        report = s.compare()
        counts, heltec = block(report)["counts"], block(report)["observers"][HELTEC]
        self.assertEqual(counts["with_private"]["emissions"], [counts["ref"]["emissions"]] * 2)
        self.assertEqual(counts["with_private"]["packets"], counts["ref"]["packets"])
        self.assertEqual(counts["with_private"]["receptions"], counts["ref"]["receptions"] + 31)
        self.assertEqual((heltec["classes"], heltec["not_heard_while_exposed"]), ({"shared": 31}, 0))
        self.assertEqual((heltec["receptions"], heltec["outside_exposure"]), (31, 0))

    def test_retransmission_and_later_resend_are_other_emissions_of_one_packet(self):
        s = self.scenario()
        s.listen(T0, T0 + 6 * 3600)
        s.calibrate()
        t = T0 + 3 * 3600 + 0.3
        original, relayed = flood(2, ["dd44"]), flood(2, ["dd44", "ee55"])
        s.ref(original, A, t)                     # ON8AR hears the first emission
        s.heltec(relayed, t + 1.5)                # the Heltec hears repeater ee55 retransmit it
        s.ref(original, B, t + 120)               # the same bytes, sent again two minutes later
        s.heltec(original, t + 120.2)
        res, _ = s.match()
        mine = sorted((e for e in res["emissions"] if e["hash"] == P.decoder.decode(original).hash), key=lambda e: e["t"])
        self.assertEqual([(e["path"], e["kind"]) for e in mine],
                         [("dd44", "ref_only"), ("dd44,ee55", "private_only"), ("dd44", "shared")])
        report = s.compare()
        counts, heltec = block(report)["counts"], block(report)["observers"][HELTEC]
        self.assertEqual(counts["with_private"]["emissions"], [counts["ref"]["emissions"] + 1] * 2)
        self.assertEqual(counts["with_private"]["packets"], counts["ref"]["packets"])     # one packet throughout
        self.assertEqual(heltec["classes"], {"shared": 31, "new_emission": 1})
        self.assertEqual(heltec["top_transmitters_without_ref"], [["ee55", 1]])
        # the first emission went unheard by the Heltec while it listened: a real miss
        self.assertEqual(heltec["not_heard_while_exposed"], 1)

    def test_mqtt_duplicate_changes_no_count(self):
        def run(times):
            root = self.root / str(times)
            root.mkdir()
            s = Scenario(root)
            self.addCleanup(s.close)
            s.listen(T0, T0 + 6 * 3600)
            s.calibrate()
            raw, t = flood(3, ["bb22"]), T0 + 3 * 3600 + 0.4
            s.ref(raw, A, t)
            outcome = s.heltec(raw, t + 0.2, times=times)
            s.heltec(flood(4, ["c0ff"]), t + 300, times=times)     # a packet only the Heltec heard
            return outcome, block(s.compare())

        (once, single), (twice, double) = run(1), run(2)
        self.assertEqual((once, twice), (["new"], ["new", "duplicate"]))
        self.assertEqual(double["counts"], single["counts"])
        self.assertEqual(double["observers"][HELTEC]["classes"], {"shared": 31, "new_packet": 1})
        self.assertEqual(single["counts"]["with_private"]["packets"], single["counts"]["ref"]["packets"] + 1)

    def test_offline_observer_provides_no_missed_receptions(self):
        s = self.scenario()
        s.listen(T0, T0 + 3 * 3600)
        s.calibrate()
        for i in range(5):                        # listening, not heard: misses
            s.ref(flood(100 + i, ["ff66"]), A, T0 + 2 * 3600 + 60 * i)
        s.now = T0 + 3 * 3600 + 90                # the collector dies: the broker publishes its will
        topic, will = s.pub.will()
        self.assertEqual(s.priv.ingest(topic, will, "mqtt:test", s.now), "new")
        for i in range(10):                       # offline: neither heard nor missed
            s.ref(flood(200 + i, ["ff66"]), A, T0 + 3.5 * 3600 + 60 * i)
        s.restart()                               # a new collector session an hour later
        s.listen(T0 + 4 * 3600, T0 + 6 * 3600)
        heltec = block(s.compare())["observers"][HELTEC]
        self.assertEqual(heltec["not_heard_while_exposed"], 5)
        self.assertEqual(heltec["ref_emissions_exposed"], 35)
        self.assertAlmostEqual(heltec["exposed_s"], 5 * 3600 - 30, delta=60)
        statuses = s.priv.statuses()[HELTEC]
        self.assertEqual(sum(1 for r in statuses if not r["listening"]), 1)

    def test_listening_observer_without_receptions_still_misses(self):
        s = self.scenario()
        s.listen(T0, T0 + 6 * 3600)
        for i in range(4):
            s.ref(flood(400 + i, ["ff66"]), A, T0 + 3600 + 60 * i)
        heltec = block(s.compare())["observers"][HELTEC]
        self.assertEqual((heltec["receptions"], heltec["not_heard_while_exposed"]), (0, 4))

    def test_identical_bytes_between_two_emissions_stay_unmatched(self):
        s = self.scenario()
        s.listen(T0, T0 + 6 * 3600)
        s.calibrate()
        raw, t = flood(5, ["ab12"]), float(int(T0 + 3 * 3600))
        s.ref(raw, A, t)                          # two transmitters with the same prefix, three seconds apart
        s.ref(raw, B, t + 3)
        s.heltec(raw, t + 1.5)
        res, _ = s.match()
        key = next(r["key"] for r in s.priv.receptions(t, t + 60))
        self.assertEqual(res["classes"][key]["class"], "ambiguous")
        self.assertEqual(sorted(e["kind"] for e in res["emissions"] if e["path"] == "ab12"), ["ref_only", "ref_only"])
        counts = block(s.compare())["counts"]
        ref_n = counts["ref"]["emissions"]
        self.assertEqual(counts["with_private"]["emissions"], [ref_n, ref_n + 1])

    def test_clock_offset_is_measured_before_any_match(self):
        s = self.scenario(offset=7.0)
        s.listen(T0, T0 + 6 * 3600)
        s.calibrate()
        raw, t = flood(6, ["bb22"]), T0 + 3 * 3600 + 0.4
        s.ref(raw, A, t)
        s.heltec(raw, t + 0.2)
        res, _ = s.match()
        self.assertAlmostEqual(res["offsets"][HELTEC]["offset_s"], 7.5, delta=0.6)
        self.assertEqual(Counter_(res["classes"]), {"shared": 31})

    def test_uncalibrated_clock_never_creates_emissions(self):
        s = self.scenario(offset=7.0)
        s.listen(T0, T0 + 6 * 3600)
        s.calibrate(n=5)
        raw, t = flood(7, ["bb22"]), T0 + 3 * 3600 + 0.4
        s.ref(raw, A, t)
        s.heltec(raw, t + 0.2)
        s.heltec(flood(8, ["c0ff"]), t + 300)     # never heard by ON8AR: new whatever the clock
        res, _ = s.match()
        self.assertFalse(res["offsets"][HELTEC]["calibrated"])
        self.assertEqual(Counter_(res["classes"]), {"ambiguous": 6, "new_packet": 1})
        self.assertEqual({c.get("reason") for c in res["classes"].values() if c["class"] == "ambiguous"},
                         {"uncalibrated_clock"})


def Counter_(classes: dict) -> dict:
    out = {}
    for c in classes.values():
        out[c["class"]] = out.get(c["class"], 0) + 1
    return out


class TestExposure(unittest.TestCase):
    def beat(self, ts, listening=True, session="s1", uptime=None, reasons=(), stall_s=None):
        return {"ts": ts, "listening": listening, "session": session, "interval_s": 30.0, "uptime_s": uptime,
                "reasons": list(reasons), "stall_s": stall_s}

    def test_exposure_needs_two_listening_heartbeats_of_one_session(self):
        rows = [self.beat(0), self.beat(30), self.beat(60, listening=False), self.beat(90), self.beat(120, session="s2"),
                self.beat(150, session="s2"), self.beat(400, session="s2")]
        self.assertEqual(P.exposure(rows), [(0, 30), (120, 150)])

    def test_radio_reboot_and_stalled_counter_cut_exposure(self):
        rows = [self.beat(0, uptime=1000), self.beat(30, uptime=1030), self.beat(60, uptime=10), self.beat(90, uptime=40)]
        self.assertEqual(P.exposure(rows), [(0, 30), (60, 90)])
        rows = [self.beat(t) for t in range(0, 1000, 30)] + [self.beat(1000, listening=False, reasons=["rx_stalled"], stall_s=600)]
        self.assertEqual(P.exposure(rows), [(0, 400)])
        self.assertTrue(P.exposed([(0, 30), (60, 90)], 75) and not P.exposed([(0, 30), (60, 90)], 45))


class TestComparison(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_split_is_reproducible_and_disjoint(self):
        start = int(T0 // DAY) * DAY
        one = P.make_split(start, start + 30 * DAY, "salt", 0.3, 24)
        self.assertEqual(one, P.make_split(start, start + 30 * DAY, "salt", 0.3, 24))
        self.assertFalse(set(one["train"]) & set(one["test"]))
        self.assertEqual(len(one["train"]) + len(one["test"]), 30)
        self.assertTrue(one["test"] and one["train"])
        self.assertNotEqual(one["test"], P.make_split(start, start + 30 * DAY, "other", 0.3, 24)["test"])

    def test_arms_hold_training_blocks_only(self):
        s = Scenario(self.root)
        self.addCleanup(s.close)
        day0, day1 = int(T0 // DAY), int(T0 // DAY) + 1
        for d in (0, 1):
            raw, t = flood(300 + d, ["bb22"]), T0 + d * DAY + 600
            s.ref(raw, A, t)
            s.heltec(raw, t + 0.2)
        s.mesh.commit()
        s.priv.commit()
        manifest = {"version": 1, "salt": "x", "test_fraction": 0.5, "block_hours": 24, "start": day0 * DAY,
                    "end": (day1 + 1) * DAY, "train": [day0], "test": [day1]}
        arms = P.build_arms(self.root / "mesh.db", s.priv, self.root / "arms", manifest, conf(), {HELTEC: 2.4})
        self.assertEqual((arms["ref"]["observations"], arms["with_private"]["observations"]), (1, 2))
        with closing(sqlite3.connect(arms["with_private"]["path"])) as c:
            rows = c.execute("SELECT observer, ts, source, ext_id FROM observations ORDER BY observer").fetchall()
            observer = c.execute("SELECT id, lat, lon FROM observers WHERE id=?", (HELTEC,)).fetchone()
        self.assertEqual([r[2] for r in rows], [ON8AR, f"private:{HELTEC}"])
        self.assertTrue(all(int(r[1] // DAY) == day0 for r in rows))
        self.assertAlmostEqual(rows[1][1], T0 + 600.2, places=3)     # on ON8AR's clock
        self.assertEqual(observer, (HELTEC, 50.84, 4.36))
        with closing(sqlite3.connect(arms["ref"]["path"])) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM observations WHERE source != ?", (ON8AR,)).fetchone()[0], 0)
        with self.assertRaises(FileExistsError):
            P.build_arms(self.root / "mesh.db", s.priv, self.root / "arms", manifest, conf(), {})

    def test_model_gain_needs_independent_held_out_points(self):
        manifest = P.make_split(T0, T0 + 30 * DAY, "salt", 0.5, 24)
        rng = Random(3)
        points = [{"block": b, "y": int(rng.random() < 0.7), "rx": A, "tx": B} for b in manifest["test"] for _ in range(40)]
        for p in points:
            p["p_ref"], p["p_private"] = 0.5, 0.8 if p["y"] else 0.4
        gain = P.model_gain(points, manifest, {HELTEC}, min_blocks=5, min_points=200)
        self.assertEqual(gain["status"], "measured")
        self.assertTrue(gain["improved"] and gain["ci95"][1] < 0)
        leak = points + [dict(points[0], block=manifest["train"][0])]
        self.assertIn("points-outside-held-out-blocks", P.model_gain(leak, manifest, {HELTEC}, min_blocks=5, min_points=200)["reasons"])
        own = points + [dict(points[0], rx=HELTEC)]
        self.assertEqual(P.model_gain(own, manifest, {HELTEC}, min_blocks=5, min_points=200)["reasons"],
                         ["target-involves-private-observer"])
        few = P.model_gain(points[:50], manifest, {HELTEC}, min_blocks=5, min_points=200)
        self.assertEqual((few["status"], few["reasons"]), ("not-measured", ["too-few-held-out-blocks", "too-few-points"]))


class TestDefaults(unittest.TestCase):
    def test_pilot_is_off_and_refuses_to_run(self):
        self.assertFalse(load_config(None)["private_observers"]["enabled"])
        self.assertFalse(P.settings(load_config(None))["enabled"])
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "mesh.db")
            for argv in (["private-ingest"], ["private-compare"], ["companion", "--publish", "--observer-id", HELTEC]):
                with self.assertRaises(SystemExit) as caught:
                    cli.main(["--db", db, *argv])
                self.assertIn("private_observers.enabled is false", str(caught.exception))
            self.assertFalse(Path(db).exists())

    def test_settings_refuse_street_receivers_and_node_like_ids(self):
        with self.assertRaises(ValueError):
            P.settings({"private_observers": {"observers": [{"id": HELTEC, "placement": "handheld"}]}})
        with self.assertRaises(ValueError):
            P.settings({"private_observers": {"observers": [{"id": "ab" * 32}]}})

    def test_example_config_has_no_secret_and_is_valid(self):
        path = Path(__file__).resolve().parent.parent / "private-observers.example.json"
        example = json.loads(path.read_text(encoding="utf-8"))
        s = P.settings(example)
        self.assertFalse(s["enabled"])
        self.assertNotIn("password", {k.lower() for k in s["broker"]})
        self.assertEqual({o["placement"] for o in s["observers"]}, {"fixed"})
        self.assertEqual(len(P.firmware_observers(s)), 1)


class FakeEvent:
    def __init__(self, payload, kind="ok"):
        self.payload, self.type = payload, kind


class FakeRadio:
    """Enough of meshcore.MeshCore for the collector: one RX frame when subscribed, statistics on demand."""

    def __init__(self, raw):
        self.raw, self.is_connected, self.self_info, self.sent_commands = raw, True, dict(RADIO), []
        self.commands = SimpleNamespace(
            get_stats_core=self._answer("core", {"uptime_secs": 600, "battery_mv": 4100}),
            get_stats_radio=self._answer("radio", {"noise_floor": -118, "rx_air_secs": 31}),
            get_stats_packets=self._answer("packets", {"recv": 12}),
            get_bat=self._answer("bat", {"level": 4100}))

    def _answer(self, name, payload):
        async def command():
            self.sent_commands.append(name)
            return FakeEvent(payload)
        return command

    def subscribe(self, kind, callback):
        callback(FakeEvent({"payload": self.raw, "raw_hex": "0cb4" + self.raw, "snr": -3.25, "rssi": -96}))

    async def disconnect(self):
        self.is_connected = False


class FakeMqttClient:
    def __init__(self, *args, **kwargs):
        self.args, self.kwargs, self.published, self.subscribed, self.will = args, kwargs, [], [], None
        self.on_loop_start = None

    def username_pw_set(self, *a):
        pass

    def tls_set(self, **kw):
        pass

    def will_set(self, topic, payload, qos, retain):
        self.will = (topic, payload, qos, retain)

    def max_queued_messages_set(self, n):
        pass

    def reconnect_delay_set(self, *a):
        pass

    def connect(self, *a, **kw):
        pass

    connect_async = connect

    def subscribe(self, topic, qos=0):
        self.subscribed.append((topic, qos))

    def loop_start(self):
        if self.on_loop_start:
            self.on_loop_start()

    def loop_stop(self):
        pass

    def disconnect(self):
        pass

    def publish(self, topic, payload, qos, retain):
        self.published.append((topic, json.loads(payload), qos, retain))
        return SimpleNamespace(wait_for_publish=lambda timeout=None: None)


def fake_paho(client):
    mqtt = SimpleNamespace(Client=lambda *a, **kw: _bind(client, a, kw), CallbackAPIVersion=SimpleNamespace(VERSION2=2))
    return {"paho": SimpleNamespace(mqtt=SimpleNamespace(client=mqtt)), "paho.mqtt": SimpleNamespace(client=mqtt),
            "paho.mqtt.client": mqtt}


def _bind(client, args, kwargs):
    client.args, client.kwargs = args, kwargs
    return client


class TestCollector(unittest.TestCase):
    def test_companion_publishes_receptions_and_heartbeats_without_touching_a_store(self):
        raw = flood(9, ["aa11"])
        radio = FakeRadio(raw)

        async def create_serial(port, baud, auto_reconnect=False):
            return radio

        meshcore = SimpleNamespace(EventType=SimpleNamespace(RX_LOG_DATA="rx", ERROR="error"),
                                   MeshCore=SimpleNamespace(create_serial=create_serial))
        client = FakeMqttClient()
        from meshinsight.sources.companion import run_companion_publisher
        settings = conf(broker={"host": "broker.test"}, heartbeat_s=1.0, radio="869.618,62.5,8,8")
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"meshcore": meshcore, **fake_paho(client)}):
            counts = run_companion_publisher(settings, HELTEC, port="/dev/null", duration_s=0.01)
            self.assertEqual(list(Path(tmp).iterdir()), [])
        kinds = [(m["kind"], m.get("state")) for _, m, _, _ in client.published]
        self.assertEqual(kinds, [("rx", None), ("status", "listening"), ("status", "offline")])
        self.assertEqual(client.published[0][1]["raw"], raw)
        self.assertEqual(client.will[0], f"brumesh/private/{HELTEC}/status")
        self.assertEqual((counts["rx"], counts["rejected"]), (1, 0))
        # only local commands reached the radio: statistics, never a transmission
        self.assertEqual(sorted(set(radio.sent_commands)), ["core", "packets", "radio"])


if __name__ == "__main__":
    unittest.main()
