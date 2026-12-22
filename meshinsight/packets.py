"""Packet explorer: the latest packets that touched the region, each with its propagation tree as
the resolver sees it (packets.json, loaded on demand by the dashboard and served by the API).

Selection, newest first, among packets that touched the region: every TRACE (up to TRACES),
adverts up to ADVERT_SHARE of the list, the rest whatever came. A flood seen far away can have
hundreds of transmissions: only the subtrees that contain a regional repeater or a regional
receiver are kept, with their ancestors, and at most MAX_TX transmissions (shallowest first) per
packet. The file stays under MAX_BYTES by dropping the oldest packets.

Compact format: nodes and observers are tables, a packet refers to them by index.

    tx: [parent, hash, node, confidence %, candidates, alternative node, alternative %]
        node = the joint path's choice (max-product), None for a relay absent from the directory, or hidden
    rx: [transmission, observer, ms after the first reception, SNR, RSSI]
        transmission -1 = the origin's own transmission
"""
from __future__ import annotations

import json

from .decoder import PAYLOAD_NAMES, PT_ADVERT, PT_TRACE

COUNT = 250
TRACES = 30
ADVERT_SHARE = 0.3
MAX_TX = 150
MAX_BYTES = 450_000
ROUTES = {0: "flood", 1: "flood", 2: "direct", 3: "direct"}


def _size(doc) -> int:
    return len(json.dumps(doc, separators=(",", ":"), ensure_ascii=False))


def export(an, count: int = COUNT, max_bytes: int = MAX_BYTES) -> dict:
    stats = {s["hash"]: s for s in an.pkt_stats}
    order = sorted((h for h, s in stats.items() if s["region"] and h in an.packets), key=lambda h: (-stats[h]["ts"], h))
    picked, traces, adverts = [], 0, 0
    for h in order:
        kind = an.packets[h]["type"]
        if kind == PT_TRACE:
            if traces >= TRACES:
                continue
            traces += 1
        elif kind == PT_ADVERT:
            if adverts >= ADVERT_SHARE * count:
                continue
            adverts += 1
        picked.append(h)
        if len(picked) >= count:
            break
    nodes, observers, node_at, obs_at = [], [], {}, {}

    hidden = set(an.aliases.values())             # relays whose owner had them hidden (privacy.py): unknown ones here

    def node_ref(pk):
        if pk is None or pk in hidden:
            return None
        if pk not in node_at:
            n = an.nodes.get(pk)
            node_at[pk] = len(nodes)
            nodes.append([pk, (n.name if n else None) or pk[:8], n.lat if n and n.loc else None, n.lon if n and n.loc else None])
        return node_at[pk]

    def obs_ref(oid):
        if oid not in obs_at:
            o = an.observers.get(oid, {})
            obs_at[oid] = len(observers)
            observers.append([oid, o.get("name") or oid[:8], o.get("lat"), o.get("lon")])
        return obs_at[oid]

    packets = [_packet(an, h, stats[h], node_ref, obs_ref) for h in picked]
    for p in packets if hidden else ():
        for t in p["tx"]:
            t[3], t[6] = t[3] if t[2] is not None else 0, t[6] if t[5] is not None else 0
    doc = {"generated": round(an.data_now), "window_h": an.W, "nodes": nodes, "observers": observers, "packets": packets,
           "selection": {"traces": TRACES, "advert_share": ADVERT_SHARE, "max_tx": MAX_TX}}
    while packets and _size(doc) > max_bytes:
        packets.pop()
    doc["count"] = len(packets)
    return doc


def _packet(an, h, stat, node_ref, obs_ref) -> dict:
    p = an.packets[h]
    job = an._tree_jobs(p)
    kind, parents, hexes, anchors, root, ex, index, heard = job
    r = an._solve(an.resolver, job) if hexes else None
    origin = an._origin(p)
    first = min(o[1] for o in p["obs"])
    n = len(hexes)
    tx_of = []                                    # transmission each reception heard (-1: origin)
    if kind == "tree":
        for (obs, ts, snr, rssi, path) in p["obs"]:
            tx_of.append(index[tuple(path)] if path else -1)
    elif p["type"] == PT_TRACE:
        # a trace's path collects one SNR per hop done: k entries, heard from the k-th repeater. The
        # store keeps no per-copy path for traces, but the hash covers the path length: every copy
        # of this hash carries the same k, read from the packet's own SNR list
        k = len(p["fields"].get("hop_snr") or [])
        tx_of = [min(k, n) - 1 if k and n else -1] * len(p["obs"])
    else:
        longest = hexes
        for (obs, ts, snr, rssi, path) in p["obs"]:
            k = len(longest) - len(path)
            tx_of.append(k - 1 if path and k >= 1 and list(longest[k:]) == list(path) else -1)
    keep = set(range(n))
    if kind == "tree" and n:
        marked = {i for i in range(n) if r.map[i] in an.region_nodes}
        marked |= {t for t, o in zip(tx_of, p["obs"]) if t >= 0 and o[0] in an.region_observers}
        if origin in an.region_nodes:
            marked |= {i for i in range(n) if parents[i] < 0}
        keep = set()
        for i in marked:
            while i >= 0 and i not in keep:
                keep.add(i)
                i = parents[i]
    depth = [0] * n
    for i in range(n):
        depth[i] = depth[parents[i]] + 1 if parents[i] >= 0 else 1
    kept = sorted(keep, key=lambda i: (depth[i], i))[:MAX_TX]
    kept.sort()
    new = {old: k for k, old in enumerate(kept)}
    tx = []
    for i in kept:
        choice = r.map[i]
        alt = next(((pk, q) for pk, q in r.top[i] if pk != choice and q >= 0.05), (None, 0.0))
        tx.append([new.get(parents[i], -1), hexes[i], node_ref(choice), round(100 * r.map_p[i]) if choice else 0, r.hops[i][2],
                   node_ref(alt[0]), round(100 * alt[1])])
    rx = []
    for t, (obs, ts, snr, rssi, path) in zip(tx_of, p["obs"]):
        if t >= 0 and t not in new:
            continue
        rx.append([new[t] if t >= 0 else -1, obs_ref(obs), round(1000 * (ts - first)),
                   None if snr is None else round(snr, 1), None if rssi is None else round(rssi)])
    rx.sort(key=lambda x: x[2])
    out = {"h": h, "t": round(first), "type": PAYLOAD_NAMES.get(p["type"], f"TYPE_{p['type']}"), "route": ROUTES.get(p["route"], "?"),
           "scope": bool(p["transport"]), "hs": stat.get("hash_size", 1), "o": node_ref(origin), "len": p["payload_len"],
           "tx": tx, "rx": rx, "nobs": len(p["obs"]), "cut": n - len(kept)}
    if p["type"] == PT_TRACE:
        out["trace_snr"] = [round(x, 2) for x in (p["fields"].get("hop_snr") or [])]
    return out


# ------------------------------------------------------------------ access (API, MCP)
def _node(doc, i):
    if i is None:
        return None
    pk, name, lat, lon = doc["nodes"][i]
    return {"pk": pk, "name": name, "lat": lat, "lon": lon}


def involves(doc, packet, pk: str) -> bool:
    pk = pk.lower()
    refs = [packet["o"], *(t[2] for t in packet["tx"]), *(t[5] for t in packet["tx"])]
    return any(i is not None and doc["nodes"][i][0].startswith(pk) for i in refs)


def summary(doc, packet) -> dict:
    hops = 0
    depth = []
    for t in packet["tx"]:
        depth.append(depth[t[0]] + 1 if t[0] >= 0 else 1)
        hops = max(hops, depth[-1])
    return {"hash": packet["h"], "time": packet["t"], "type": packet["type"], "route": packet["route"],
            "hash_size": packet["hs"], "origin": _node(doc, packet["o"]), "transmissions": len(packet["tx"]),
            "hops": hops, "receptions": packet["nobs"], "pruned": packet["cut"]}


def expand(doc, packet) -> dict:
    out = summary(doc, packet)
    out["payload_bytes"] = packet["len"]
    out["scope"] = packet["scope"]
    out["transmissions"] = [{"index": k, "parent": t[0], "hash": t[1], "node": _node(doc, t[2]), "confidence": t[3] / 100,
                             "candidates": t[4], "alternative": None if t[5] is None else {**_node(doc, t[5]), "confidence": t[6] / 100}}
                            for k, t in enumerate(packet["tx"])]
    out["receptions"] = [{"transmission": x[0], "observer": dict(zip(("id", "name", "lat", "lon"), doc["observers"][x[1]])),
                          "after_ms": x[2], "snr": x[3], "rssi": x[4]} for x in packet["rx"]]
    if "trace_snr" in packet:
        out["trace_snr"] = packet["trace_snr"]
    return out
