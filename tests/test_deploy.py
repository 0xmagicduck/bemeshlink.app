import re
import unittest
from pathlib import Path

from tests import nokey  # noqa: F401
from meshinsight.api import forwarded_client
from meshinsight.belgium import DOMAIN, REGIONS
from meshinsight.render import ESPTOOL, MAP_ASSETS, WEB

DEPLOY = Path(__file__).resolve().parent.parent / "deploy" / "digitalocean"


class RelayCaddyfileTest(unittest.TestCase):
    def test_edge_relays_every_public_host(self):
        text = (DEPLOY / "Caddyfile.edge").read_text(encoding="utf-8")
        served = set(re.findall(r"^([a-z0-9-]+\.[a-z.]+),?(?: \{)?$", text, re.MULTILINE))
        self.assertEqual(served, {f"{region['host']}.{DOMAIN}" for region in REGIONS.values()})

    def test_origins_share_the_snippets(self):
        for name in ("Caddyfile", "Caddyfile.home"):
            with self.subTest(name=name):
                text = (DEPLOY / name).read_text(encoding="utf-8")
                self.assertIn("import mesh.caddy", text)
                self.assertIn("import /etc/caddy/brumesh-regions/*.caddy", text)
                self.assertNotIn("(mesh-dashboard)", text)
        self.assertIn("(mesh-dashboard)", (DEPLOY / "mesh.caddy").read_text(encoding="utf-8"))

    def test_home_origin_serves_plain_http_on_the_tunnel_only(self):
        text = (DEPLOY / "Caddyfile.home").read_text(encoding="utf-8")
        self.assertIn("default_bind 10.77.0.2", text)
        self.assertIn(f"http://brumesh.{DOMAIN} {{", text)

    def test_dashboard_loads_its_map_library_from_the_origin(self):
        text = (DEPLOY / "mesh.caddy").read_text(encoding="utf-8")
        self.assertRegex(text, r"@public path [^\n]* /vendor/\*\n")
        # the basemap lives outside the site (a tmpfs at home) and start.sh mounts it where Caddy looks
        self.assertIn("handle_path /tiles/* {\n\t\troot * /srv/basemap", text)
        self.assertIn("dst=/srv/basemap,readonly", (DEPLOY.parent / "home" / "start.sh").read_text(encoding="utf-8"))
        self.assertIn("script-src 'self' 'unsafe-inline';", text)
        self.assertIn("worker-src 'self';", text)        # MapLibre's CSP build: a worker file, never blob:
        self.assertIn("media-src 'self';", text)         # the film of the join view
        for path in MAP_ASSETS.values():
            self.assertTrue((WEB / path).is_file(), path)

    def test_a_clean_address_with_a_slash_is_redirected(self):
        text = (DEPLOY / "mesh.caddy").read_text(encoding="utf-8")
        slash = re.compile(re.search(r"@slash path_regexp slash (\S+)\n\tredir @slash /\{re\.slash\.1\} 308", text)[1])
        for path in ("/nl/", "/statut/", "/workers/", "/privacy/"):
            self.assertRegex(path, slash)
        for path in ("/", "/nl", "/api/v1/", "/relais/", "/tiles/"):
            self.assertNotRegex(path, slash)

    def test_only_versioned_files_are_cached_for_good(self):
        text = (DEPLOY / "mesh.caddy").read_text(encoding="utf-8")
        self.assertIn('header @vendor Cache-Control "public, max-age=31536000, immutable"', text)
        # with `file`: a missing one must not answer an immutable 404
        versioned = re.compile(re.search(r"@vendor \{\s+path_regexp (\S+)\s+file\s+\}", text)[1])
        for path in (*MAP_ASSETS.values(), ESPTOOL, "vendor/depth-1.0123456789ab.js"):
            self.assertRegex("/" + path, versioned)
        for name in ("leaflet.js", "leaflet.css", "archivo.woff2", "film.mp4", "film-1.mp4.txt"):   # a change keeps their name
            self.assertNotRegex(f"/vendor/{name}", versioned)

    def test_the_home_snapshot_holds_nothing_the_previous_image_refuses(self):
        # its restore stops on a file it does not know; refresh_dashboard writes this one again at start
        self.assertNotIn("dashboard.v2.json", (DEPLOY.parent / "home" / "artifacts.py").read_text(encoding="utf-8").split("PUBLIC = ")[1])

    def test_firmware_releases_are_served_outside_the_site(self):
        text = (DEPLOY / "mesh.caddy").read_text(encoding="utf-8")
        self.assertIn("handle_path /firmware/* {\n\t\troot * /srv/firmware", text)
        self.assertIn("header @manifest Cache-Control no-cache", text)
        # a missing image must not answer an immutable 404 (the edge cached one for 0.4.0)
        self.assertIn("@image {\n\t\t\tpath *.bin\n\t\t\tfile\n\t\t}", text)
        self.assertIn("dst=/srv/firmware,readonly", (DEPLOY.parent / "home" / "start.sh").read_text(encoding="utf-8"))

    def test_origin_trusts_the_relay_for_the_visitor_address(self):
        text = (DEPLOY / "mesh.caddy").read_text(encoding="utf-8")
        self.assertIn("trusted_proxies 10.77.0.1/32", text)


class ForwardedClientTest(unittest.TestCase):
    """The wardriving rate limit keys on this address."""

    def test_public_droplet_forwards_the_visitor(self):
        self.assertEqual(forwarded_client("81.240.0.9"), "81.240.0.9")

    def test_relay_hop_is_skipped(self):
        self.assertEqual(forwarded_client("81.240.0.9, 10.77.0.1"), "81.240.0.9")
        self.assertEqual(forwarded_client("2a02:a03f::1, 10.77.0.1"), "2a02:a03f::1")

    def test_only_private_hops_fall_back_to_the_last(self):
        self.assertEqual(forwarded_client("10.0.1.4, 10.77.0.1"), "10.77.0.1")
        self.assertEqual(forwarded_client(" , "), "")

    def test_garbage_entries_are_ignored(self):
        self.assertEqual(forwarded_client("8.8.8.8, unknown"), "8.8.8.8")


if __name__ == "__main__":
    unittest.main()


class PrivateObserversDeployTest(unittest.TestCase):
    """The private observers pilot ships off: install.sh never enables the ingest, the broker is loopback only."""

    def test_ingest_unit_is_installed_but_never_enabled(self):
        install = (DEPLOY / "install.sh").read_text(encoding="utf-8")
        self.assertNotIn("enable brumesh-private", install)
        self.assertNotIn("enable --now brumesh-private", install)
        self.assertIn("systemctl try-restart brumesh-private-ingest.service", install)
        unit = (DEPLOY / "brumesh-private-ingest.service").read_text(encoding="utf-8")
        self.assertIn("ConditionPathExists=/etc/brumesh/private.env", unit)
        self.assertIn("EnvironmentFile=/etc/brumesh/private.env", unit)
        self.assertIn("ProtectSystem=strict", unit)
        self.assertIn("private-ingest --private-db /srv/brumesh/data/private.db", unit)

    def test_broker_listens_on_the_loopback_behind_caddy(self):
        script = (DEPLOY / "private-broker.sh").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^listener .*$", script, re.M), ["listener 1883 127.0.0.1", "listener 9001 127.0.0.1"])
        self.assertIn("allow_anonymous false", script)
        self.assertIn("acl_file", script)
        self.assertRegex((DEPLOY / "mesh.caddy").read_text(encoding="utf-8"),
                         r"\(mesh-private-mqtt\) \{\s*handle /mqtt \{\s*reverse_proxy 127\.0\.0\.1:9001")
        for name in ("Caddyfile", "Caddyfile.home"):
            self.assertIn("import mesh-private-mqtt", (DEPLOY / name).read_text(encoding="utf-8"))


class StreetScanDeployTest(unittest.TestCase):
    """The street scan pilot ships off: units installed, never enabled, keys outside the repository."""

    def test_units_are_installed_but_never_enabled(self):
        install = (DEPLOY / "install.sh").read_text(encoding="utf-8")
        self.assertNotIn("enable brumesh-scan", install)
        self.assertNotIn("enable --now brumesh-scan", install)
        for name in ("brumesh-scan-worker.service", "brumesh-scan-cleanup.service"):
            unit = (DEPLOY / name).read_text(encoding="utf-8")
            self.assertIn("ConditionPathExists=/etc/brumesh/scan.env", unit)
            self.assertIn("ProtectSystem=strict", unit)
        worker = (DEPLOY / "brumesh-scan-worker.service").read_text(encoding="utf-8")
        self.assertIn("Nice=19", worker)
        self.assertIn("MemoryMax=", worker)

    def test_api_and_caddy(self):
        api = (DEPLOY / "brumesh-api.service").read_text(encoding="utf-8")
        self.assertIn("EnvironmentFile=-/etc/brumesh/scan.env", api)
        self.assertIn("$BRUMESH_SCAN_ARGS", api)
        self.assertIn("--region-code be-bru", api)
        self.assertIn("--scan-admin", api)                   # the private viewer: brumesh only, never the regional units
        self.assertNotIn("--scan-admin", (DEPLOY / "brumesh-region-api@.service").read_text(encoding="utf-8"))          # scans on brumesh are checked against Brussels and labelled so
        caddy = (DEPLOY / "mesh.caddy").read_text(encoding="utf-8")
        self.assertIn("@not_scan not path /scan.html /scan.en.html", caddy)
        self.assertIn("header @not_scan Content-Security-Policy", caddy)
        self.assertNotIn("?Content-Security-Policy", caddy)          # needs Caddy 2.7; the origins run 2.6.2
        self.assertRegex(caddy, r"@api path [^\n]*/scan\.html /scan\.en\.html /scan-viewer\.html")

    def test_examples_hold_no_secret(self):
        env = (DEPLOY / "scan.env.example").read_text(encoding="utf-8")
        self.assertRegex(env, r"MESHINSIGHT_SCAN_KEY_ID=\n")
        self.assertRegex(env, r"MESHINSIGHT_SCAN_SECRET=\n")
        self.assertRegex(env, r"MESHINSIGHT_SCAN_ADMIN_TOKEN=\n")
        import json
        cfg = json.loads((DEPLOY / "scan-config.example.json").read_text(encoding="utf-8"))["street_scan"]
        self.assertNotIn("key", json.dumps(cfg).lower().replace("keys", ""))
        cors = (DEPLOY / "scan-cors.xml").read_text(encoding="utf-8")
        self.assertIn("<AllowedMethod>PUT</AllowedMethod>", cors)
        self.assertNotIn("<AllowedOrigin>*</AllowedOrigin>", cors)


class StreetScanEveryDashboardTest(unittest.TestCase):
    """The scan page works on every Belgian dashboard: one CORS origin per instance, one queue."""

    def test_cors_lists_every_dashboard_origin(self):
        import re
        from meshinsight.belgium import origin
        cors = (DEPLOY / "scan-cors.xml").read_text(encoding="utf-8")
        rules = re.findall(r"<CORSRule>(.*?)</CORSRule>", cors, re.S)
        origins = [re.findall(r"<AllowedOrigin>([^<]+)</AllowedOrigin>", r) for r in rules]
        methods = [re.findall(r"<AllowedMethod>([^<]+)</AllowedMethod>", r) for r in rules]
        every = [o for os_ in origins for o in os_]
        # Spaces applies the first rule whose origin matches: each origin in exactly one rule
        self.assertEqual(every, [origin("be")])
        self.assertTrue(all("PUT" in m for m in methods))
        # the private viewer reads from the national origin
        self.assertEqual([o for os_, m in zip(origins, methods) if "GET" in m for o in os_], ["https://bemeshlink.app"])
        self.assertEqual({x for m in methods for x in m}, {"PUT", "GET"})

    def test_regional_apis_read_the_scan_keys_and_their_region(self):
        unit = (DEPLOY / "brumesh-region-api@.service").read_text(encoding="utf-8")
        self.assertIn("EnvironmentFile=-/etc/brumesh/scan.env", unit)
        self.assertIn("--region-code %i $BRUMESH_SCAN_ARGS", unit)
        self.assertIn("--config /etc/brumesh/config.json serve", unit)
        self.assertIn("ReadWritePaths=-/srv/brumesh/scan", unit)

    def test_one_queue_outside_the_radio_data(self):
        env = (DEPLOY / "scan.env.example").read_text(encoding="utf-8")
        self.assertIn("--scan-db /srv/brumesh/scan/scan.db", env)
        for name in ("brumesh-scan-worker.service", "brumesh-scan-cleanup.service"):
            self.assertIn("--scan-db /srv/brumesh/scan/scan.db", (DEPLOY / name).read_text(encoding="utf-8"))
        self.assertIn('install -d -o brumesh -g caddy -m 0700 "$ROOT/scan"', (DEPLOY / "install.sh").read_text(encoding="utf-8"))
        self.assertIn("ReadWritePaths=/srv/brumesh/data /srv/brumesh/scan", (DEPLOY / "brumesh-api.service").read_text(encoding="utf-8"))
