"""Street scan pilot: 3D reconstruction of a walk, from its blurred pictures only.

The worker runs it as ``street_scan.reconstruct_cmd`` (one scan at a time, under the GPU lock):

    recon-venv/bin/python meshinsight/recon.py --blur-python BLUR_PY --models DIR WORK POSITIONS OUT

It needs its own environment (Python 3.10, torch 2.4 + CUDA, gsplat 1.5.3, pycolmap-cuda12; see
deploy/digitalocean/scan-recon-setup.sh), never the dashboard's standard library core.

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
import json
import math
import subprocess
import sys
import time
from pathlib import Path

MIN_REGISTERED_SHARE = 0.7
MAX_RESIDUAL_M = 3.0
MIN_HOLDOUT_PSNR = 20.0
MAX_SIDE = 960                  # training resolution (8 GB of VRAM)
STEPS = 15000
HOLDOUT_EVERY = 8
MAX_SPLATS = 1_500_000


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
                          "--src", str(work), "--dst", str(work / "blurred"), "--report", str(report), *names],
                         capture_output=True, timeout=1200)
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


def train(views, xyz, rgb, steps=STEPS, log=None):
    """Gaussian splatting on ``views`` (list of dict: image HxWx3 float tensor, viewmat 4x4, K 3x3,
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
    for chunk in torch.split(pts, 4096):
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
        img = v["image"].to(dev, non_blocking=True)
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
            mse = float(((out[0].clamp(0, 1) - v["image"].to(dev)) ** 2).mean())
            psnr.append(10 * math.log10(1 / max(mse, 1e-10)))
    return params, (round(sum(psnr) / len(psnr), 2) if psnr else None), len(psnr)


def write_splat(params, path: Path) -> int:
    import numpy as np
    import torch
    with torch.no_grad():
        means = params["means"].detach().float().cpu().numpy()
        scales = torch.exp(params["scales"]).detach().float().cpu().numpy()
        quats = torch.nn.functional.normalize(params["quats"], dim=1).detach().float().cpu().numpy()
        alpha = torch.sigmoid(params["opacities"]).detach().float().cpu().numpy()
        rgb = torch.sigmoid(params["colors"]).detach().float().cpu().numpy()
    keep = alpha > 0.02
    order = np.argsort(-(scales.prod(1) * alpha)[keep])[:MAX_SPLATS]
    idx = np.nonzero(keep)[0][order]
    rows = np.zeros(len(idx), dtype=[("p", "<f4", 3), ("s", "<f4", 3), ("c", "u1", 4), ("q", "u1", 4)])
    rows["p"], rows["s"] = means[idx], scales[idx]
    rows["c"][:, :3] = np.clip(rgb[idx] * 255, 0, 255)
    rows["c"][:, 3] = np.clip(alpha[idx] * 255, 0, 255)
    rows["q"] = np.clip(quats[idx] * 128 + 128, 0, 255)
    path.write_bytes(rows.tobytes())
    return len(idx)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--blur-python", required=True)
    ap.add_argument("--models", type=Path, required=True)
    ap.add_argument("--steps", type=int, default=STEPS)
    ap.add_argument("work", type=Path)
    ap.add_argument("positions", type=Path)
    ap.add_argument("out", type=Path)
    args = ap.parse_args(argv)
    started = time.time()
    log = lambda m: print(f"[recon] {m}", file=sys.stderr, flush=True)  # noqa: E731
    work = args.work
    positions = {f"{p['idx']:04d}.jpg": p for p in json.loads(args.positions.read_text())}
    names = sorted(positions)
    result = {"status": "failed", "reliable": False, "artifacts": []}

    def done(**kw):
        result.update(kw, seconds=round(time.time() - started, 1))
        args.out.write_text(json.dumps(result))
        return 0

    try:
        privacy = blur(args, work, names)
    except Exception as exc:        # no blur, nothing at all
        return done(status="blur-failed", error=str(exc)[-300:])
    result["privacy"] = privacy
    blurred = [e["name"] for e in privacy["images"] if e.get("ok")]
    result["artifacts"] = [{"path": f"blurred/{n}", "kind": "photo", "idx": int(n[:4])} for n in blurred]
    if len(blurred) < 8:
        return done(status="too-few-images", metrics={"images": len(names)})
    try:
        rec = sfm(work, blurred)
    except Exception as exc:
        return done(status="sfm-failed", error=str(exc)[-300:], metrics={"images": len(blurred)})
    if rec is None or rec.num_reg_images() < 3:
        return done(status="sfm-failed", metrics={"images": len(blurred), "registered": 0})
    import numpy as np
    import torch
    from PIL import Image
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
    for k, n in enumerate(reg):
        Rwc, c, (fx, fy, cx, cy), w, h = cams[n]
        Rw = R @ Rwc                            # camera-to-world in ENU
        cw = s * (R @ c) + t
        f = min(1.0, MAX_SIDE / max(w, h))
        im = Image.open(und / n).convert("RGB")
        im = im.resize((round(w * f), round(h * f)), Image.LANCZOS)
        view = np.eye(4)
        view[:3, :3], view[:3, 3] = Rw.T, -Rw.T @ cw
        # pictures stay in (pinned) host memory: a long walk would not fit in 8 GB of VRAM
        views.append({"image": (torch.from_numpy(np.asarray(im).copy()).float() / 255.0).pin_memory(),
                      "viewmat": torch.tensor(view, dtype=torch.float32, device="cuda"),
                      "K": torch.tensor([[fx * f, 0, cx * f], [0, fy * f, cy * f], [0, 0, 1]], dtype=torch.float32, device="cuda"),
                      "holdout": len(reg) >= 2 * HOLDOUT_EVERY and k % HOLDOUT_EVERY == HOLDOUT_EVERY // 2})
        p = positions[n]
        cameras.append({"idx": int(n[:4]), "name": n, "position": [round(float(x), 4) for x in cw],
                        "rotation": [[round(float(x), 6) for x in row] for row in Rw], "fx": fx * f, "fy": fy * f,
                        "width": im.width, "height": im.height, "lat": p["lat"], "lon": p["lon"], "heading": p.get("heading")})
    try:
        params, psnr, held = train(views, xyz, rgb, steps=args.steps, log=log)
    except Exception as exc:
        return done(status="splat-failed", error=str(exc)[-300:], metrics=metrics)
    splat = work / "recon" / "scene.splat"
    metrics.update(gaussians=write_splat(params, splat), holdout_psnr_db=psnr, holdout_images=held, steps=args.steps)
    (work / "recon" / "cameras.json").write_text(json.dumps(
        {"frame": "ENU", "origin": {"lat": lat0, "lon": lon0}, "cameras": cameras}))
    result["artifacts"] += [{"path": "recon/scene.splat", "kind": "splat"}, {"path": "recon/cameras.json", "kind": "cameras"}]
    reliable = (len(reg) >= MIN_REGISTERED_SHARE * len(blurred) and metrics["residual_median_m"] <= MAX_RESIDUAL_M
                and psnr is not None and psnr >= MIN_HOLDOUT_PSNR)
    return done(status="ok", reliable=bool(reliable), metrics=metrics)


if __name__ == "__main__":
    sys.exit(main())
