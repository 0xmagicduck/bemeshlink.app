"""The street scan worker: one scan at a time, from the private bucket to a quality report.

For each queued scan (``scan.py``) the worker

1. checks it has room (a cap on its own temporary files, a floor on free disk) or puts the scan
   back without spending an attempt;
2. downloads every picture into a private temporary folder, refusing anything larger than
   declared, and re-checks every SHA-256: one mismatch and the scan fails, it is never processed
   in part;
3. sets aside unusable pictures (not a complete JPEG, too small, nearly uniform, GPS less
   precise than ``max_gps_accuracy_m``, duplicates, taken standing still);
4. measures what the remaining sequence allows: path length, spacing, the spread of viewing
   directions. A sequence with one viewing direction, or imprecise GPS, is never called a
   reliable reconstruction: the scan ends ``rescan`` with its reasons;
5. adds derived geometry at each usable point from the LiDAR the coverage model already uses
   (Digitaal Hoogtemodel Vlaanderen II, DSM and DTM at 1 m, which covers Brussels): street width,
   building heights on both sides, and the obstruction of the straight path to the target
   repeater (BE-BRU-ARB01 by default). These are reference measurements of the surface, not
   radio measurements;
6. matches the pictures with the MeshMapper pings stored in ``wardrive.db`` by position, and by
   time only when both clocks are known to be synchronised; unanswered pings are kept;
7. writes ``qc.json`` to the bucket (``<prefix>/results/<scan id>/``), records the outcome, and
   removes its temporary folder whatever happened.

No picture is ever written anywhere public, nor kept on the server once processed. The optional
``reconstruct_cmd`` (an external photogrammetry tool) runs under the shared GPU lock, so the scan
never competes with the coverage maps; without it the reconstruction status is ``no-backend``.

Nothing here changes the published model: ``holdout`` is the gate a correction would have to pass
(a second outing kept out of training, the same points scored by both models).
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import math
import os
import random
import shutil
import socket
import statistics
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import scan as SC
from .geo import haversine_km
from .s3 import S3Error

SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
MIN_SIDE_PX = 480
MIN_BYTES_PER_PIXEL = 0.03       # a black or covered frame compresses far below this
STILL_M = 1.0                    # closer than this to the previous usable picture: standing still
OBSTACLE_M = 3.0                 # as clutter.py
WAVELENGTH_M = 299.792458 / 869.6
DEVICE_M = 1.5


# --------------------------------------------------------------------------- pictures
def jpeg_info(data: bytes) -> dict:
    """{"ok", "width", "height", "complete", "exif", "reason"} from the JPEG markers alone."""
    out = {"ok": False, "width": None, "height": None, "complete": False, "exif": False, "reason": None}
    if data[:2] != b"\xff\xd8":
        out["reason"] = "not-jpeg"
        return out
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            out["reason"] = "bad-marker"
            return out
        m = data[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if length < 2 or i + 2 + length > n:
            out["reason"] = "truncated"
            return out
        if m == 0xE1 and data[i + 4:i + 10] == b"Exif\x00\x00":
            out["exif"] = True
        if m in SOF and length >= 7:
            out["height"] = int.from_bytes(data[i + 5:i + 7], "big")
            out["width"] = int.from_bytes(data[i + 7:i + 9], "big")
        if m == 0xDA:
            break
        i += 2 + length
    out["complete"] = data.rstrip(b"\x00").endswith(b"\xff\xd9")
    if not out["width"] or not out["height"]:
        out["reason"] = "no-frame"
    elif not out["complete"]:
        out["reason"] = "truncated"
    else:
        out["ok"] = True
    return out


def _pixels(path: Path) -> dict:
    """Brightness and sharpness when Pillow is installed (optional), else {}."""
    try:
        from PIL import Image, ImageFilter, ImageStat
    except ImportError:
        return {}
    with Image.open(path) as im:
        g = im.convert("L")
        g.thumbnail((640, 640))
        mean = ImageStat.Stat(g).mean[0]
        edges = ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES)).var[0]
    return {"brightness": round(mean, 1), "edges_var": round(edges, 1)}


def _xy(lat0, lon0, lat, lon):
    return (lon - lon0) * 111_320.0 * math.cos(math.radians(lat0)), (lat - lat0) * 110_574.0


def _bearing(a, b):
    x, y = _xy(a["lat"], a["lon"], b["lat"], b["lon"])
    return math.degrees(math.atan2(x, y)) % 360


def heading_span(angles) -> float | None:
    """The smallest arc holding every angle (degrees), None without angles."""
    a = sorted(x % 360 for x in angles if x is not None)
    if not a:
        return None
    gaps = [a[k + 1] - a[k] for k in range(len(a) - 1)] + [a[0] + 360 - a[-1]]
    return round(360 - max(gaps), 1)


def assess(images: list[dict], infos: dict, o: dict) -> dict:
    """Usable pictures and the verdict. ``infos``: idx -> jpeg_info (+ optional pixel stats)."""
    per, usable, seen = [], [], set()
    for im in sorted(images, key=lambda r: (r["ts"], r["idx"])):
        info = infos.get(im["idx"]) or {"ok": False, "reason": "missing"}
        why = None
        if not info["ok"]:
            why = info["reason"]
        elif min(info["width"], info["height"]) < MIN_SIDE_PX:
            why = "too-small"
        elif im["size"] / (info["width"] * info["height"]) < MIN_BYTES_PER_PIXEL:
            why = "low-detail"
        elif info.get("brightness") is not None and not 20 <= info["brightness"] <= 240:
            why = "exposure"
        elif im["accuracy_m"] > o["max_gps_accuracy_m"]:
            why = "gps-imprecise"
        elif im["sha256"] in seen:
            why = "duplicate"
        elif usable and haversine_km(usable[-1]["lat"], usable[-1]["lon"], im["lat"], im["lon"]) * 1000 < STILL_M:
            why = "standing-still"
        seen.add(im["sha256"])
        per.append({"idx": im["idx"], "usable": why is None, "reason": why})
        if why is None:
            usable.append(im)
    steps = [haversine_km(a["lat"], a["lon"], b["lat"], b["lon"]) * 1000 for a, b in zip(usable, usable[1:])]
    path_m = sum(steps)
    views = [im["heading"] if im["heading"] is not None else im["course"] for im in usable]
    span = heading_span(views)
    acc = statistics.median(im["accuracy_m"] for im in images) if images else None
    reasons = []
    if len(usable) < o["min_usable"]:
        reasons.append("too-few-usable")
    if acc is None or acc > o["max_gps_accuracy_m"]:
        reasons.append("gps-imprecise")
    # one accuracy value for a whole walk: a network or cached position, not a GPS that follows the walker
    if len(images) >= o["min_usable"] and len({round(im["accuracy_m"], 3) for im in images}) == 1:
        reasons.append("gps-frozen")
    if path_m < o["min_path_m"]:
        reasons.append("too-short")
    if o["min_heading_span_deg"] > 0:
        if span is None:
            reasons.append("no-orientation")
        elif span < o["min_heading_span_deg"]:
            reasons.append("single-angle")
    rejected = {}
    for p in per:
        if p["reason"]:
            rejected[p["reason"]] = rejected.get(p["reason"], 0) + 1
    return {"verdict": "rescan" if reasons else "ok", "reasons": reasons, "images": len(images), "usable": len(usable),
            "rejected": rejected, "path_m": round(path_m, 1), "spacing_m": round(statistics.median(steps), 2) if steps else None,
            "gps_accuracy_median_m": round(acc, 1) if acc is not None else None, "heading_span_deg": span,
            "per_image": per, "_usable": usable}


# --------------------------------------------------------------------------- LiDAR reference
class Raster:
    """A WGS84 raster from the WCS: bbox (west, south, east, north), rows north to south."""

    def __init__(self, bbox, width, height, values, nodata):
        self.w, self.s, self.e, self.n = bbox
        self.width, self.height, self.values, self.nodata = width, height, values, nodata

    def at(self, lat, lon):
        c = int((lon - self.w) / (self.e - self.w) * self.width)
        r = int((self.n - lat) / (self.n - self.s) * self.height)
        if not (0 <= c < self.width and 0 <= r < self.height):
            return None
        v = self.values[r * self.width + c]
        return None if v == self.nodata or not -100 < v < 1000 else v


def lidar_rasters(points, margin_m: float = 40.0, max_px: int = 2400, fetch=None):
    """(DSM, DTM, metres per pixel) over the points' bounding box, from the DHMV II WCS (1 m)."""
    from . import clutter as CL
    fetch = fetch or CL._coverage
    lats, lons = [p[0] for p in points], [p[1] for p in points]
    lat0 = sum(lats) / len(lats)
    mlat, mlon = margin_m / 110_574.0, margin_m / (111_320.0 * math.cos(math.radians(lat0)))
    bbox = (min(lons) - mlon, min(lats) - mlat, max(lons) + mlon, max(lats) + mlat)
    wm = (bbox[2] - bbox[0]) * 111_320.0 * math.cos(math.radians(lat0))
    hm = (bbox[3] - bbox[1]) * 110_574.0
    step = max(1.0, max(wm, hm) / max_px)
    w, h = max(2, round(wm / step)), max(2, round(hm / step))
    out = []
    for name in CL.COVERAGES:
        rw, rh, values, nodata = CL.read_tiff(fetch(name, bbox, w, h))
        if (rw, rh) != (w, h):
            raise ValueError(f"{name}: expected {w}x{h}, got {rw}x{rh}")
        out.append(Raster(bbox, w, h, values, nodata))
    return out[0], out[1], round(step, 2)


def _offset(lat, lon, bearing_deg, d_m):
    b = math.radians(bearing_deg)
    return (lat + d_m * math.cos(b) / 110_574.0,
            lon + d_m * math.sin(b) / (111_320.0 * math.cos(math.radians(lat))))


def street_section(dsm, dtm, lat, lon, across_deg, max_m: float = 40.0, step_m: float = 0.5) -> dict:
    """Distance to the first obstacle >= 3 m on each side, and its height, across the street."""
    side = {}
    for name, b in (("left", across_deg - 180), ("right", across_deg)):
        d, hit = step_m, None
        while d <= max_m:
            p = _offset(lat, lon, b, d)
            s, t = dsm.at(*p), dtm.at(*p)
            if s is not None and t is not None and s - t >= OBSTACLE_M:
                tops = []
                for k in range(7):
                    q = _offset(lat, lon, b, d + k * 0.5)
                    qs, qt = dsm.at(*q), dtm.at(*q)
                    if qs is not None and qt is not None:
                        tops.append(qs - qt)
                hit = {"distance_m": round(d, 1), "height_m": round(max(tops), 1)}
                break
            d += step_m
        side[name] = hit
    width = side["left"]["distance_m"] + side["right"]["distance_m"] if side["left"] and side["right"] else None
    return {"width_m": round(width, 1) if width else None, "left": side["left"], "right": side["right"]}


def path_obstruction(dsm, dtm, a, b, ha: float, hb: float, step_m: float = 1.0) -> dict | None:
    """The straight path from a (device ``ha`` above ground) to b (``hb`` above ground, and at
    least 2 m above the surface there: an antenna on a roof is above the roof) over the surface
    model: the worst intrusion above the line, and the least first-Fresnel clearance."""
    ga, gb = dtm.at(*a), dtm.at(*b)
    if ga is None or gb is None:
        return None
    za, zb = ga + ha, max(gb + hb, (dsm.at(*b) or gb) + 2.0)
    d = haversine_km(a[0], a[1], b[0], b[1]) * 1000
    n = max(2, min(5000, int(d / step_m)))
    worst, clear_min, blocked, valid = -1e9, 1e9, 0, 0
    for k in range(1, n):
        f = k / n
        lat, lon = a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])
        s = dsm.at(lat, lon)
        if s is None:
            continue
        valid += 1
        line = za + f * (zb - za)
        d1, d2 = f * d, (1 - f) * d
        r1 = math.sqrt(WAVELENGTH_M * d1 * d2 / d) if d > 0 else 0
        worst = max(worst, s - line)
        if r1 > 0:
            clear_min = min(clear_min, (line - s) / r1)
        blocked += s > line
    if valid < 0.5 * (n - 1):
        return None
    return {"distance_m": round(d, 1), "obstruction_m": round(worst, 1), "fresnel_clearance_min": round(clear_min, 2),
            "blocked_share": round(blocked / valid, 3), "line_of_sight": worst <= 0}


def lidar_features(usable: list[dict], target: dict | None, fetch=None, max_points: int = 40) -> dict:
    """Reference geometry at the usable points (thinned to ``max_points``), from the 1 m LiDAR, and
    the straight path to ``target`` when one is given (None: street geometry only)."""
    if not usable:
        return {"status": "no-points"}
    pts = usable if len(usable) <= max_points else [usable[int(k * len(usable) / max_points)] for k in range(max_points)]
    tgt = (target["lat"], target["lon"]) if target else None
    dsm, dtm, res = lidar_rasters([(p["lat"], p["lon"]) for p in pts] + ([tgt] if tgt else []), fetch=fetch)
    out = []
    for k, p in enumerate(pts):
        if p.get("course") is not None:
            along = p["course"]
        elif k + 1 < len(pts):
            along = _bearing(p, pts[k + 1])
        elif k:
            along = _bearing(pts[k - 1], p)
        else:
            along = 0.0
        g, s = dtm.at(p["lat"], p["lon"]), dsm.at(p["lat"], p["lon"])
        out.append({"idx": p["idx"], "lat": round(p["lat"], 6), "lon": round(p["lon"], 6),
                    "ground_m": None if g is None else round(g, 1),
                    "above_ground_m": None if g is None or s is None else round(s - g, 1),
                    "street": street_section(dsm, dtm, p["lat"], p["lon"], (along + 90) % 360),
                    "to_target": path_obstruction(dsm, dtm, (p["lat"], p["lon"]), tgt, DEVICE_M, float(target["height_m"]))
                    if tgt else None})
    widths = [f["street"]["width_m"] for f in out if f["street"]["width_m"]]
    obs = [f["to_target"]["obstruction_m"] for f in out if f["to_target"]]
    return {"status": "ok", "kind": "lidar-reference", "dataset": "Digitaal Hoogtemodel Vlaanderen II, DSM/DTM 1 m",
            "resolution_m": res, "target": target, "points": out,
            "summary": {"street_width_median_m": round(statistics.median(widths), 1) if widths else None,
                        "obstruction_median_m": round(statistics.median(obs), 1) if obs else None,
                        "line_of_sight_share": round(sum(f["to_target"]["line_of_sight"] for f in out if f["to_target"]) / len(obs), 3)
                        if obs else None}}


def plan(target: dict, radius_m: float = 600.0, step_m: float = 20.0, fetch=None) -> dict:
    """Candidate street points around the target repeater for the first scans: open ground (the
    surface within 1 m of the terrain, so a street or a square) with a clear straight path, and
    the most obstructed ones, from the 1 m LiDAR. A start for choosing one clear and one masked
    street on a map, not a prediction of the radio link."""
    lat0, lon0 = target["lat"], target["lon"]
    corners = [_offset(lat0, lon0, b, radius_m * math.sqrt(2)) for b in (45, 135, 225, 315)]
    dsm, dtm, res = lidar_rasters(corners, margin_m=5.0, fetch=fetch)
    rows = []
    n = int(radius_m // step_m)
    for j in range(-n, n + 1):
        for i in range(-n, n + 1):
            d = math.hypot(i, j) * step_m
            if not 100.0 <= d <= radius_m:
                continue
            lat, lon = _offset(lat0, lon0, 0, j * step_m)
            lat, lon = _offset(lat, lon, 90, i * step_m)
            s, g = dsm.at(lat, lon), dtm.at(lat, lon)
            if s is None or g is None or s - g > 1.0:
                continue
            ob = path_obstruction(dsm, dtm, (lat, lon), (lat0, lon0), DEVICE_M, float(target["height_m"]))
            if ob:
                rows.append({"lat": round(lat, 6), "lon": round(lon, 6), **ob})
    clear = sorted((r for r in rows if r["line_of_sight"]), key=lambda r: -r["distance_m"])[:10]
    masked = sorted(rows, key=lambda r: (-r["obstruction_m"], r["distance_m"]))[:10]
    return {"target": target, "resolution_m": res, "points": len(rows), "clear": clear, "masked": masked,
            "kind": "lidar-reference"}


# --------------------------------------------------------------------------- pings
def match_pings(usable: list[dict], samples: list[dict], radius_m: float, *, time_window_s: float | None = None) -> dict:
    """Pictures against MeshMapper pings (TX and discoveries, answered or not) within ``radius_m``;
    within ``time_window_s`` as well only when the caller knows both clocks are synchronised.
    Counts only: no ping position, time or contributor leaves this function."""
    pings = [s for s in samples if s["type"] in ("TX", "DISC") and s.get("ok") is not None]
    per, near_ids = [], set()
    for im in usable:
        n = k = 0
        for s in pings:
            if haversine_km(im["lat"], im["lon"], s["lat"], s["lon"]) * 1000 > radius_m:
                continue
            if time_window_s is not None and abs(s["ts"] - im["ts"]) > time_window_s:
                continue
            n += 1
            k += int(s["ok"])
            near_ids.add(id(s))
        per.append({"idx": im["idx"], "pings": n, "answered": k})
    near = [s for s in pings if id(s) in near_ids]
    return {"by": "position+time" if time_window_s is not None else "position", "radius_m": radius_m,
            "pings": len(near), "answered": sum(int(s["ok"]) for s in near), "unanswered": sum(1 - int(s["ok"]) for s in near),
            "per_image": per, "kind": "measured"}


# --------------------------------------------------------------------------- the gate
def _ll(y, p):
    p = min(1 - 1e-4, max(1e-4, p))
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def holdout(points: list[dict], *, min_n: int = 30, boot: int = 2000, seed: int = 1) -> dict:
    """Would a scan-derived correction beat the current model? Only points of a second outing kept
    out of training count (``held_out``), each scored by both models (``p_model``,
    ``p_corrected``) against what happened (``y``: 1 answered, 0 not). ``improved`` needs at least
    ``min_n`` points and a paired bootstrap 95 % interval of the log-loss change below zero."""
    pts = [p for p in points if p.get("held_out") and p.get("y") in (0, 1)
           and all(isinstance(p.get(k), (int, float)) for k in ("p_model", "p_corrected"))]
    n = len(pts)
    out = {"n": n, "min_n": min_n, "improved": False}
    if not n:
        out["reason"] = "no-held-out-points"
        return out
    diff = [_ll(p["y"], p["p_corrected"]) - _ll(p["y"], p["p_model"]) for p in pts]
    out["model"] = {"log_loss": round(sum(_ll(p["y"], p["p_model"]) for p in pts) / n, 4),
                    "brier": round(sum((p["p_model"] - p["y"]) ** 2 for p in pts) / n, 4)}
    out["corrected"] = {"log_loss": round(sum(_ll(p["y"], p["p_corrected"]) for p in pts) / n, 4),
                        "brier": round(sum((p["p_corrected"] - p["y"]) ** 2 for p in pts) / n, 4)}
    rng = random.Random(seed)
    means = sorted(sum(diff[rng.randrange(n)] for _ in range(n)) / n for _ in range(boot))
    lo, hi = means[int(0.025 * boot)], means[int(0.975 * boot) - 1]
    out["delta_log_loss"] = round(sum(diff) / n, 4)
    out["ci95"] = [round(lo, 4), round(hi, 4)]
    out["improved"] = n >= min_n and hi < 0
    out["reason"] = "improved" if out["improved"] else ("too-few-points" if n < min_n else "no-gain")
    return out


# --------------------------------------------------------------------------- worker
class _Lock:
    def __init__(self, path, blocking=True):
        self.path, self.blocking, self.fh = path, blocking, None

    def __enter__(self):
        self.fh = open(self.path, "a+")
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | (0 if self.blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            self.fh.close()
            self.fh = None
            raise
        return self

    def __exit__(self, *exc):
        if self.fh:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
        return False


class Retry(Exception):
    """A failure worth another attempt (network, storage)."""


class Fatal(Exception):
    """A failure no attempt will fix (an object changed, a checksum does not match)."""


def _dir_bytes(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


class Worker:
    def __init__(self, store: SC.ScanStore, s3, cfg: dict, *, wardrive_db=None, fetch=None, log=print, worker_id=None):
        self.store, self.s3, self.cfg, self.o = store, s3, cfg, SC.settings(cfg)
        self.wardrive_db, self.fetch, self.log = wardrive_db, fetch, log
        self.id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self.temp = Path(self.o["temp_dir"] or store.path.with_name("scan-tmp"))
        self.prefix = self.o["spaces"]["prefix"].strip("/")

    # ---------------------------------------------------------------- resources
    def sweep(self):
        """Temporary folders left by a crash (the single-worker lock is held: none is in use)."""
        self.temp.mkdir(parents=True, exist_ok=True, mode=0o700)
        n = 0
        for p in self.temp.glob("scan-*"):
            shutil.rmtree(p, ignore_errors=True)
            n += 1
        return n

    def room(self, need: int) -> str | None:
        self.temp.mkdir(parents=True, exist_ok=True, mode=0o700)
        used = _dir_bytes(self.temp)
        if used + need > self.o["temp_cap_bytes"]:
            return "temp-cap"
        if shutil.disk_usage(self.temp).free - need < self.o["min_free_bytes"]:
            return "disk-full"
        return None

    # ---------------------------------------------------------------- one job
    def run_once(self, now: float | None = None) -> str | None:
        now = time.time() if now is None else now
        o = self.o
        s = self.store.claim(self.id, now, o["lease_s"], o["max_attempts"])
        if s is None:
            return None
        sid = s["id"]
        short = self.room(s["bytes"])
        if short:
            self.store.release(sid, self.id, short, time.time())
            self.log(f"[scan] {sid[:6]}: waiting ({short})")
            return None
        stop = threading.Event()
        lost = threading.Event()

        def heartbeat():
            while not stop.wait(max(5.0, o["lease_s"] / 3)):
                if not self.store.renew(sid, self.id, time.time(), o["lease_s"]):
                    lost.set()
                    return
        hb = threading.Thread(target=heartbeat, daemon=True)
        hb.start()
        work = Path(tempfile.mkdtemp(prefix=f"scan-{sid[:8]}-", dir=self.temp))
        try:
            qc = self.process(s, work, lost)
            if lost.is_set():
                self.log(f"[scan] {sid[:6]}: lease lost, result dropped")
                return sid
            key = f"{self.prefix}/results/{sid}/qc.json"
            try:
                self.s3.put(key, json.dumps(qc, separators=(",", ":")).encode())
            except (S3Error, OSError) as exc:
                raise Retry(f"result upload: {exc}") from None
            state = SC.RESCAN if qc["verdict"] == "rescan" else SC.DONE
            self.store.finish(sid, self.id, state, qc, key, time.time())
            self.log(f"[scan] {sid[:6]}: {state} ({qc['usable']}/{qc['images']} usable)")
        except Retry as exc:
            st = self.store.fail(sid, self.id, str(exc), True, time.time(), o["max_attempts"])
            self.log(f"[scan] {sid[:6]}: {st} after error: {exc}")
        except Fatal as exc:
            self.store.fail(sid, self.id, str(exc), False, time.time(), o["max_attempts"])
            self.log(f"[scan] {sid[:6]}: failed: {exc}")
        except Exception as exc:        # a bug must not stop the queue: counted as an attempt
            st = self.store.fail(sid, self.id, f"internal: {exc!r}", True, time.time(), o["max_attempts"])
            self.log(f"[scan] {sid[:6]}: {st} after internal error {exc!r}")
        finally:
            stop.set()
            shutil.rmtree(work, ignore_errors=True)
        return sid

    def download(self, images: list[dict], work: Path, lost) -> dict:
        infos = {}
        for im in images:
            if lost.is_set():
                raise Retry("lease lost")
            path = work / f"{im['idx']:04d}.jpg"
            h = hashlib.sha256()
            try:
                with open(path, "wb") as f:
                    class _Sink:
                        def write(self, b):
                            h.update(b)
                            f.write(b)
                    self.s3.get_to(im["key"], _Sink(), im["size"])
            except S3Error as exc:
                if exc.status == 404:
                    raise Fatal(f"object missing: {im['idx']}") from None
                if exc.status == 413:
                    raise Fatal(f"object larger than declared: {im['idx']}") from None
                raise Retry(f"download {im['idx']}: {exc}") from None
            except OSError as exc:
                raise Retry(f"download {im['idx']}: {exc}") from None
            if path.stat().st_size != im["size"] or h.hexdigest() != im["sha256"]:
                raise Fatal(f"checksum mismatch: {im['idx']}")
            data = path.read_bytes()
            info = jpeg_info(data)
            if info["ok"]:
                info.update(_pixels(path))
            infos[im["idx"]] = info
        return infos

    def process(self, s: dict, work: Path, lost) -> dict:
        o = self.o
        images = self.store.images(s["id"])
        if not images:
            raise Fatal("no images")
        infos = self.download(images, work, lost)          # every checksum before anything else
        qc = assess(images, infos, o)
        usable = qc.pop("_usable")
        recon = {"status": "no-backend", "reliable": False}
        if o["reconstruct_cmd"] and len(usable) >= 2:
            # blurred copies and a 3D attempt for every walk; the quality report decides what to trust
            recon = self.reconstruct(work, usable)
            qc["view"] = self.publish_view(s["id"], work, recon, usable)
            res = recon.pop("result", None) or {}
            recon.update({k: v for k, v in (("backend", res.get("status")), ("metrics", res.get("metrics")),
                                            ("privacy", (res.get("privacy") or {}).get("tool")),
                                            # where it ran (modal or local, the card) and at which profile
                                            ("compute", res.get("compute")), ("profile", res.get("profile")),
                                            ("error", res.get("error"))) if v is not None})
        if "single-angle" in qc["reasons"] or "no-orientation" in qc["reasons"]:
            limit = "insufficient-angles"
        elif "gps-imprecise" in qc["reasons"] or "gps-frozen" in qc["reasons"]:
            limit = "imprecise-gps"
        elif "too-few-usable" in qc["reasons"] or "too-short" in qc["reasons"]:
            limit = "too-few-images"
        else:
            limit = None
        if limit:
            # never a reliable reconstruction from a walk the quality check turned down
            recon["reliable"] = False
            recon["status" if recon["status"] == "no-backend" else "limited_by"] = limit
        qc["reconstruction"] = recon
        if o["lidar"] and usable:
            try:
                lat = sum(p["lat"] for p in usable) / len(usable)
                lon = sum(p["lon"] for p in usable) / len(usable)
                near = haversine_km(lat, lon, o["target"]["lat"], o["target"]["lon"]) <= float(o["target_max_km"])
                qc["lidar"] = lidar_features(usable, o["target"] if near else None, fetch=self.fetch)
            except Exception as exc:        # the reference service is down: the scan still has its QC
                qc["lidar"] = {"status": "unavailable", "error": str(exc)[:200]}
        qc["pings"] = self.pings(s, usable)
        synced = s["clock_rtt_s"] is not None and s["clock_rtt_s"] <= 2.0
        qc.update(scan_id=s["id"], region=s.get("region"), created=s["created"], clock_synced=synced, kind="qc", version=1,
                  measured_vs_predicted="lidar and pings are measurements; no radio prediction is changed by this pilot")
        return qc

    def pings(self, s: dict, usable: list[dict]) -> dict:
        if not self.wardrive_db or not Path(self.wardrive_db).exists() or not usable:
            return {"status": "no-wardrive-db"}
        from .wardrive import load
        o = self.o
        lat = sum(p["lat"] for p in usable) / len(usable)
        lon = sum(p["lon"] for p in usable) / len(usable)
        radius = max(haversine_km(lat, lon, p["lat"], p["lon"]) for p in usable) + o["match_radius_m"] / 1000
        samples = load(self.wardrive_db, (lat, lon), radius, s["created"] - 30 * 86400, s["created"] + 30 * 86400)
        window = None
        if o["pings_clock_synced"] and s["clock_rtt_s"] is not None and s["clock_rtt_s"] <= 2.0:
            window = float(o["match_window_s"])
        return match_pings(usable, samples, float(o["match_radius_m"]), time_window_s=window)

    VIEW_KINDS = {"photo": ("blurred/", ".jpg", 8_000_000), "splat": ("recon/", ".splat", 400_000_000),
                  "cameras": ("recon/", ".json", 20_000_000)}

    def publish_view(self, sid: str, work: Path, recon: dict, usable: list[dict]) -> dict:
        """Upload what the private viewer may show, under ``<prefix>/view/<scan>/``: blurred copies
        and the 3D scene, only when the backend reports that EgoBlur ran on every picture it
        returns. Paths must stay inside ``work/blurred`` or ``work/recon``. Nothing else leaves."""
        res = recon.get("result") or {}
        privacy = res.get("privacy") or {}
        blurred = {e.get("name") for e in privacy.get("images", []) if e.get("ok")}
        if recon.get("status") != "ok" or privacy.get("tool") != "egoblur-gen2" or not blurred:
            return {"status": "not-published", "reason": "no blur report"}
        root = work.resolve()
        rows = []
        for a in res.get("artifacts") or []:
            kind, rel = a.get("kind"), str(a.get("path") or "")
            spec = self.VIEW_KINDS.get(kind)
            if not spec or not rel.startswith(spec[0]) or not rel.endswith(spec[1]):
                continue
            path = (work / rel).resolve()
            # directly inside work/blurred or work/recon: "blurred/../0001.jpg" would be an original
            if path.parent != (root / spec[0]).resolve() or ".." in rel.split("/"):
                continue
            if not path.is_file() or path.stat().st_size > spec[2]:
                continue
            if kind == "photo" and path.name not in blurred:
                continue        # a picture EgoBlur did not process is never shown
            rows.append({"path": path, "key": f"{self.prefix}/view/{sid}/{spec[0]}{path.name}", "kind": kind,
                         "idx": a.get("idx") if isinstance(a.get("idx"), int) else None, "size": path.stat().st_size})
        if not any(r["kind"] == "photo" for r in rows):
            return {"status": "not-published", "reason": "no blurred picture"}
        types = {".jpg": "image/jpeg", ".splat": "application/octet-stream", ".json": "application/json"}
        try:
            for r in rows:
                self.s3.put(r["key"], r["path"].read_bytes(), content_type=types[r["path"].suffix])
        except (S3Error, OSError) as exc:
            raise Retry(f"viewer upload: {exc}") from None
        for key in self.store.set_artifacts(sid, rows, time.time()):
            try:
                self.s3.delete(key)
            except (S3Error, OSError):
                pass        # an orphan left by a reprocessing: the bucket lifecycle rule removes it
        return {"status": "published", "photos": sum(r["kind"] == "photo" for r in rows),
                "splat": any(r["kind"] == "splat" for r in rows)}

    def reconstruct(self, work: Path, usable: list[dict]) -> dict:
        """The optional external reconstruction, one at a time on the GPU. The command gets the
        picture folder, a positions file and an output path, and must write JSON there."""
        from .accel import _FileLock
        o = self.o
        (work / "positions.json").write_text(json.dumps(
            [{k: p[k] for k in ("idx", "lat", "lon", "accuracy_m", "ts", "heading", "course")} for p in usable]))
        out = work / "reconstruction.json"
        cmd = [str(x) for x in o["reconstruct_cmd"]] + [str(work), str(work / "positions.json"), str(out)]
        lock = (contextlib.nullcontext() if o["reconstruct_locks_gpu"]
                else _FileLock(os.environ.get("MESHINSIGHT_GPU_LOCK") or "/tmp/meshinsight-gpu.lock"))
        with lock:
            try:
                run = subprocess.run(cmd, capture_output=True, timeout=o["reconstruct_timeout_s"], cwd=work)
            except subprocess.TimeoutExpired:
                return {"status": "backend-timeout", "reliable": False}
        tail = run.stderr[-800:].decode("utf-8", "replace").strip()
        if tail:        # progress lines (steps, losses): no picture content, no position
            self.log(f"[scan] reconstruction: {tail}")
        if run.returncode != 0 or not out.exists():
            return {"status": "backend-failed", "reliable": False, "error": run.stderr[-300:].decode("utf-8", "replace")}
        try:
            res = json.loads(out.read_text())
        except ValueError:
            return {"status": "backend-failed", "reliable": False, "error": "invalid JSON"}
        return {"status": "ok", "reliable": bool(res.get("reliable")), "result": res}

    # ---------------------------------------------------------------- loop
    def loop(self, stop: threading.Event | None = None, once: bool = False):
        stop = stop or threading.Event()
        with _Lock(str(self.store.path) + ".worker.lock", blocking=False):
            swept = self.sweep()
            if swept:
                self.log(f"[scan] removed {swept} temporary folder(s) left by an interrupted run")
            while not stop.is_set():
                sid = self.run_once()
                if once:
                    return sid
                if sid is None:
                    stop.wait(self.o["poll_s"])


def cleanup(store: SC.ScanStore, s3, cfg: dict, now: float | None = None, log=print) -> dict:
    """Retention: originals after ``retention_days`` (abandoned and cancelled uploads at once),
    results after ``results_retention_days``, old log lines. Keys come from the database: the
    bucket is never listed. A failed deletion is retried at the next run."""
    now = time.time() if now is None else now
    o = SC.settings(cfg)
    out = {"abandoned": len(store.expire_abandoned(now)),
           "expired_in_queue": len(store.expire_stale_queue(now, o["retention_days"] * 86400)),
           "purged_scans": 0, "deleted_objects": 0, "errors": 0, "results_deleted": 0}
    for sid in store.to_purge(now, o["retention_days"] * 86400):
        try:
            for im in store.images(sid):
                out["deleted_objects"] += bool(s3.delete(im["key"]))
            store.mark_purged(sid, now)
            out["purged_scans"] += 1
        except (S3Error, OSError) as exc:
            out["errors"] += 1
            log(f"[scan] cleanup {sid[:6]}: {exc}")
    if o["results_retention_days"]:
        out["view_deleted"] = 0
        for sid, key in store.artifacts_to_purge(now, o["results_retention_days"] * 86400):
            try:
                s3.delete(key)
                store.drop_artifact(sid, key)
                out["view_deleted"] += 1
            except (S3Error, OSError) as exc:
                out["errors"] += 1
                log(f"[scan] cleanup view {sid[:6]}: {exc}")
        for sid, key in store.results_to_purge(now, o["results_retention_days"] * 86400):
            try:
                s3.delete(key)
                store.mark_purged(sid, now, results=True)
                out["results_deleted"] += 1
            except (S3Error, OSError) as exc:
                out["errors"] += 1
                log(f"[scan] cleanup results {sid[:6]}: {exc}")
    if o["positions_retention_days"] is not None:
        out["positions_deleted"] = store.forget_positions(now, o["positions_retention_days"] * 86400)
    store.trim_events(now)
    return out
