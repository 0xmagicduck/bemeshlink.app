import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import nokey  # noqa: F401
from meshinsight import team, telegram
from meshinsight.api import forwarded_client
from meshinsight.belgium import DOMAIN, REGIONS
from meshinsight.render import ESPTOOL, MAP_ASSETS, WEB
from meshinsight.team import google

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
        self.assertIn("media-src 'self' blob:;", text)   # the film of the join view, the camera of the 3D scanner
        for path in MAP_ASSETS.values():
            self.assertTrue((WEB / path).is_file(), path)

    def test_a_clean_address_with_a_slash_is_redirected(self):
        text = (DEPLOY / "mesh.caddy").read_text(encoding="utf-8")
        slash = re.compile(re.search(r"@slash path_regexp slash (\S+)\n\tredir @slash /\{re\.slash\.1\}\{\?query\} 308", text)[1])
        for path in ("/nl/", "/statut/", "/rejoindre/", "/workers/", "/privacy/"):
            self.assertRegex(path, slash)
        for path in ("/", "/nl", "/api/v1/", "/relais/", "/tiles/"):
            self.assertNotRegex(path, slash)

    def test_the_raw_data_is_not_listed_by_search_engines(self):
        text = (DEPLOY / "mesh.caddy").read_text(encoding="utf-8")
        self.assertIn("header @data X-Robots-Tag noindex", text)
        data = re.search(r"@data path ([^\n]+)", text)[1].split()
        public = re.search(r"@public path ([^\n]+)", text)[1].split()
        self.assertEqual({path for path in public if path.endswith(".json")} - set(data), {"/tropo.json"})      # which names no node
        self.assertIn("/api/v1/*", data)

    def test_only_versioned_files_are_cached_for_good(self):
        text = (DEPLOY / "mesh.caddy").read_text(encoding="utf-8")
        self.assertIn('header @vendor Cache-Control "public, max-age=31536000, immutable"', text)
        # with `file`: a missing one must not answer an immutable 404
        versioned = re.compile(re.search(r"@vendor \{\s+path_regexp (\S+)\s+file\s+\}", text)[1])
        for path in (*MAP_ASSETS.values(), ESPTOOL, "vendor/depth-1.0123456789ab.js"):
            self.assertRegex("/" + path, versioned)
        for name in ("leaflet.js", "leaflet.css", "archivo.woff2", "film.mp4", "film-1.mp4.txt"):   # a change keeps their name
            self.assertNotRegex(f"/vendor/{name}", versioned)

    def test_a_secret_file_is_mounted_in_production_only_and_only_where_it_is(self):
        with tempfile.TemporaryDirectory() as folder:
            docker = Path(folder, "docker")
            docker.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
            docker.chmod(0o755)
            environ = {**os.environ, "PATH": f"{folder}:{os.environ['PATH']}", "BRUMESH_HOME_CONFIG": folder, "BRUMESH_HOME_IMAGE": "image"}
            mounted = lambda mode: set(re.findall(r"dst=/etc/brumesh/(\w+\.key),readonly", subprocess.run(
                ["sh", str(DEPLOY.parent / "home" / "start.sh"), mode], env=environ, capture_output=True, text=True, check=True, timeout=30).stdout))
            self.assertEqual(mounted("production"), set())
            for path in (team.PASSWORD_FILE, team.PHONE_FILE, google.KEY_FILE, telegram.KEY_FILE, "tunnel.key"):
                Path(folder, Path(path).name).touch()
            self.assertEqual((mounted("production"), mounted("rehearsal")), ({"mail.key", "phone.key", "google.key", "telegram.key", "tunnel.key"}, set()))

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


class SitePolicyTest(unittest.TestCase):
    """Caddy gives every page the site's policy, except the pages that send their own."""

    def test_the_control_room_and_the_community_pages_keep_their_own_policy(self):
        from meshinsight.compute import community, service
        caddy = (DEPLOY / "mesh.caddy").read_text(encoding="utf-8")
        exempt = re.search(r"@site_policy not path ([^\n]*)", caddy)[1].split()
        self.assertIn("header @site_policy Content-Security-Policy", caddy)
        self.assertNotIn("?Content-Security-Policy", caddy)          # needs Caddy 2.7; the origins run 2.6.2
        for path in (service.ADMIN, service.ADMIN + "/*", service.INSTALL, *community.PAGES, "/community.css", "/community.js"):
            self.assertIn(path, exempt)
