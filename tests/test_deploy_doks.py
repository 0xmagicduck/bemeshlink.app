import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from tests import nokey  # noqa: F401
from deploy.doks import modal_prune, runtime
from deploy.doks.bootstrap import state
from meshinsight import recon
from meshinsight.archive import restore, snapshot


class DoksTests(unittest.TestCase):
    def test_home_tunnel_serves_national_site_and_mqtt_host(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runtime, 'GENERATED', Path(tmp)):
            runtime.caddy(tunnel=True)
            caddyfile = (Path(tmp) / 'Caddyfile').read_text()
            self.assertIn('Sitemap: https://bemeshlink.app/sitemap.xml', (Path(tmp) / 'robots.txt').read_text())
            self.assertIn('<loc>https://bemeshlink.app/en</loc>', (Path(tmp) / 'sitemap.xml').read_text())
            self.assertIn('<loc>https://bemeshlink.app/solar.nl.html</loc>', (Path(tmp) / 'sitemap.xml').read_text())
        sites = [line for line in caddyfile.splitlines() if line.startswith('http://')]
        self.assertEqual(sites, ['http://bemeshlink.app:8780 {', 'http://mqtt.bemeshlink.app:8780 {'])
        mqtt_site = caddyfile.partition(sites[1])[2]
        self.assertIn('import mesh-private-mqtt', mqtt_site)
        self.assertIn('respond 404', mqtt_site)
        self.assertNotIn('file_server', mqtt_site)
        self.assertIn('import mesh-private-mqtt', caddyfile)
        self.assertIn('handle_errors 404', caddyfile.partition(sites[1])[0])

    def test_caddy_never_logs_the_request(self):
        # a visitor who leaves during the live stream is a warning, with address, URL and headers unless filtered
        for tunnel in (True, False):
            with tempfile.TemporaryDirectory() as tmp, patch.object(runtime, 'GENERATED', Path(tmp)):
                runtime.caddy(tunnel=tunnel)
                options = (Path(tmp) / 'Caddyfile').read_text().partition('\n}\n')[0]
            self.assertRegex(options, r'(?s)^\{\n\tlog \{\s+format filter \{\s+wrap json\s+fields \{\s+request delete')

    def test_restart_publishes_the_map_library_with_the_page(self):
        from meshinsight.render import ESPTOOL, FLASH_PAGES, MAP_ASSETS, PRIVACY_PAGES, SOLAR_PAGES, TROPO_PAGES
        with tempfile.TemporaryDirectory() as tmp, patch.object(runtime, 'ROOT', Path(tmp)), \
                patch('meshinsight.render.render', lambda report, path, lang='fr', ask=False, support=False: path.write_text(lang)):
            folder = runtime.site('be')
            folder.mkdir(parents=True)
            (folder / 'report.json').write_text('{"meta": {"region": {}}}')
            runtime.refresh_dashboard()
            for name in ('dashboard.json', 'dashboard.v2.json', 'index.html', 'index.nl.html', 'index.en.html', *MAP_ASSETS.values(), ESPTOOL, *FLASH_PAGES.values(),
                         *SOLAR_PAGES.values(), *PRIVACY_PAGES.values()):
                self.assertTrue((folder / name).is_file(), name)
            self.assertFalse((folder / 'tropo.html').exists())
            (Path(tmp) / 'config.json').write_text('{"tropo": {"enabled": true}}')
            with patch.object(runtime, 'CONFIG', Path(tmp) / 'config.json'):
                runtime.refresh_dashboard()
            for page in TROPO_PAGES.values():
                self.assertTrue((folder / page).is_file(), page)

    def test_modal_prune_keeps_recent_releases_of_each_family(self):
        def app(i, name, created, state='deployed'):
            return {'app_id': f'ap-{i}', 'description': name, 'state': state, 'created_at': created}
        apps = [app(1, 'brumesh-learned-aaaaaaaaaaaa', '2026-12-01 10:00:00+00:00'),
                app(2, 'brumesh-learned-bbbbbbbbbbbb', '2026-12-02 10:00:00+00:00'),
                app(3, 'brumesh-learned-cccccccccccc', '2026-12-03 10:00:00+00:00'),
                app(4, 'brumesh-learned-dddddddddddd', '2026-12-04 10:00:00+00:00', 'stopped'),
                app(5, 'brumesh-learned', '2026-11-01 10:00:00+00:00'),
                app(6, 'brumesh-scan-aaaaaaaaaaaa', '2026-12-01 10:00:00+00:00'),
                app(7, 'brumesh-scan-cccccccccccc', '2026-12-03 10:00:00+00:00')]
        # A rollback redeploys an older commit: it stays even when it is not the newest.
        self.assertEqual(modal_prune.stale(apps, ['brumesh-learned-aaaaaaaaaaaa', 'brumesh-scan-aaaaaaaaaaaa'], 2),
                         ['ap-2'])
        self.assertEqual(modal_prune.stale(apps, ['brumesh-learned-cccccccccccc'], 1), ['ap-2', 'ap-1'])
        with self.assertRaises(ValueError):
            modal_prune.stale(apps, ['brumesh-learned-dddddddddddd'], 2)

    def test_state_transfer_keeps_committed_wal_and_ignores_scan_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'data').mkdir()
            (root / 'scan/cache').mkdir(parents=True)
            (root / 'scan/cache/model').touch()
            (root / 'mqtt').mkdir()
            (root / 'mqtt/mosquitto.db').write_bytes(b'mosquitto persistence\x00')
            with closing(sqlite3.connect(root / 'data/mesh.db')) as db:
                db.execute('PRAGMA journal_mode=wal')
                db.execute('CREATE TABLE test (value TEXT)')
                db.execute("INSERT INTO test VALUES ('réception')")
                db.commit()
                state.export(root, root / 'state.tar.gz')
            state.stage(root / 'state.tar.gz', root / 'restore')
            with closing(sqlite3.connect(root / 'restore/data/mesh.db')) as db:
                self.assertEqual(db.execute('SELECT value FROM test').fetchall(), [('réception',)])
            self.assertFalse((root / 'restore/scan/cache/model').exists())
            self.assertEqual((root / 'restore/mqtt/mosquitto.db').read_bytes(), b'mosquitto persistence\x00')

    def test_auxiliary_archives_restore_each_supported_database(self):
        for names in (('subscriptions',), ('receptions', 'heartbeats', 'observers', 'counters'),
                      ('meta', 'scans', 'images', 'events', 'artifacts')):
            with self.subTest(tables=names), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                with closing(sqlite3.connect(root / 'source.db')) as db:
                    for table in names:
                        db.execute(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY)')
                    db.commit()
                info = snapshot(root / 'source.db', root / 'archive')
                self.assertEqual(info['counts'], dict.fromkeys(names, 0))
                self.assertEqual(restore(root / 'archive', root / 'restored.db'), info)

    def test_scan_required_modal_failure_never_runs_local_reconstruction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            positions, output = root / 'positions.json', root / 'result.json'
            positions.write_text(json.dumps([{'idx': i} for i in range(8)]))
            privacy = {'images': [{'name': f'{i:04d}.jpg', 'ok': True} for i in range(8)]}
            with patch.object(recon, 'blur', return_value=privacy), patch.object(recon, 'remote', return_value=None), \
                    patch.object(recon, 'reconstruct') as local:
                result = recon.main(['--remote', 'modal', '--require-remote', '--blur-device', 'cpu',
                                     '--blur-python', '/opt/python', '--models', tmp, tmp, str(positions), str(output)])
            local.assert_not_called()
            self.assertEqual(result, 0)
            self.assertEqual(json.loads(output.read_text())['status'], 'remote-failed')
