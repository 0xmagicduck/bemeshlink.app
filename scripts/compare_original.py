"""Replay the original BruMesh Health heuristics on the local packet store and compare
them with the packet-level resolution. Prints the figures used in docs/audit-brumeshhealth.md.

    python3 scripts/compare_original.py [--db data/mesh.db] [--config my.json]
"""
from __future__ import annotations

import argparse
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from meshinsight.analysis import Analyzer  # noqa: E402
from meshinsight.config import load_config  # noqa: E402
from meshinsight.store import Store  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/mesh.db")
    ap.add_argument("--config", default=None)
    args = ap.parse_args()
    st = Store(args.db)
    a = Analyzer(st, load_config(args.config))
    a.load()
    a.resolve_all()
    a.evidence()

    region = a.region_nodes
    pref1 = {pk[:2] for pk in region}          # original: every regional node, companions included
    print(f"regional nodes {len(region)}, distinct 1-byte prefixes {len(pref1)} / 256")

    # one path per packet, as a grouped /api/packets row: the first reception
    first_obs = {h: min(p["obs"], key=lambda o: o[1]) for h, p in a.packets.items() if p["obs"]}
    truly = {s["hash"] for s in a.pkt_stats if s["region"]}
    flagged = set()
    credit = Counter()
    for h, fo in first_obs.items():
        p = a.packets[h]
        iata = str((a.observers.get(fo[0]) or {}).get("iata") or "").upper()
        path = fo[4]
        if iata == "BRU" or (p["origin"] in region if p["origin"] else False) or any(x[:2] in pref1 for x in path):
            flagged.add(h)
            for x in path:
                if x[:2] in pref1:
                    credit[x[:2]] += 1
    n = len(first_obs)
    fp = len(flagged - truly)
    fn = len(truly - flagged)
    print(f"original filter keeps {len(flagged)} / {n} packets ({100 * len(flagged) / n:.1f} %); "
          f"resolved regional {len(truly)} ({100 * len(truly) / n:.1f} %)")
    print(f"  kept but not regional: {100 * fp / max(1, len(flagged)):.1f} % of kept; regional missed: {100 * fn / max(1, len(truly)):.1f} %")

    rows = []
    for pk in a.region_relays:
        resolved = sum(cf for (_t, cf, _o) in a.relay_events.get(pk, {}).values())
        if resolved >= 20:
            rows.append((a.nodes[pk].name, credit.get(pk[:2], 0), round(resolved)))
    ratios = sorted(c / r for _n, c, r in rows)
    if ratios:
        q = lambda f: ratios[min(len(ratios) - 1, int(f * len(ratios)))]
        print(f"prefix credit / resolved relays over {len(ratios)} repeaters: "
              f"median {statistics.median(ratios):.2f}, p10 {q(0.1):.2f}, p90 {q(0.9):.2f}")
        rows.sort(key=lambda r: r[1] / r[2])
        print("  most under-credited:", rows[:4])
        print("  most over-credited: ", rows[-4:][::-1])

    hops = [s["hops"] for s in a.pkt_stats if s["route"] in (0, 1) and s["type"] != 11 and s["hops"] > 0]
    mean_h = statistics.mean(hops) if hops else 0
    print(f"mean flood path {mean_h:.1f} hops -> original hop_norm = {max(0.3, 1.0 - (mean_h - 3.0) * 0.15) if mean_h > 3 else 1.0:.2f}")
    per_h = Counter(int(s["ts"] // 3600) for s in a.pkt_stats)
    if per_h:
        med = statistics.median(per_h.values())
        print(f"median unique packets/h {med:.0f} -> limit=5000 covers about {5000 / med:.1f} h")
    st.close()


if __name__ == "__main__":
    main()
