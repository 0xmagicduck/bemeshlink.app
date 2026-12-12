"""Street scan pilot: 3D reconstruction of a walk, from its blurred pictures only.

The worker runs it as ``street_scan.reconstruct_cmd`` (one scan at a time, under the GPU lock):

    recon-venv/bin/python meshinsight/recon.py --blur-python BLUR_PY --models DIR WORK POSITIONS OUT

It needs its own environment (Python 3.10, torch 2.4 + CUDA, gsplat 1.5.3, pycolmap-cuda12; see
deploy/digitalocean/scan-recon-setup.sh), never the dashboard's standard library core.

With ``--remote modal`` only the blur runs here: steps 2 to 5 run on a larger Modal card
(``deploy/digitalocean/modal_scan.py``) at the ``hd`` profile, from the blurred copies alone, so no
original picture ever leaves this machine and its private bucket. If the remote call fails (no
``modal`` package or token, another meshinsight version deployed, an error), the walk is
reconstructed here at the ``local`` profile, as before.

1. Blur: ``blur.py`` (EgoBlur Gen2, in its own environment) writes ``WORK/blurred``. Without its
   report nothing is reconstructed or published.
2. Structure from motion on the blurred copies (COLMAP through pycolmap, SIFT on the GPU).
3. Georegistration in a local east-north-up frame (metres): a similarity fitted on the GPS
   positions, then the roll a nearly straight walk leaves free set by the phones' gravity (held
   upright: the image "down" axis points down), then a horizontal refit.
4. Gaussian splatting (gsplat) on the registered pictures; one picture in eight is kept out of
   training and scored (PSNR) to report how faithful the scene is.
5. ``WORK/recon/scene.splat`` (32 bytes per splat), ``WORK/recon/cameras.json`` and ``OUT``:
   status, metrics, ``reliable`` and the files the worker may publish.

``reliable`` is true only with most pictures registered, a small GPS residual and a decent
held-out PSNR: a walk with one viewing direction or a vague GPS never passes for a faithful model.
"""

from __future__ import annotations

import sys as _sys
import os as _os
# Run as a script from meshinsight/, whose signal.py would shadow the standard library's
_here = _os.path.dirname(_os.path.abspath(__file__))
_sys.path[:] = [p for p in _sys.path if _os.path.abspath(p or ".") != _here]

import argparse
import io
import json
import math
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

MIN_REGISTERED_SHARE = 0.7
MAX_RESIDUAL_M = 3.0
MIN_HOLDOUT_PSNR = 20.0
HOLDOUT_EVERY = 8
# max_side: longest side the pictures are trained at (0: as taken); steps: training iterations;
# max_splats: the most splats written for the viewer; images_on_gpu: keep every picture in VRAM
PROFILES = {
    # the home card (8 GB): pictures in pinned host memory, a third of the resolution of a 1600 px walk lost
    "local": {"max_side": 960, "steps": 15000, "max_splats": 1_500_000, "images_on_gpu": False},
    # a Modal card (48 GB): pictures as taken, twice the steps, twice the splats. A dense COLMAP
    # PatchMatch cloud as the starting points was tried on the first real walk (L40S, 2026-12-08): 14 min
    # for 46,000 fused points (a forward walk leaves small triangulation angles) and 17.8 dB held out
    # instead of 17.6: not kept
    "hd": {"max_side": 0, "steps": 30000, "max_splats": 3_000_000, "images_on_gpu": True},
}
MODAL_APP, MODAL_FUNCTION = "brumesh-scan", "reconstruct"
# A trusted compute worker (meshinsight/compute/offload.py): the hd profile needs a large card, and
# gets the Modal function's time.
WORKER_RUNTIME, WORKER_GPU_MB = 3000, 20000
PICTURE = re.compile(r"^[0-9]{4}\.jpg$")


def version() -> str:
    """meshinsight's version, read from the package beside this file (it runs as a script)."""
    text = Path(__file__).with_name("__init__.py").read_text()
    return re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)


# --------------------------------------------------------------------------- geometry (numpy)
def enu(lat, lon, lat0, lon0):
    return ((lon - lon0) * 111_320.0 * math.cos(math.radians(lat0)), (lat - lat0) * 110_574.0, 0.0)


def umeyama(src, dst, with_scale=True):
    """Similarity (s, R, t) with dst ~ s R src + t, least squares (Umeyama 1991)."""
    import numpy as np
    src, dst = np.asarray(src, float), np.asarray(dst, float)
    mu_s, mu_d = src.mean(0), dst.mean(0)
    a, b = src - mu_s, dst - mu_d
    cov = b.T @ a / len(src)
    U, D, Vt = np.linalg.svd(cov)
    S = np.eye(src.shape[1])
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[-1, -1] = -1
    R = U @ S @ Vt
    var = (a ** 2).sum() / len(src)
    s = float(np.trace(np.diag(D) @ S) / var) if with_scale and var > 0 else 1.0
    return s, R, mu_d - s * R @ mu_s


def robust_umeyama(src, dst, rounds=3):
    """Umeyama, refitted without the points beyond 3x the median residual."""
    import numpy as np
    src, dst = np.asarray(src, float), np.asarray(dst, float)
    keep = np.ones(len(src), bool)
    for _ in range(rounds):
        s, R, t = umeyama(src[keep], dst[keep])
        res = np.linalg.norm((s * (R @ src.T)).T + t - dst, axis=1)
        new = res <= max(3 * np.median(res[keep]), 1.0)
        if new.sum() < 3 or (new == keep).all():
            break
        keep = new
    return s, R, t


def rotation_between(a, b):
    """The smallest rotation taking unit vector a to unit vector b (Rodrigues)."""
    import numpy as np
    a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
    v, c = np.cross(a, b), float(a @ b)
    if np.linalg.norm(v) < 1e-9:
        return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
    K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + K + K @ K * ((1 - c) / (np.linalg.norm(v) ** 2))


def georegister(centers, downs, targets):
    """A similarity T(x) = s R x + t from the SfM frame to east-north-up metres.

    centers: camera centres (SfM), downs: each camera's image-down axis in the SfM frame,
    targets: GPS positions in ENU (z = 0). Returns (s, R, t, residuals_m)."""
    import numpy as np
    centers, downs, targets = (np.asarray(x, float) for x in (centers, downs, targets))
    s, R, t = robust_umeyama(centers, targets)
    # gravity: the mean image-down direction, once mapped, must point to -z
    g = (R @ downs.T).T.mean(0)
    Rg = rotation_between(g, np.array([0.0, 0.0, -1.0]))
    mapped = (s * (R @ centers.T)).T + t
    pivot = mapped.mean(0)
    R, t = Rg @ R, Rg @ (t - pivot) + pivot
    # horizontal refit (yaw, scale, east/north shift); heights stay where gravity left them
    mapped = (s * (R @ centers.T)).T + t
    s2, R2, t2 = robust_umeyama(mapped[:, :2], targets[:, :2])
    R3 = np.eye(3)
    R3[:2, :2] = R2
    s, R = s * s2, R3 @ R
    t = s2 * (R3 @ t)
    t[:2] += t2
    t[2] = t[2] - float(np.median(((s * (R @ centers.T)).T + t)[:, 2])) + 1.5     # phones about 1.5 m above the walk
    res = np.linalg.norm(((s * (R @ centers.T)).T + t)[:, :2] - targets[:, :2], axis=1)
    return s, R, t, res


# --------------------------------------------------------------------------- steps
def blur(args, work: Path, names: list[str]) -> dict:
    report = work / "blur-report.json"
    run = subprocess.run([args.blur_python, "-I", str(Path(__file__).with_name("blur.py")), "--models", str(args.models),
                          "--src", str(work), "--dst", str(work / "blurred"), "--report", str(report),
                          "--device", args.blur_device, *names],
                         capture_output=True, timeout=args.blur_timeout)
    if run.returncode != 0 or not report.exists():
        raise RuntimeError("blur failed: " + run.stderr[-400:].decode("utf-8", "replace"))
    return json.loads(report.read_text())


def _call(x):
    return x() if callable(x) else x


def sfm(work: Path, names: list[str]):
    import pycolmap
    root = work / "recon"
    root.mkdir(exist_ok=True)
    db, images = root / "database.db", work / "blurred"
    reader = pycolmap.ImageReaderOptions()
    reader.camera_model = "SIMPLE_RADIAL"           # one phone, one lens: shared intrinsics
    pycolmap.extract_features(db, images, image_names=names, camera_mode=pycolmap.CameraMode.SINGLE,
                              reader_options=reader, device=pycolmap.Device.auto)
    if len(names) <= 150:
        pycolmap.match_exhaustive(db, device=pycolmap.Device.auto)
    else:
        pycolmap.match_sequential(db, device=pycolmap.Device.auto)
    (root / "sparse").mkdir(exist_ok=True)
    (root / "sparse-best").mkdir(exist_ok=True)
    # a walk filmed forwards: small triangulation angles, forward motion between neighbours. COLMAP's
    # defaults (16 degrees, forward motion up to 0.95) registered 46 to 71 of 78 pictures of the first
    # real walk depending on the run; a fixed seed keeps reruns comparable
    opts = pycolmap.IncrementalPipelineOptions()
    opts.random_seed = 1
    opts.mapper.init_min_tri_angle = 4.0
    opts.mapper.init_max_forward_motion = 0.995
    opts.mapper.abs_pose_min_num_inliers = 15
    opts.structure_less_registration_fallback = True
    maps = pycolmap.incremental_mapping(db, images, root / "sparse", options=opts)
    if not maps:
        return None
    rec = max(maps.values(), key=lambda r: r.num_reg_images())
    und = root / "undistorted"
    rec.write(str(root / "sparse-best"))
    pycolmap.undistort_images(str(und), str(root / "sparse-best"), str(images), output_type="COLMAP")
    return pycolmap.Reconstruction(str(und / "sparse"))


def poses(rec):
    """name -> (R_world_from_cam 3x3, centre 3, camera params, width, height), points (xyz, rgb)."""
    import numpy as np
    out = {}
    for img in rec.images.values():
        if not _call(img.has_pose):
            continue
        cfw = _call(img.cam_from_world)
        Rcw = np.asarray(cfw.rotation.matrix())
        tcw = np.asarray(cfw.translation)
        cam = rec.cameras[img.camera_id]
        out[img.name] = (Rcw.T, -Rcw.T @ tcw, list(cam.params), cam.width, cam.height)
    xyz = np.array([p.xyz for p in rec.points3D.values()], float)
    rgb = np.array([p.color for p in rec.points3D.values()], float) / 255.0
    return out, xyz, rgb


def ssim(a, b):
    import torch
    import torch.nn.functional as F
    g = torch.exp(-((torch.arange(11, device=a.device) - 5.0) ** 2) / (2 * 1.5 ** 2))
    w = (g[:, None] * g[None, :])
    w = (w / w.sum()).expand(3, 1, 11, 11)
    a, b = a.permute(0, 3, 1, 2), b.permute(0, 3, 1, 2)
    mu_a, mu_b = F.conv2d(a, w, padding=5, groups=3), F.conv2d(b, w, padding=5, groups=3)
    va = F.conv2d(a * a, w, padding=5, groups=3) - mu_a ** 2
    vb = F.conv2d(b * b, w, padding=5, groups=3) - mu_b ** 2
    cab = F.conv2d(a * b, w, padding=5, groups=3) - mu_a * mu_b
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    return (((2 * mu_a * mu_b + c1) * (2 * cab + c2)) / ((mu_a ** 2 + mu_b ** 2 + c1) * (va + vb + c2))).mean()


def train(views, xyz, rgb, steps=PROFILES["local"]["steps"], log=None):
    """Gaussian splatting on ``views`` (list of dict: image HxWx3 uint8 tensor, viewmat 4x4, K 3x3,
    holdout flag). Returns the splat tensors and the held-out PSNR."""
    import numpy as np
    import torch
    from gsplat import rasterization
    from gsplat.strategy import DefaultStrategy
    dev = "cuda"
    pts = torch.tensor(xyz, dtype=torch.float32, device=dev)
    centers = torch.stack([torch.linalg.inv(v["viewmat"])[:3, 3] for v in views])
    scene_scale = float((centers - centers.mean(0)).norm(dim=1).max()) * 1.1 + 1e-3
    # initial scale: mean distance to the 3 nearest points
    d = []
    for chunk in torch.split(pts, max(256, int(2e8 // max(1, len(pts))))):      # a dense cloud: smaller chunks
        d.append(torch.cdist(chunk, pts).topk(4, largest=False).values[:, 1:].mean(1))
    dist = torch.cat(d).clamp_min(1e-3)
    n = len(pts)
    params = torch.nn.ParameterDict({
        "means": torch.nn.Parameter(pts),
        "scales": torch.nn.Parameter(torch.log(dist)[:, None].repeat(1, 3)),
        "quats": torch.nn.Parameter(torch.rand(n, 4, device=dev)),
        "opacities": torch.nn.Parameter(torch.logit(torch.full((n,), 0.1, device=dev))),
        "colors": torch.nn.Parameter(torch.logit(torch.tensor(rgb, dtype=torch.float32, device=dev).clamp(0.02, 0.98))),
    })
    lrs = {"means": 1.6e-4 * scene_scale, "scales": 5e-3, "quats": 1e-3, "opacities": 5e-2, "colors": 2.5e-3}
    opt = {k: torch.optim.Adam([{"params": params[k], "lr": lr, "name": k}], eps=1e-15) for k, lr in lrs.items()}
    decay = 0.01 ** (1.0 / steps)
    # densification: on the first real walk 0.0006 gave 47k splats (18 dB held out, blurry) and
    # gsplat's default 0.0002 gave 1.7M for 46 views (16 dB: it learnt the training views)
    strategy = DefaultStrategy(refine_stop_iter=int(steps * 0.6), reset_every=3000, grow_grad2d=0.0003, verbose=False)
    strategy.check_sanity(params, opt)
    state = strategy.initialize_state(scene_scale=scene_scale)
    train_views = [v for v in views if not v["holdout"]] or views
    rnd = np.random.default_rng(1)
    for step in range(steps):
        v = train_views[int(rnd.integers(len(train_views)))]
        img = v["image"].to(dev, non_blocking=True).float() / 255.0      # pictures are kept as bytes
        h, w = img.shape[:2]
        out, _, info = rasterization(params["means"], params["quats"], torch.exp(params["scales"]),
                                     torch.sigmoid(params["opacities"]), torch.sigmoid(params["colors"]),
                                     v["viewmat"][None], v["K"][None], w, h, packed=False)
        strategy.step_pre_backward(params, opt, state, step, info)
        loss = 0.8 * (out[0] - img).abs().mean() + 0.2 * (1 - ssim(out, img[None]))
        loss.backward()
        for o in opt.values():
            o.step()
            o.zero_grad(set_to_none=True)
        for g in opt["means"].param_groups:
            g["lr"] *= decay
        strategy.step_post_backward(params, opt, state, step, info, packed=False)
        if log and step % 1000 == 0:
            log(f"step {step} loss {float(loss):.4f} splats {len(params['means'])}")
    psnr = []
    with torch.no_grad():
        for v in views:
            if not v["holdout"]:
                continue
            h, w = v["image"].shape[:2]
            out, _, _ = rasterization(params["means"], params["quats"], torch.exp(params["scales"]),
                                      torch.sigmoid(params["opacities"]), torch.sigmoid(params["colors"]),
                                      v["viewmat"][None], v["K"][None], w, h, packed=False)
            mse = float(((out[0].clamp(0, 1) - v["image"].to(dev).float() / 255.0) ** 2).mean())
            psnr.append(10 * math.log10(1 / max(mse, 1e-10)))
    return params, (round(sum(psnr) / len(psnr), 2) if psnr else None), len(psnr)


def write_splat(params, path: Path, max_splats: int = PROFILES["local"]["max_splats"]) -> int:
    import numpy as np
    import torch
    with torch.no_grad():
        means = params["means"].detach().float().cpu().numpy()
        scales = torch.exp(params["scales"]).detach().float().cpu().numpy()
        quats = torch.nn.functional.normalize(params["quats"], dim=1).detach().float().cpu().numpy()
        alpha = torch.sigmoid(params["opacities"]).detach().float().cpu().numpy()
        rgb = torch.sigmoid(params["colors"]).detach().float().cpu().numpy()
    keep = alpha > 0.02
    order = np.argsort(-(scales.prod(1) * alpha)[keep])[:max_splats]
    idx = np.nonzero(keep)[0][order]
    rows = np.zeros(len(idx), dtype=[("p", "<f4", 3), ("s", "<f4", 3), ("c", "u1", 4), ("q", "u1", 4)])
    rows["p"], rows["s"] = means[idx], scales[idx]
    rows["c"][:, :3] = np.clip(rgb[idx] * 255, 0, 255)
    rows["c"][:, 3] = np.clip(alpha[idx] * 255, 0, 255)
    rows["q"] = np.clip(quats[idx] * 128 + 128, 0, 255)
    path.write_bytes(rows.tobytes())
    return len(idx)


def reconstruct(work: Path, blurred: list[str], positions: dict, opts: dict, log=None) -> dict:
    """Steps 2 to 5 on ``work/blurred``: the result (status, reliable, metrics, artifacts under
    ``recon/``), with ``work/recon/scene.splat`` and ``work/recon/cameras.json`` written."""
    log = log or (lambda m: None)
    t0 = time.time()
    try:
        rec = sfm(work, blurred)
    except Exception as exc:
        return {"status": "sfm-failed", "error": str(exc)[-300:], "metrics": {"images": len(blurred)}}
    if rec is None or rec.num_reg_images() < 3:
        return {"status": "sfm-failed", "metrics": {"images": len(blurred), "registered": 0}}
    import numpy as np
    import torch
    from PIL import Image
    sfm_s = time.time() - t0
    cams, xyz, rgb = poses(rec)
    reg = sorted(n for n in cams if n in positions)
    lat0 = sum(positions[n]["lat"] for n in reg) / len(reg)
    lon0 = sum(positions[n]["lon"] for n in reg) / len(reg)
    centers = np.array([cams[n][1] for n in reg])
    downs = np.array([cams[n][0][:, 1] for n in reg])
    targets = np.array([enu(positions[n]["lat"], positions[n]["lon"], lat0, lon0) for n in reg])
    s, R, t, res = georegister(centers, downs, targets)
    metrics = {"images": len(blurred), "registered": len(reg), "points": int(len(xyz)),
               "residual_median_m": round(float(np.median(res)), 2), "residual_p90_m": round(float(np.percentile(res, 90)), 2)}
    xyz = (s * (R @ xyz.T)).T + t
    views, cameras = [], []
    und = work / "recon" / "undistorted" / "images"
    max_side = int(opts["max_side"] or 0)
    for k, n in enumerate(reg):
        Rwc, c, (fx, fy, cx, cy), w, h = cams[n]
        Rw = R @ Rwc                            # camera-to-world in ENU
        cw = s * (R @ c) + t
        f = min(1.0, max_side / max(w, h)) if max_side else 1.0
        im = Image.open(und / n).convert("RGB")
        if f < 1.0:
            im = im.resize((round(w * f), round(h * f)), Image.LANCZOS)
        view = np.eye(4)
        view[:3, :3], view[:3, 3] = Rw.T, -Rw.T @ cw
        pixels = torch.from_numpy(np.asarray(im).copy())
        # on the home card the pictures stay in (pinned) host memory: a long walk would not fit in 8 GB
        # of VRAM; a large card keeps them, as bytes, beside the splats
        pixels = pixels.to("cuda") if opts["images_on_gpu"] else pixels.pin_memory()
        views.append({"image": pixels,
                      "viewmat": torch.tensor(view, dtype=torch.float32, device="cuda"),
                      "K": torch.tensor([[fx * f, 0, cx * f], [0, fy * f, cy * f], [0, 0, 1]], dtype=torch.float32, device="cuda"),
                      "holdout": len(reg) >= 2 * HOLDOUT_EVERY and k % HOLDOUT_EVERY == HOLDOUT_EVERY // 2})
        p = positions[n]
        cameras.append({"idx": int(n[:4]), "name": n, "position": [round(float(x), 4) for x in cw],
                        "rotation": [[round(float(x), 6) for x in row] for row in Rw], "fx": fx * f, "fy": fy * f,
                        "width": im.width, "height": im.height, "lat": p["lat"], "lon": p["lon"], "heading": p.get("heading")})
    t1 = time.time()
    try:
        params, psnr, held = train(views, xyz, rgb, steps=opts["steps"], log=log)
    except Exception as exc:
        return {"status": "splat-failed", "error": str(exc)[-300:], "metrics": metrics}
    splat = work / "recon" / "scene.splat"
    metrics.update(gaussians=write_splat(params, splat, opts["max_splats"]), holdout_psnr_db=psnr, holdout_images=held,
                   steps=opts["steps"], train_side=max(cameras[0]["width"], cameras[0]["height"]),
                   sfm_s=round(sfm_s, 1), train_s=round(time.time() - t1, 1))
    (work / "recon" / "cameras.json").write_text(json.dumps(
        {"frame": "ENU", "origin": {"lat": lat0, "lon": lon0}, "cameras": cameras}))
    reliable = (len(reg) >= MIN_REGISTERED_SHARE * len(blurred) and metrics["residual_median_m"] <= MAX_RESIDUAL_M
                and psnr is not None and psnr >= MIN_HOLDOUT_PSNR)
    return {"status": "ok", "reliable": bool(reliable), "metrics": metrics,
            "artifacts": [{"path": "recon/scene.splat", "kind": "splat"}, {"path": "recon/cameras.json", "kind": "cameras"}]}


class gpu_lock:
    """flock on ``path`` (the worker's MESHINSIGHT_GPU_LOCK) around local GPU work, with
    ``street_scan.reconstruct_locks_gpu``; no path, no lock."""

    def __init__(self, path):
        self.path, self.fh = path, None

    def __enter__(self):
        if self.path:
            import fcntl
            self.fh = open(self.path, "a+")
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self.fh:
            self.fh.close()         # closing releases the flock


def device() -> dict:
    """The card this runs on, for the report."""
    try:
        import torch
        p = torch.cuda.get_device_properties(0)
        return {"gpu": p.name, "vram_gb": round(p.total_memory / 2 ** 30, 1)}
    except Exception:
        return {"gpu": None}


# --------------------------------------------------------------------------- remote (Modal)
# What crosses: the blurred copies, their positions and the profile one way; the result, the splats
# and the cameras back. Nothing is unpickled, and only these names are read from either archive.
RESULT_FILES = ("result.json", "recon/scene.splat", "recon/cameras.json")


def _add(tar: tarfile.TarFile, name: str, data: bytes):
    info = tarfile.TarInfo(name)
    info.size, info.mtime, info.mode = len(data), 0, 0o600
    tar.addfile(info, io.BytesIO(data))


def _members(raw: bytes, allowed) -> dict:
    """name -> bytes for the regular files of a tar whose name ``allowed`` accepts; nothing is
    written from a name, so no path in the archive can reach outside the folder."""
    out = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
        for m in tar:
            if m.isfile() and allowed(m.name) and m.name not in out:
                out[m.name] = tar.extractfile(m).read()
    return out


def job(work: Path, blurred: list[str], positions: dict, opts: dict) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:") as tar:
        _add(tar, "job.json", json.dumps({"version": version(), "opts": opts,
                                          "positions": {n: positions[n] for n in blurred}}).encode())
        for n in blurred:
            _add(tar, f"blurred/{n}", (work / "blurred" / n).read_bytes())
    return buf.getvalue()


def run_job(payload: bytes, log=None, where: str = "modal") -> bytes:
    """The remote side, the body of the Modal function or of a trusted worker's job (``where``):
    the job's walk reconstructed, its result and files as a tar. A job from another meshinsight
    version is refused."""
    log = log or (lambda m: print(f"[recon] {m}", file=sys.stderr, flush=True))
    files = _members(payload, lambda n: n == "job.json" or (n.startswith("blurred/") and bool(PICTURE.match(n[8:]))))
    spec = json.loads(files.pop("job.json", b"{}") or b"{}")
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory(prefix="scan-") as tmp, tarfile.open(fileobj=buf, mode="w:") as tar:
        if spec.get("version") != version():
            res = {"status": "refused", "error": f"version {spec.get('version')} != {version()}"}
        else:
            work = Path(tmp)
            (work / "blurred").mkdir()
            for name, data in files.items():
                (work / name).write_bytes(data)
            blurred = sorted(n[8:] for n in files)
            positions = {n: p for n, p in (spec.get("positions") or {}).items() if n in set(blurred)}
            opts = {**PROFILES["hd"], **(spec.get("opts") or {})}
            res = reconstruct(work, [n for n in blurred if n in positions], positions, opts, log=log)
            for a in res.get("artifacts", []):
                _add(tar, a["path"], (work / a["path"]).read_bytes())
        res.update(version=version(), compute={"where": where, **device()})
        _add(tar, "result.json", json.dumps(res).encode())
    return buf.getvalue()


def call_modal(app: str, job_path: str, out_path: str) -> int:
    """The Modal call alone, run by an interpreter that has the ``modal`` client (it needs Python
    3.11 or later; the reconstruction environment is 3.10): job tar in, result tar out."""
    import modal
    raw = modal.Function.from_name(app, MODAL_FUNCTION).remote(Path(job_path).read_bytes())
    Path(out_path).write_bytes(raw)
    return 0


def remote_chain(work: Path, blurred: list[str], positions: dict, opts: dict, providers, **kwargs) -> dict | None:
    """``remote`` with each provider in turn ("worker", "modal"), the first result, or None."""
    for provider in providers:
        res = remote(work, blurred, positions, opts, provider=provider, **kwargs)
        if res is not None:
            return res
    return None


def remote(work: Path, blurred: list[str], positions: dict, opts: dict, app: str = MODAL_APP,
           modal_python: str | None = None, timeout: float = 3300, log=None, provider: str = "modal",
           offload_python: str | None = None, offload_root: str | None = None) -> dict | None:
    """``reconstruct`` on Modal or on a trusted compute worker (``provider``), its files written
    under ``work/recon``; None when that side cannot be used (the caller then tries the next one,
    then reconstructs here). The worker is reached through ``python -m meshinsight.compute
    offload`` run by ``offload_python``, the site's interpreter: this one has torch, not the queue."""
    log = log or (lambda m: None)
    job_path, out_path = work / "remote-job.tar", work / "remote-result.tar"
    if provider == "worker":
        cmd = [offload_python or sys.executable, "-m", "meshinsight.compute", "offload", "street-recon-v1",
               str(job_path), str(out_path), "--resource", "gpu", "--runtime", str(WORKER_RUNTIME),
               "--priority", "5", "--gpu-memory-mb", str(WORKER_GPU_MB)]
        # the private input's upload and the result's download come on top of the job's runtime
        cwd, timeout = offload_root or str(Path(__file__).resolve().parents[1]), WORKER_RUNTIME + 600
    else:
        cmd = [modal_python or sys.executable, "-I", str(Path(__file__).resolve()), "--call-modal", app,
               str(job_path), str(out_path)]
        cwd = None
    try:
        t0 = time.time()
        job_path.write_bytes(job(work, blurred, positions, opts))
        run = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=cwd)
        if run.returncode != 0 or not out_path.exists():
            raise RuntimeError(run.stderr[-300:].decode("utf-8", "replace").strip())
        files = _members(out_path.read_bytes(), lambda n: n in RESULT_FILES)
        res = json.loads(files.pop("result.json"))
    except Exception as exc:        # any failure of the remote side falls back to the local card
        log(f"{provider} reconstruction failed: {exc!r}")
        return None
    finally:
        for f in (job_path, out_path):
            f.unlink(missing_ok=True)
    if res.get("version") != version() or res.get("status") == "refused":
        log(f"remote reconstruction refused ({res.get('error') or res.get('version')})")
        return None
    if provider == "worker" and res.get("status") not in ("ok", "sfm-failed"):
        # a card too small for the hd profile, a broken image: Modal's larger card may succeed
        # (an SfM failure comes from the walk itself and stays final)
        log(f"worker reconstruction failed ({res.get('status')}): next provider")
        return None
    (work / "recon").mkdir(exist_ok=True)
    for name, data in files.items():
        (work / name).write_bytes(data)
    # only the files that came back are declared
    res["artifacts"] = [a for a in res.get("artifacts") or [] if a.get("path") in files]
    res.setdefault("compute", {})["round_trip_s"] = round(time.time() - t0, 1)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--blur-python", required=True)
    ap.add_argument("--blur-device", choices=("cuda", "cpu"), default="cuda")
    ap.add_argument("--blur-timeout", type=int, default=1200)
    ap.add_argument("--models", type=Path, required=True)
    ap.add_argument("--remote", help="worker, modal or worker,modal: reconstruct there (hd profile), here if all fail")
    ap.add_argument("--require-remote", action="store_true", help="return a partial result if the remote sides fail")
    ap.add_argument("--offload-python", help="interpreter that reaches the compute queue (default: this one)")
    ap.add_argument("--offload-root", help="folder holding meshinsight/ for --offload-python")
    ap.add_argument("--modal-app", default=_os.environ.get("BRUMESH_SCAN_APP", MODAL_APP))
    ap.add_argument("--modal-python", help="interpreter with the modal client (default: this one)")
    ap.add_argument("--gpu-lock", help="hold this flock only around local GPU work (blur, local reconstruction)")
    ap.add_argument("--profile", choices=sorted(PROFILES), help="default: hd with --remote, local otherwise")
    ap.add_argument("--steps", type=int)
    ap.add_argument("--max-side", type=int)
    ap.add_argument("--max-splats", type=int)
    ap.add_argument("work", type=Path)
    ap.add_argument("positions", type=Path)
    ap.add_argument("out", type=Path)
    args = ap.parse_args(argv)
    if args.require_remote and not args.remote:
        ap.error("--require-remote requires --remote")
    providers = [p.strip() for p in (args.remote or "").split(",") if p.strip()]
    if any(p not in ("worker", "modal") for p in providers):
        ap.error("--remote takes worker, modal or worker,modal")
    started = time.time()
    log = lambda m: print(f"[recon] {m}", file=sys.stderr, flush=True)  # noqa: E731
    work = args.work
    positions = {f"{p['idx']:04d}.jpg": p for p in json.loads(args.positions.read_text())}
    names = sorted(positions)
    result = {"status": "failed", "reliable": False, "artifacts": []}
    overrides = {k: v for k, v in (("steps", args.steps), ("max_side", args.max_side), ("max_splats", args.max_splats))
                 if v is not None}

    def done(**kw):
        result.update(kw, seconds=round(time.time() - started, 1))
        args.out.write_text(json.dumps(result))
        return 0

    try:
        with gpu_lock(args.gpu_lock):
            privacy = blur(args, work, names)
    except Exception as exc:        # no blur, nothing at all
        return done(status="blur-failed", error=str(exc)[-300:])
    result["privacy"] = privacy
    blurred = [e["name"] for e in privacy["images"] if e.get("ok")]
    photos = [{"path": f"blurred/{n}", "kind": "photo", "idx": int(n[:4])} for n in blurred]
    result["artifacts"] = photos
    if len(blurred) < 8:
        return done(status="too-few-images", metrics={"images": len(names)})
    res = None
    if args.remote:
        opts = {**PROFILES[args.profile or "hd"], **overrides}
        log(f"reconstructing remotely ({', '.join(providers)}), longest side {opts['max_side'] or 'as taken'}, {opts['steps']} steps")
        res = remote_chain(work, blurred, positions, opts, providers, app=args.modal_app, modal_python=args.modal_python,
                           offload_python=args.offload_python, offload_root=args.offload_root, log=log)
        if res is not None:
            res["profile"] = args.profile or "hd"
    if res is None and args.require_remote:
        return done(status="remote-failed", compute={"where": args.remote, "remote_failed": True})
    if res is None:
        opts = {**PROFILES[args.profile if args.profile and not args.remote else "local"], **overrides}
        with gpu_lock(args.gpu_lock):
            res = reconstruct(work, blurred, positions, opts, log=log)
        res.update(profile="local" if args.remote else (args.profile or "local"),
                   compute={"where": "local", **device(), **({"remote_failed": True} if args.remote else {})})
    res.pop("version", None)
    res["artifacts"] = photos + res.get("artifacts", [])
    return done(**res)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--call-modal"] and len(sys.argv) == 5:
        sys.exit(call_modal(*sys.argv[2:5]))
    sys.exit(main())
