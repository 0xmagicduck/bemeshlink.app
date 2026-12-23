#!/usr/bin/env python3
"""Hide the declared position of repeaters, find it again, and count how far off we were.

    python3 scripts/bench_placement.py --db data/mesh28.db --wardrive data/wardrive.db [--final]

The protocol, fixed before the model (placement.py) was written:

- Truth: the declared position of every repeater of the directory active in the window, observers left
  out (their position is an input), and without those position_status calls mobile or doubtful. Some
  declared positions are wrong or rounded: only medians and quantiles count.
- Folds: five, by hash of the key. The fifth is opened once, with ``--final``, when nothing changes any
  more; every constant of placement.py was set on the four others.
- Leaks: hops are read by unique prefix, never through the resolver, and the parameters used for a
  repeater are fitted without its links (tests/test_placement.py moves its declared position and
  expects the same estimate). Its declared position is read at the very end, to measure the error.
- References, on the same repeaters: localization.py (given the same days, as it is, then with every
  guard lifted, so that it gives a point whenever it has five stations), the observer with the best SNR, the centroid of the observers weighted by SNR.
  Two more, since few repeaters are heard by an observer: the relay with the most packets in common,
  and the median of the linked relays.

Only aggregates are printed: no key, name or position. The store is read, never written.
"""
import argparse
import hashlib
import math
import random
import sqlite3
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from meshinsight import accel, localization as LOC, placement as PM, planner as PL, wardrive as WD  # noqa: E402
from meshinsight.analysis import Analyzer  # noqa: E402
from meshinsight.belgium import configure  # noqa: E402
from meshinsight.config import load_config  # noqa: E402
from meshinsight.geo import haversine_km  # noqa: E402
from meshinsight.store import Store  # noqa: E402

FINAL = 4


def bench_fold(pk):
    return hashlib.blake2s(pk.encode(), digest_size=2).digest()[0] % 5


def quantile(xs, q):
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    a = math.floor(k)
    return xs[a] + (xs[min(a + 1, len(xs) - 1)] - xs[a]) * (k - a)


def line(label, errors, found=()):
    if not errors:
        return print(f"{label:34s} n    0")
    zones = ""
    if found:
        inside = [sum(f["declared_rank"] <= z for f in found) / len(found) for z in (0.5, 0.8)]
        zones = f"  zones 50/80 %: {inside[0]:.0%} / {inside[1]:.0%}  r80 {quantile([f['radius80_km'] for f in found], .5):.1f}"
    print(f"{label:34s} n {len(errors):4d}  median {quantile(errors, .5):5.2f}  P75 {quantile(errors, .75):5.2f}"
          f"  P90 {quantile(errors, .9):6.2f}  <1 {sum(e < 1 for e in errors) / len(errors):4.0%}"
          f"  <3 {sum(e < 3 for e in errors) / len(errors):4.0%}  <10 {sum(e < 10 for e in errors) / len(errors):4.0%}{zones}", flush=True)


class NoSilence(PM.Model):
    def density(self, i, J, points, M, prior=True, use=None):
        return super().density(i, J, points, M, prior, set(self.links[i]) & (set(J) if use is None else use))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--wardrive")
    ap.add_argument("--days", type=float, default=LOC.DEFAULTS["links_days"])
    ap.add_argument("--final", action="store_true", help="the fifth fold, once")
    ap.add_argument("--ablate", action="store_true", help="also remove each source in turn")
    args = ap.parse_args()
    cfg = configure(load_config(None), "be")
    cfg.update(landscape_file=None, terrain_file=None, clutter_file=None, wardrive_db=args.wardrive, workers=1)
    cfg["localization"] = {"enabled": False}
    now = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True).execute("SELECT MAX(ts) FROM observations").fetchone()[0]
    st = Store(args.db)
    an = Analyzer(st, cfg, now=now)
    an.load(), an.resolve_all(), an.evidence()
    misplaced = an.position_status(an.topology(an.liveness()))
    an = Analyzer(st, cfg, now=now)
    an.load()
    stations = {rx: (o.get("lat"), o.get("lon")) for rx, o in an.observers.items()}
    stations = {rx: at for rx, at in stations.items() if LOC.valid_location(at)}
    truth = {pk: n.loc for pk, n in an.nodes.items() if n.adv_type == 2 and LOC.valid_location(n.loc)
             and pk not in an.observers and pk not in misplaced and (bench_fold(pk) == FINAL) == args.final}
    P = PL.Proj(*an.region_center)
    kept = []
    if samples := an._wardrive_samples():
        kept, _ = WD.kept_samples(samples, an.region_center, an.region_radius, (an.band["mhz"], an.bw, an.sf), WD.DEFAULTS["margin_km"])
    opts = {**LOC.DEFAULTS, "links_days": args.days}
    t = time.time()
    model = an.placement_model(opts, stations, kept, P)
    found = PM.locate_all(model, truth)
    print(f"{'final fold' if args.final else 'folds 1-4'}: {len(truth)} hidden repeaters, "
          f"{sum(pk in model.index for pk in truth)} active, {time.time() - t:.0f} s")
    errors = {pk: haversine_km(*truth[pk], f["lat"], f["lon"]) for pk, f in found.items()}
    line("placement", list(errors.values()), list(found.values()))
    print(f"declared positions the model would overrule: {sum(f['status'] == 'accepted' for f in found.values())}")

    # references
    an7 = Analyzer(st, {**cfg, "window_hours": 24 * args.days}, now=now)
    an7.load()
    cal, _, _, _, _, sat = an7.receiver_calibration()
    links = LOC.direct_links(an7.packets.values(), an7.nodes, stations, cal, sat)
    street = LOC.street_observations(kept, an.nodes, P)
    refs = {name: {} for name in ("localization.py", "localization.py, no guard", "best SNR", "SNR centroid",
                                  "most packets in common", "median of the linked relays")}
    for name, radius in (("localization.py", LOC.DEFAULTS["max_radius_km"]), ("localization.py, no guard", 1e9)):
        if radius == 1e9:
            LOC.MAX_HELD_OUT_ERROR_DB, LOC._surrounded = 1e9, lambda *_: True
        tried = 0
        for fold in range(4):               # its own folds: the calibration never sees the hidden ones
            hidden = {pk for pk in truth if int(pk[-2:], 16) % 4 == fold}
            nodes = {pk: type(n)(n.pubkey, n.name, n.adv_type, None, None) if pk in hidden else n for pk, n in an.nodes.items()}
            got, _ = LOC.locate([{**k, "d": None} if k["tx"] in hidden else k for k in links], nodes, stations, radius, an.bw,
                                street=street, project=P)
            refs[name].update({pk: (g["lat"], g["lon"]) for pk, g in got.items() if pk in hidden and g["status"] == "accepted"})
            tried += sum(pk in hidden for pk in got)
        print(f"{name}: {tried} hidden repeaters evaluated, {len(refs[name])} given a point")
    by_tx = {}
    for k in links:
        by_tx.setdefault(k["tx"], []).append(k)
    for pk in truth:
        if rows := by_tx.get(pk):
            refs["best SNR"][pk] = stations[max(rows, key=lambda r: r["median"])["rx"]]
            w = [10 ** (r["median"] / 20) for r in rows]
            refs["SNR centroid"][pk] = tuple(sum(a * stations[r["rx"]][q] for a, r in zip(w, rows)) / sum(w) for q in (0, 1))
        if pk in found:
            near = model.links[model.index[pk]]
            top = max(near, key=near.get)
            refs["most packets in common"][pk] = model.lat[top], model.lon[top]
            refs["median of the linked relays"][pk] = tuple(statistics.median(v[j] for j in near) for v in (model.lat, model.lon))
    print("\nreferences, then this model on the same repeaters")
    for name, at in refs.items():
        e = {pk: haversine_km(*truth[pk], *p) for pk, p in at.items()}
        line(name, list(e.values()))
        both = [pk for pk in e if pk in errors]
        if both:
            line("    placement", [errors[pk] for pk in both], [found[pk] for pk in both])
            rng, gaps = random.Random(42), []
            for _ in range(1000):
                pick = rng.choices(both, k=len(both))
                gaps.append(statistics.median(errors[pk] for pk in pick) - statistics.median(e[pk] for pk in pick))
            print(f"    gap of the medians, 95 %: [{quantile(gaps, .025):+.2f} ; {quantile(gaps, .975):+.2f}] km"
                  + (f"  ({len(e) - len(both)} without an estimate here)" if len(e) > len(both) else ""))

    sources = model.evidence.sources(model.index, model.cells)
    print("\nby source")
    for label, test in (("relay links only", lambda s: set(s) == {"links"}), ("heard by an observer", lambda s: "observers" in s),
                        ("wardriven", lambda s: "wardrive" in s)):
        pks = [pk for pk in found if test(sources[pk])]
        line("  " + label, [errors[pk] for pk in pks], [found[pk] for pk in pks])
    print("by number of linked anchors")
    for lo, hi in ((1, 1), (2, 2), (3, 5), (6, 10), (11, 20), (21, 10**9)):
        pks = [pk for pk in found if lo <= found[pk]["anchors"] <= hi]
        line(f"  {lo}" + ("" if lo == hi else "+" if hi > 1000 else f"-{hi}"), [errors[pk] for pk in pks], [found[pk] for pk in pks])
    many = [pk for pk in found if found[pk]["modes"] > 1]
    line("several places", [errors[pk] for pk in many], [found[pk] for pk in many])

    if args.ablate:
        print("\nwithout a source: all repeaters it can still place, then the ones placed both ways")
        ev, B = model.evidence, accel.backend()
        positions = {pk: (model.lat[i], model.lon[i]) for pk, i in model.index.items()}
        for name in ("relay links", "observers", "wardriving", "silences"):
            e = PM.Evidence(ev.unique)
            e.active, e.logged = ev.active, ev.logged
            e.relayed = ev.relayed if name != "relay links" else e.relayed
            e.heard = ev.heard if name != "observers" else e.heard
            kind = NoSilence if name == "silences" else PM.Model
            less = kind(e, positions, () if name == "wardriving" else model.cells, np=B and B.np)
            got = PM.locate_all(less, truth)
            err = {pk: haversine_km(*truth[pk], f["lat"], f["lon"]) for pk, f in got.items()}
            line(f"  no {name}", list(err.values()), list(got.values()))
            touched = [pk for pk in err if pk in errors and {"observers": "observers", "wardriving": "wardrive"}.get(name, "links") in sources[pk]]
            line("    repeaters that had it", [err[pk] for pk in touched], [got[pk] for pk in touched])
            line("    same, everything on", [errors[pk] for pk in touched], [found[pk] for pk in touched])
    st.close()


if __name__ == "__main__":
    main()
