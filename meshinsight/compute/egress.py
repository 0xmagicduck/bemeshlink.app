"""CONNECT relay for an isolated worker network, restricted to two public HTTPS hosts."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import os
import re
import select
import socket
from urllib.parse import urlsplit


def reachable(ip, private=False):
    """A public address, or for the Space a private one: inside DigitalOcean, the resolver answers
    the Spaces endpoint with an address of the provider's network (10.x). The worker still checks
    the Space's TLS certificate through the tunnel, so the address cannot impersonate it."""
    if ip.is_multicast or ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_reserved:
        return False
    return ip.is_global or (private and ip.version == 4 and ip in ipaddress.ip_network("10.0.0.0/8"))


def public_connection(host, private=False):
    for family, kind, proto, _, address in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(address[0])
        if not reachable(ip, private):
            continue
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(15)
            sock.connect(address)
            return sock
        except OSError:
            sock.close()
    raise OSError("No reachable public address")


class Relay(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def do_CONNECT(self):
        host = self.path.lower().removesuffix(":443")
        if self.path.lower() != host + ":443" or host not in self.server.allowed:
            self.send_error(403)
            return
        try:
            upstream = public_connection(host, private=host == self.server.space)
        except OSError:
            self.send_error(502)
            return
        with upstream:
            self.send_response(200, "Connection Established")
            self.end_headers()
            peers = {self.connection: upstream, upstream: self.connection}
            try:
                while True:
                    readable, _, _ = select.select(list(peers), [], [], 30)
                    if not readable:
                        break
                    for source in readable:
                        data = source.recv(65536)
                        if not data:
                            return
                        peers[source].sendall(data)
            except OSError:
                return

    def log_message(self, *_):
        pass


def main():
    origin = urlsplit(os.environ["BEMESH_WORKER_ORIGIN"])
    spaces = os.environ["BEMESH_WORKER_SPACE_HOST"]
    if origin.scheme != "https" or origin.port not in (443, None) or origin.hostname is None:
        raise SystemExit("Une origine HTTPS publique sur le port 443 est requise")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]+\.digitaloceanspaces\.com", spaces):
        raise SystemExit("L’hôte exact du Space DigitalOcean est requis")
    with ThreadingHTTPServer(("0.0.0.0", 3128), Relay) as server:
        server.allowed, server.space = {origin.hostname, spaces}, spaces
        server.serve_forever()


if __name__ == "__main__":
    main()
