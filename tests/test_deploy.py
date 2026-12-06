import re
import unittest
from pathlib import Path

from meshinsight.api import forwarded_client
from meshinsight.belgium import DOMAIN, REGIONS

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
