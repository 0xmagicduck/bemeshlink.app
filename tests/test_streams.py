import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from meshinsight.sources.jsonl import import_jsonl
from meshinsight.sources.mqtt import run_mqtt
from meshinsight.store import Store


class TestStreams(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root / "mesh.db")
        self.addCleanup(self.store.close)
        fixture = Path(__file__).parent / "fixtures" / "corescope_sample.json"
        self.record = {"raw": json.loads(fixture.read_text())[0]["raw_hex"], "ts": 0, "direction": "TX"}

    def test_import_continues_after_bad_record_and_preserves_metadata(self):
        path = self.root / "packets.jsonl"
        path.write_text("null\n" + json.dumps(self.record))
        self.assertEqual(import_jsonl(self.store, path), (1, 1))
        row = self.store.conn.execute("SELECT ts, direction FROM observations").fetchone()
        self.assertEqual(tuple(row), (0, "tx"))

    def test_mqtt_callback_from_network_thread(self):
        client = Mock()
        mqtt = Mock()
        mqtt.Client.return_value = client
        msg = SimpleNamespace(topic="meshcore/BRU/abc/packets", payload=json.dumps(self.record).encode(), retain=False)

        def deliver():
            thread = threading.Thread(target=client.on_message, args=(client, None, msg))
            thread.start()
            thread.join()

        client.loop_start.side_effect = deliver
        modules = {"paho": SimpleNamespace(mqtt=SimpleNamespace(client=mqtt)),
                   "paho.mqtt": SimpleNamespace(client=mqtt), "paho.mqtt.client": mqtt}
        with patch.dict(sys.modules, modules):
            self.assertEqual(run_mqtt(self.store, "local", duration_s=0), 1)
        row = self.store.conn.execute("SELECT id, iata, last_seen FROM observers").fetchone()
        self.assertEqual(tuple(row)[:2], ("abc", "BRU"))
        self.assertAlmostEqual(row["last_seen"], time.time(), delta=60)   # the clock of 1970 is not believed
