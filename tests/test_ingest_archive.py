import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meshinsight.analysis import Analyzer
from meshinsight.archive import restore, snapshot
from meshinsight.config import load_config
from meshinsight.sources.corescope import CoreScopeSource, epoch_to_iso, iso_to_epoch
from meshinsight.store import Store

FIXTURE = Path(__file__).parent / 'fixtures' / 'corescope_sample.json'


class TestIngestion(unittest.TestCase):
    def test_time_roundtrip_preserves_subseconds(self):
        epoch = iso_to_epoch('2026-12-01T10:00:03.250Z')
        self.assertEqual(iso_to_epoch(epoch_to_iso(epoch)), epoch)

    def test_offset_keeps_repeated_hash_and_cursor_moves_after_success(self):
        row = json.loads(FIXTURE.read_text())[0]
        row['first_seen'] = row['observations'][0]['timestamp']
        since = iso_to_epoch(row['first_seen']) - 10
        pages = []
        for i in range(2):
            pages.append({'limit': 1, 'total': 2, 'packets': [{**row, 'id': i + 1, 'observation_count': 1,
                          'observations': [{**row['observations'][0], 'id': i + 10, 'direction': 'rx'}]}]})
        with tempfile.TemporaryDirectory() as tmp:
            st = Store(Path(tmp) / 'mesh.db', verify_signatures=False)
            source = CoreScopeSource('https://example.test', page_size=20, polite_delay=0, verbose=False)
            with patch.object(source, '_get', side_effect=pages) as get:
                stats = source.fetch_window(st, since, since + 20, cursor_key='cursor')
                self.assertEqual([x.args[1]['offset'] for x in get.call_args_list], [0, 1])
            self.assertEqual((stats['observations'], stats['new_packets']), (2, 1))
            self.assertEqual(st.get_cursor('cursor'), str(since + 20))
            with patch.object(source, '_get', side_effect=[pages[0], RuntimeError('upstream')]):
                with self.assertRaises(RuntimeError):
                    source.fetch_window(st, since, since + 30, cursor_key='cursor')
            self.assertEqual(st.get_cursor('cursor'), str(since + 20))
            st.close()

    def test_per_observation_radio_and_direction(self):
        row = json.loads(FIXTURE.read_text())[0]
        with tempfile.TemporaryDirectory() as tmp:
            st = Store(Path(tmp) / 'mesh.db', verify_signatures=False)
            st.upsert_observer({'id': 'o', 'radio': '433.65,62.5,8,8'}, 'test')
            for i, (radio, direction) in enumerate([
                ('869.618,62.5,8,8', 'rx'), ('433.65,62.5,8,8', 'rx'), ('869.618,62.5,8,8', 'tx'),
            ]):
                st.ingest(row['raw_hex'], 'o', 100 + i, -3, -107, 'test', radio=radio,
                          ext_id=str(i), direction=direction)
            st.commit()
            an = Analyzer(st, load_config(None), now=200)
            an.load()
            self.assertEqual(an.n_obs, 1)
            self.assertEqual(an.n_excluded, {'off_preset': 1, 'tx': 1})
            self.assertEqual(st.conn.execute('SELECT count(*) FROM observations').fetchone()[0], 3)
            st.close()


class TestArchive(unittest.TestCase):
    def test_wal_restore_and_checksum(self):
        row = json.loads(FIXTURE.read_text())[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st = Store(root / 'src.db', verify_signatures=False)
            st.ingest(row['raw_hex'], 'o', 123, -3, -103, 'test')
            st.commit()
            info = snapshot(st.path, root / 'archive')
            st.close()
            self.assertEqual(info['counts']['observations'], 1)
            self.assertEqual(restore(root / 'archive', root / 'restored.db'), info)
            with self.assertRaises(FileExistsError):
                restore(root / 'archive', root / 'restored.db')
            with (root / 'archive/mesh.sqlite3.gz').open('ab') as gz:
                gz.write(b'corrupted')
            with self.assertRaises(ValueError):
                restore(root / 'archive', root / 'corrupt.db')
            self.assertFalse((root / 'corrupt.db').exists())
