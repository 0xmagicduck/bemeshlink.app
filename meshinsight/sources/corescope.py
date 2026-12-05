"""CoreScope (e.g. analyzer.on8ar.eu) as a *raw* packet feed.

Only raw evidence is taken: ``raw_hex``, per-observation path, SNR, RSSI,
timestamp and observer id. Every packet is re-decoded locally and its hash is
recomputed and checked against the server's. CoreScope's derived fields
(resolved paths, relay counts, scores, "last heard") are ignored on purpose.

Optionally ``seed_nodes`` imports the node directory (name/role/location only)
so that hop prefixes can be resolved before we have heard every node's
advert ourselves; our own decoded adverts always take precedence.
"""
from __future__ import annotations

import gzip
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from .. import __version__
from ..decoder import DecodeError
from ..store import Store

USER_AGENT = f"meshinsight/{__version__} (+https://github.com/; packet-level mesh health analysis)"
ROLE_TO_ADV = {"companion": 1, "chat": 1, "repeater": 2, "room": 3, "sensor": 4}


def iso_to_epoch(s) -> float | None:
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return (s / 1000.0 if s > 1e12 else float(s)) if math.isfinite(s) else None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return None


def epoch_to_iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


class CoreScopeSource:
    def __init__(self, base_url: str, name: str | None = None, timeout: int = 90, page_size: int = 5000,
                 polite_delay: float = 0.5, verbose: bool = True):
        self.base = base_url.rstrip("/")
        self.name = name or "corescope:" + urllib.parse.urlparse(self.base).netloc
        self.timeout = timeout
        self.page_size = page_size
        self.delay = polite_delay
        self.verbose = verbose

    def log(self, msg: str):
        if self.verbose:
            print(f"[{self.name}] {msg}", file=sys.stderr)

    def _get(self, endpoint: str, params: dict | None = None):
        url = self.base + endpoint + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                                   "Accept-Encoding": "gzip"})
        last = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    if resp.headers.get("Content-Encoding") == "gzip":
                        with gzip.GzipFile(fileobj=resp) as decoded:
                            return json.load(decoded)
                    return json.load(resp)
            except urllib.error.HTTPError as exc:
                last = exc
                if 400 <= exc.code < 500 and exc.code not in (408, 429):
                    break
                retry = exc.headers.get("Retry-After", "")
                if attempt < 2:
                    time.sleep(min(60, int(retry)) if retry.isdecimal() else 2 + attempt * 3)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last = exc
                if attempt < 2:
                    time.sleep(2 + attempt * 3)
        raise RuntimeError(f"GET {url} failed: {last}")

    # ------------------------------------------------------------ observers
    def sync_observers(self, store: Store) -> int:
        data = self._get("/api/observers")
        items = data.get("observers", data) if isinstance(data, dict) else data
        n = 0
        for o in items or []:
            if not o.get("id"):
                continue
            store.upsert_observer({
                "id": o["id"], "name": o.get("name"), "iata": o.get("iata"),
                "lat": o.get("lat"), "lon": o.get("lon"),
                "last_seen": iso_to_epoch(o.get("last_packet_at") or o.get("last_seen")),
                "noise_floor": o.get("noise_floor"), "model": o.get("model"),
                "firmware": o.get("firmware"), "radio": o.get("radio"),
            }, self.name)
            n += 1
        store.commit()
        return n

    # ---------------------------------------------------------------- nodes
    def seed_nodes(self, store: Store, limit: int = 5000) -> int:
        data = self._get("/api/nodes", {"limit": limit})
        n = 0
        for nd in data.get("nodes", []) if isinstance(data, dict) else []:
            pk = nd.get("public_key")
            if not pk or len(pk) != 64:
                continue
            lat, lon = nd.get("lat"), nd.get("lon")
            if lat is not None and lon is not None and abs(lat) < 1e-6 and abs(lon) < 1e-6:
                lat = lon = None
            store.seed_node(pk, nd.get("name"), ROLE_TO_ADV.get(str(nd.get("role", "")).lower()), lat, lon,
                            iso_to_epoch(nd.get("last_seen")), "seed:" + self.name)
            n += 1
        store.commit()
        return n

    # -------------------------------------------------------------- packets
    def _ingest_page(self, store: Store, packets: list[dict], stats: dict):
        for p in packets:
            raw = p.get("raw_hex")
            if not raw:
                continue
            stats["packets"] += 1
            observations = p.get("observations")
            representative = not observations
            observations = observations or [p]
            for o in observations:
                path = None
                pj = o.get("path_json")
                if isinstance(pj, str):
                    try:
                        pj = json.loads(pj)
                    except json.JSONDecodeError:
                        pj = None
                if isinstance(pj, list):
                    path = [str(h) for h in pj if h]
                    if any(len(h) % 2 or any(c not in "0123456789abcdefABCDEF" for c in h) for h in path):
                        path = None
                ts = iso_to_epoch(o.get("timestamp")) or iso_to_epoch(p.get("first_seen"))
                obs_id = o.get("observer_id") or p.get("observer_id")
                if not obs_id or ts is None:
                    continue
                try:
                    new_pkt, new_obs = store.ingest(
                        raw, obs_id, ts, o.get("snr"), o.get("rssi"), self.name,
                        ext_id=str(o["id"]) if not representative and o.get("id") is not None else None,
                        path=path, radio=o.get("radio"), expected_hash=p.get("hash"), direction=o.get("direction"),
                    )
                except DecodeError as exc:
                    if "mismatch" in str(exc):
                        stats["mismatch"] += 1
                    else:
                        stats["errors"] += 1
                    break
                stats["new_packets"] += int(new_pkt)
                stats["observations"] += int(new_obs)

    def packet_pages(self, since: float, until: float, ptype: int | None = None):
        """Yield ungrouped transmissions with their observations in ingest-ID order."""
        offset, previous_page = 0, None
        while True:
            params = {"limit": self.page_size, "groupByHash": "false", "expand": "observations",
                      "order": "asc", "since": epoch_to_iso(since), "until": epoch_to_iso(until),
                      "offset": offset}
            if ptype is not None:
                params["type"] = ptype
            data = self._get("/api/packets", params)
            if not isinstance(data, dict) or not isinstance(data.get("packets"), list):
                raise RuntimeError(f"{self.name}: unexpected packet page at offset {offset}")
            pkts = data["packets"]
            if not pkts:
                break
            page = tuple((p.get("id"), p.get("hash"), p.get("first_seen")) for p in pkts)
            if page == previous_page:
                raise RuntimeError(f"{self.name}: source repeated a page at offset {offset}")
            previous_page = page
            yield pkts
            offset += len(pkts)
            limit = data.get("limit", self.page_size)
            total = data.get("total")
            if (isinstance(total, int) and offset >= total) or (total is None and len(pkts) < limit):
                break
            time.sleep(self.delay)

    def fetch_window(self, store: Store, since: float, until: float | None = None, ptype: int | None = None,
                     cursor_key: str | None = None) -> dict:
        """Walk a bounded time slice in ingest-ID order. Retry the slice after interruption."""
        stats = {"packets": 0, "observations": 0, "new_packets": 0, "errors": 0, "mismatch": 0,
                 "incomplete": 0}
        end = time.time() if until is None else until
        offset = 0
        for pkts in self.packet_pages(since, end, ptype):
            for p in pkts:
                if p.get("observation_count", 1) > len(p.get("observations") or []):
                    stats["incomplete"] += 1
            self._ingest_page(store, pkts, stats)
            store.commit()
            offset += len(pkts)
            self.log(f"{offset} transmissions in slice, {stats['observations']} new observations")
        if cursor_key:
            store.set_cursor(cursor_key, str(end))
        store.log_ingest(self.name, stats["packets"], stats["observations"], stats["new_packets"],
                         stats["errors"], stats["mismatch"])
        return stats

    def collect(self, store: Store, backfill_hours: float = 6.0, overlap_min: float = 20.0) -> dict:
        """Incremental collection. Re-reads an overlap window because late
        observations of a packet can arrive after its first_seen."""
        key = self.name + ":packets"
        c = store.get_cursor(key)
        now = time.time()
        since = (float(c) - overlap_min * 60) if c else now - backfill_hours * 3600
        return self.fetch_window(store, since, cursor_key=key)

    def backfill_adverts(self, store: Store, hours: float = 72.0) -> dict:
        key = self.name + ":adverts"
        if store.get_cursor(key):
            return {"skipped": True}
        st = self.fetch_window(store, time.time() - hours * 3600, ptype=4)
        store.set_cursor(key, str(time.time()))
        store.commit()
        return st
