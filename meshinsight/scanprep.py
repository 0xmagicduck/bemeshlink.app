"""From the photos of a repeater to its 3D model, the part that volunteers never see (``scans``, cli.py).

Photos stay on this server, or go to another machine of its owner (scans.py: prepare_job). They become positions (COLMAP,
on the processor) and cut-outs (a neural network, ONNX Runtime). A community worker receives black and white outlines of them and gives back where the surface lies
(repeatermesh.py); the site makes the shape from there and paints it with the cut-outs (scanpaint.py). One picture in eight is kept from both: the model is drawn
from there and must look like it. Only then does the site write the file that the map reads.

Needs the ``scan`` extra (pycolmap, onnxruntime, Pillow) with NumPy, SciPy and Numba; nothing else imports this.
"""
from __future__ import annotations

import io
import json
import math
import shutil
import struct
import sys
import zlib
from pathlib import Path

import numpy as np
from numba import njit
from scipy import ndimage as ndi

from . import repeatermesh as mesh
from .repeatermesh import View
from .scanpaint import draw, skin

THREADS = 4                     # of the server's eight: the analysis runs beside (deploy/home/run.py)
LEAST, SIDE = 20, 1600          # photos placed in space, and the longest side of those COLMAP and the texture use
CROP, NETWORK = 1000, 1024      # longest side of a cut-out, and side of the network's input
PIXELS = 40_000_000             # of all the cut-outs together: a wide repeater in 90 photos would take gigabytes to paint
COARSE = 4                      # masks are read that many times smaller to find where the repeater stands
FINE, SHARED, BESIDE = 256, 0.8, 20       # cells along the repeater, the voices a cell needs, and the degrees within which pictures share one
HOLD = 8                        # one picture in HOLD judges the result
SECTORS, ROUND = 12, 9          # the tour in slices of 30 degrees, and how many must hold a picture
MAGIC, MOST_FACES = b"BMLOWN", 20000        # the file of a model, and what frontend/src/lib/engines/scanned.js takes


class Redo(Exception):
    """The photos do not allow a good model; ``code`` tells the owner what to do about it (web/repeater.js)."""

    def __init__(self, code, **details):
        super().__init__(code)
        self.code, self.details = code, details


class Refused(ValueError):
    """What a worker sent back is not the answer to these outlines."""


# ------------------------------------------------------------- where each photo was taken
def positions(folder: Path, work: Path) -> dict:
    """{name: (camera (f, cx, cy, k1, w, h), R, t)} of the photos COLMAP can place together. ``folder`` holds one
    folder per size of picture: each is one camera."""
    import pycolmap
    pycolmap.logging.minloglevel = 2
    base, cpu = work / "colmap.db", pycolmap.Device.cpu
    extraction, reader = pycolmap.FeatureExtractionOptions(), pycolmap.ImageReaderOptions()
    extraction.num_threads, extraction.use_gpu, extraction.max_image_size = THREADS, False, SIDE
    extraction.sift.max_num_features = 4096
    reader.camera_model = "SIMPLE_RADIAL"
    pycolmap.extract_features(base, folder, camera_mode=pycolmap.CameraMode.PER_FOLDER, reader_options=reader,
                              extraction_options=extraction, device=cpu)
    matching, mapping = pycolmap.FeatureMatchingOptions(), pycolmap.IncrementalPipelineOptions()
    matching.num_threads, matching.use_gpu = THREADS, False
    pycolmap.match_exhaustive(base, matching_options=matching, device=cpu)
    mapping.num_threads, mapping.min_model_size = THREADS, 8
    found = pycolmap.incremental_mapping(base, folder, work, options=mapping)
    out = {}
    if found:
        best = max(found.values(), key=lambda m: m.num_reg_images())
        for image in best.images.values():
            if image.has_pose:
                camera, pose = best.cameras[image.camera_id], image.cam_from_world().matrix()
                out[image.name] = ((*map(float, camera.params), camera.width, camera.height), pose[:, :3], pose[:, 3])
    return out


# ---------------------------------------------------------------------------- the cut-out
class Cutter:
    """The network that finds what a photo is about (BiRefNet v2 lite), as a mask from 0 to 1."""

    def __init__(self, model):
        import os
        os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")         # its official build reports to Microsoft otherwise
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads, options.enable_cpu_mem_arena = THREADS, False
        self.net = onnxruntime.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        self.name = self.net.get_inputs()[0].name

    def __call__(self, image) -> np.ndarray:
        from PIL import Image
        x = np.asarray(image.resize((NETWORK, NETWORK), Image.BILINEAR), np.float32) / 255
        x = ((x - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)).transpose(2, 0, 1)[None]
        y = np.asarray(self.net.run(None, {self.name: x})[-1], np.float32).squeeze()
        if y.min() < -0.01 or y.max() > 1.01:
            y = 1 / (1 + np.exp(-y))
        return np.asarray(Image.fromarray((y * 255).clip(0, 255).astype(np.uint8)).resize(image.size, Image.BILINEAR))


class Photo(View):
    """A photo in its place, without the curve of the lens; ``soft``: the network's mask."""

    def __init__(self, name, camera, R, t, image, soft):
        f, cx, cy, k1, w, h = camera
        super().__init__(f, cx - 0.5, cy - 0.5, R, t, None, np.asarray(image, np.uint8))
        self.name = name
        x, y = np.meshgrid((np.arange(w) - self.k[1]) / f, (np.arange(h) - self.k[2]) / f)
        bend = 1 + k1 * (x * x + y * y)
        at = [(y * bend * f + self.k[2]).astype(np.float32), (x * bend * f + self.k[1]).astype(np.float32)]
        self.rgb = np.stack([ndi.map_coordinates(self.rgb[..., c], at, order=1, mode="nearest") for c in range(3)], -1)
        self.soft = ndi.map_coordinates(soft, at, order=1, mode="constant")
        self.mask = self.soft > 127


def level(photos):
    """Turn the world so that z goes up: nobody tilts a phone sideways on purpose, so the pictures' x axes lie flat."""
    sideways = np.stack([p.R[0] for p in photos]).astype(float)
    up = np.linalg.eigh(sideways.T @ sideways)[1][:, 0]
    up *= -np.sign(sum(p.R[1] @ up for p in photos)) or 1
    x = np.cross([1.0, 0, 0] if abs(up[0]) < 0.9 else [0, 1.0, 0], up)
    x /= np.linalg.norm(x)
    turn = np.stack([x, np.cross(up, x), up])
    for p in photos:
        p.R = (p.R @ turn.T).astype(np.float32)
        p.eye = -p.R.T @ p.t


# ------------------------------------------------------------------------ what they all show
@njit(cache=True, nogil=True, fastmath=True)
def _vote(inside, seen, lo, step, soft, k, R, t, voice):
    nx, ny, nz = seen.shape
    h, w = soft.shape
    for i in range(nx):
        x = lo[0] + i * step[0]
        for j in range(ny):
            y = lo[1] + j * step[1]
            for n in range(nz):
                z = lo[2] + n * step[2]
                q = R[2, 0] * x + R[2, 1] * y + R[2, 2] * z + t[2]
                if q < 1e-3:
                    continue
                u = k[0] * (R[0, 0] * x + R[0, 1] * y + R[0, 2] * z + t[0]) / q + k[1]
                v = k[0] * (R[1, 0] * x + R[1, 1] * y + R[1, 2] * z + t[1]) / q + k[2]
                if 0 <= u < w - 1 and 0 <= v < h - 1:
                    seen[i, j, n] += voice
                    inside[i, j, n] += voice * (soft[int(v + 0.5), int(u + 0.5)] > 127)


def _agree(photos, lo, hi, cells):
    size = np.maximum(8, np.ceil((hi - lo) / np.max(hi - lo) * cells)).astype(int)
    step = (hi - lo) / (size - 1)
    inside, seen = np.zeros(size, np.int16), np.zeros(size, np.int16)
    for p in photos:
        # a cell counts as soon as the mask touches it: an antenna is thinner than the first cells
        reach = round(0.9 * float(np.max(step)) * float(p.k[0]) / COARSE / max(1e-6, float(np.linalg.norm(p.eye - (lo + hi) / 2))))
        h, w = (n // COARSE for n in p.soft.shape)
        soft = p.soft[:h * COARSE, :w * COARSE].reshape(h, COARSE, w, COARSE).max((1, 3))
        k = np.array([p.k[0], p.k[1] + 0.5, p.k[2] + 0.5], np.float32) / COARSE - np.array([0, 0.5, 0.5], np.float32)
        _vote(inside, seen, lo.astype(np.float32), step.astype(np.float32), ndi.maximum_filter(soft, 2 * reach + 1), k, p.R, p.t, 1)
    return inside, seen, step


def locate(photos):
    """Where the thing that all the photos show stands, coarsely: its cells, and their grid. The search starts around
    the point the cameras look at, as wide as the tour, and closes in twice."""
    A, b = np.zeros((3, 3)), np.zeros(3)
    for p in photos:
        across = np.eye(3) - np.outer(p.R[2], p.R[2])
        A += across
        b += across @ p.eye
    centre = np.linalg.solve(A, b)
    reach = np.median([np.linalg.norm(p.eye - centre) for p in photos])
    lo, hi = centre - reach, centre + reach
    for cells in (128, 160, 192):
        inside, seen, step = _agree(photos, lo, hi, cells)
        there = ndi.binary_dilation((inside >= 0.75 * seen) & (seen >= max(5, len(photos) // 4)))
        label, count = ndi.label(there, np.ones((3, 3, 3)))
        if not count:
            raise Redo("nothing")
        size = np.bincount(label.ravel())[1:]
        middle = np.array(ndi.center_of_mass(there, label, range(1, count + 1))) / there.shape - 0.5
        one = label == 1 + np.argmax(size * np.exp(-(middle ** 2).sum(1) / 0.12))
        cells_at = np.argwhere(one)
        grid = lo.copy()
        lo, hi = grid + (cells_at.min(0) - 1.5) * step, grid + (cells_at.max(0) + 1.5) * step
    return one, grid, step, reach


def common(photos, lo, hi):
    """(cells, grid, step) of what four fifths of the tour show, finer than locate(). Pictures taken from the same
    side share one voice, or ten close-ups of a panel would hide the antenna that all the others show."""
    step = float(np.max(hi - lo)) / FINE
    size = np.ceil((hi - lo) / step).astype(int) + 1
    way = np.stack([p.eye for p in photos]) - (lo + hi) / 2
    way /= np.linalg.norm(way, axis=1)[:, None]
    voice = 1 / (way @ way.T > math.cos(math.radians(BESIDE))).sum(1)
    voice *= len(photos) / voice.sum()
    inside, seen = np.zeros(size, np.float32), np.zeros(size, np.float32)
    for p, weight in zip(photos, voice):
        _vote(inside, seen, lo.astype(np.float32), np.full(3, step, np.float32), p.mask.astype(np.uint8) * 255, p.k, p.R, p.t, np.float32(weight))
    one = (inside >= SHARED * seen) & (seen >= max(3, len(photos) / 5))
    label, count = ndi.label(ndi.binary_dilation(one, iterations=2), np.ones((3, 3, 3)))
    if not count:
        raise Redo("nothing")
    return one & (label == 1 + np.argmax(np.bincount(label.ravel())[1:])), lo, np.full(3, step)


def complete(photo, cells, step):
    """Give the cut-out the parts that it forgot, and take away what the others do not show: a stay, a cable, the foot.
    Along a flat side the cells are too large, where only the few pictures taken along it can tell: that is deep behind
    each other and reaches little out of the cut-out. A forgotten antenna is the opposite."""
    q, (h, w) = photo.project(cells), photo.mask.shape
    pixels = step * photo.k[0] / max(1e-6, float(np.median(q[:, 2])))        # of one cell
    shown = _outline(cells, photo, 0.6 * step)
    label, count = ndi.label(shown & ~photo.mask, np.ones((3, 3)))
    if count:
        out = ndi.maximum(ndi.distance_transform_edt(~photo.mask), label, range(1, count + 1)) / pixels
        x, y = np.rint(q[:, 0]).astype(int), np.rint(q[:, 1]).astype(int)
        ok = (q[:, 2] > 0) & (x >= 0) & (y >= 0) & (x < w) & (y < h)
        deep = np.bincount(label[y[ok], x[ok]], minlength=count + 1)[1:] / (np.bincount(label.ravel())[1:] / pixels ** 2)
        photo.mask |= np.isin(label, 1 + np.nonzero((out > 2) & (out > deep))[0])
    photo.mask &= _outline(cells, photo, 2.5 * step)


def equipment(one, grid, step):
    """Height at which the scan stops: from the top down, what is wide is equipment, and the first long bare stretch
    below it is the mast, which the map draws itself. None when there is no such stretch."""
    levels = np.nonzero(one.any((0, 1)))[0]
    wide = np.zeros(len(levels))
    for i, n in enumerate(levels):
        at = np.argwhere(one[:, :, n])
        wide[i] = np.linalg.norm((at.max(0) - at.min(0) + 1) * step[:2])
    bare = np.quantile(wide[:np.argmax(wide) + 1], 0.15)        # below the widest: an antenna may be thinner than the mast
    started, thin = None, 0
    for i in range(len(levels) - 1, -1, -1):
        if wide[i] > 1.7 * bare:
            started, thin = i if started is None else started, 0
        elif started is not None:
            thin += 1
            above = len(levels) - i - thin
            if thin >= max(4, 0.35 * above):
                return grid[2] + levels[max(0, i + thin - max(2, round(0.12 * above)))] * step[2]
    return None


def _outline(cells, photo, grow):
    """Where a photo should show these cells, a little larger: what its mask holds elsewhere is something else."""
    q = photo.project(cells)
    h, w = photo.soft.shape
    seen = np.zeros((h, w), bool)
    x, y = np.rint(q[:, 0]).astype(int), np.rint(q[:, 1]).astype(int)
    ok = (q[:, 2] > 0) & (x >= 0) & (y >= 0) & (x < w) & (y < h)
    seen[y[ok], x[ok]] = True
    return ndi.distance_transform_edt(~seen) < max(3.0, grow * photo.k[0] / max(1e-6, float(np.median(q[:, 2]))))


# --------------------------------------------------------------------------------- the order
def prepare(files, model, work: Path, say=lambda text: None):
    """The three sets of package() from the photos, or Redo."""
    from PIL import Image, ImageOps
    if len(files) < LEAST:
        raise Redo("few", photos=len(files), least=LEAST)
    folder, images = work / "photos", {}
    for file in files:
        with Image.open(file) as image:
            image.draft("RGB", (SIDE, SIDE))
            image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((SIDE, SIDE), Image.LANCZOS)
        name = f"{image.width}x{image.height}/{file.stem}.jpg"
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        image.save(folder / name, quality=95)
        images[name] = image
    placed = positions(folder, work)
    shutil.rmtree(folder)
    say(f"{len(placed)} of {len(files)} photos placed")
    if len(placed) < max(LEAST, 0.5 * len(files)):
        raise Redo("lost", placed=len(placed), photos=len(files))
    cut, photos = Cutter(model), []
    for name, (camera, R, t) in sorted(placed.items()):
        image = images.pop(name)
        photos.append(Photo(name, camera, R, t, image, cut(image)))
    return package(photos, say)


def package(photos, say=lambda text: None):
    """Three sets of views: the cut-outs, their outlines for a worker, and the cut-outs that judge the model."""
    level(photos)
    one, grid, step, reach = locate(photos)
    at = np.argwhere(one)
    lo, hi, rough = grid + (at.min(0) - 1.5) * step, grid + (at.max(0) + 1.5) * step, (grid + at * step).astype(np.float32)
    for p in photos:
        p.mask &= _outline(rough, p, 0.04 * float(np.max(hi - lo)))
    one, grid, step = common(photos, lo, hi)
    foot = equipment(one, grid, step)
    if foot is not None:
        one &= (grid[2] + np.arange(one.shape[2]) * step[2] >= foot)[None, None]
    at = np.argwhere(one)
    lo, hi = grid + (at.min(0) - 2.5) * step, grid + (at.max(0) + 2.5) * step
    cells, tall = (grid + at * step).astype(np.float32), float(np.max(hi - lo))
    for p in photos:
        q = p.project(cells)
        h, w = p.mask.shape
        framed = ((q[:, 0] >= 0) & (q[:, 0] < w) & (q[:, 1] >= 0) & (q[:, 1] < h)).mean()
        shown = _outline(cells, p, 0.6 * step[0])
        p.match = (p.mask & shown).sum() / max(1, ((p.mask & _outline(cells, p, 2.5 * step[0])) | shown).sum()) if framed > 0.6 else 0.0
        complete(p, cells, step[0])
    # half a repeater still agrees by 0.7: a cut-out is held against the others too
    least = max(0.5, 0.75 * float(np.median([p.match for p in photos])))
    good = [p for p in photos if p.match > least]
    say(f"{len(good)} of {len(photos)} cut-outs agree, size {tall / reach:.2f} of the distance")
    if len(good) < LEAST:
        raise Redo("background", good=len(good), photos=len(photos))
    middle = (lo + hi) / 2
    turn = np.array([math.atan2(*(p.eye[:2] - middle[:2])[::-1]) for p in good])
    sectors = np.bincount(((turn + np.pi) / (2 * np.pi) * SECTORS).astype(int) % SECTORS, minlength=SECTORS)
    order = np.argsort(turn)
    if (sectors > 0).sum() < ROUND:
        gap = int(np.argmax(np.diff(turn[order], append=turn[order[0]] + 2 * np.pi)))
        sides = [good[order[i % len(order)]].name for i in (gap, gap + 1)]
        raise Redo("round", sides=int((sectors > 0).sum()), of=SECTORS, between=[int(Path(name).stem) for name in sides])
    views = []
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])], np.float32)
    sizes = np.array([np.ptp(p.project(corners)[:, :2], axis=0) for p in good])
    sizes *= np.minimum(1, CROP / sizes.max(1))[:, None]
    less = min(1.0, math.sqrt(PIXELS / sizes.prod(1).sum()))
    for i in order:
        views.append(crop(good[i], corners, less))
    if np.median([max(v["mask"].shape) for v in views]) < 240 * less:
        raise Redo("small")
    held = views[HOLD // 2::HOLD]
    sent = [v for i, v in enumerate(views) if i % HOLD != HOLD // 2]
    # metres would say nothing here: photos have no scale. One unit is the height of the repeater.
    return tuple(mesh.pack([unit(v, middle, tall) for v in some], (lo - middle) / tall, (hi - middle) / tall, colour)
                 for some, colour in ((sent, True), (sent, False), (held, True)))


def unit(view, middle, tall):
    return {**view, "t": (view["R"] @ middle + view["t"]) / tall}


def crop(photo, corners, less):
    """The part of the photo around the repeater with a little room, at most CROP pixels long, times ``less``."""
    from PIL import Image
    q, (h, w) = photo.project(corners), photo.mask.shape
    x0, y0 = np.clip(np.floor(q[:, :2].min(0) - 12), 0, (w - 2, h - 2)).astype(int)
    x1, y1 = np.clip(np.ceil(q[:, :2].max(0) + 12), (x0 + 2, y0 + 2), (w, h)).astype(int)
    scale = less * min(1.0, CROP / max(x1 - x0, y1 - y0))
    size = max(2, round((x1 - x0) * scale)), max(2, round((y1 - y0) * scale))
    sx, sy = size[0] / (x1 - x0), size[1] / (y1 - y0)
    small = lambda a: np.asarray(Image.fromarray(a).resize(size, Image.LANCZOS))
    f, cx, cy = map(float, photo.k)
    return {"f": f * (sx + sy) / 2, "cx": (cx + 0.5 - x0) * sx - 0.5, "cy": (cy + 0.5 - y0) * sy - 0.5, "R": photo.R, "t": photo.t,
            "mask": small((photo.mask[y0:y1, x0:x1] * 255).astype(np.uint8)) > 127, "rgb": small(photo.rgb[y0:y1, x0:x1])}


# --------------------------------------------------------------------- what comes back
def shot(points, faces, uv, texture, view):
    """The model as one of the cameras would have seen it: (picture, where it is)."""
    h, w = view.mask.shape
    _, owner, share = draw(view.project(points), faces, w, h)
    hit = owner >= 0
    s = np.c_[share[hit], 1 - share[hit].sum(1)]
    at = np.rint((uv[owner[hit]] * s[..., None]).sum(1)).astype(int).clip(0, len(texture) - 1)
    out = np.zeros((h, w, 3), np.uint8)
    out[hit] = texture[at[:, 1], at[:, 0]]
    return out, hit


def judge(points, faces, uv, texture, held: bytes) -> dict:
    """How much the model looks like photos its maker never had: the outline, the colours, and the worst places. The
    outline of the worse pictures counts, or nearly half of them could be wrong; the colours are the site's own."""
    outline, colour, wrong = [], [], []
    for view in mesh.unpack(held)[0]:
        out, hit = shot(points, faces, uv, texture, view)
        both = hit & view.mask
        outline.append(both.sum() / max(1, (hit | view.mask).sum()))
        if both.sum() < 100:
            continue
        a, b = out[both].astype(np.float32), view.rgb[both].astype(np.float32)
        gain = np.median((b + 8) / (a + 8))         # two photos of one place never have quite the same exposure
        off = np.zeros(both.shape, np.float32)
        off[both] = np.abs(a * gain - b).mean(1)
        colour.append(off[both].mean())
        block = np.stack([ndi.uniform_filter(m, 24)[12::24, 12::24] for m in (off, both.astype(np.float32))])
        block = block[0][block[1] > 0.5] / block[1][block[1] > 0.5]
        wrong.append((block > 70).mean() if len(block) else 0)
    return {"outline": float(np.quantile(outline, 0.2)), "colour": float(np.median(colour or [255])), "wrong": float(np.median(wrong or [1]))}


def accept(raw: bytes, held: bytes, cut: bytes) -> tuple[bytes, dict]:
    """(the file that the site publishes, how good it is) from a worker's answer. Refused when it is not the answer to
    these outlines, Redo when the photos make no good model."""
    views, lo, hi = mesh.unpack(cut)
    try:
        points, faces = mesh.shape(raw, views, lo, hi)
    except ValueError as exc:
        raise Refused(str(exc)) from exc
    if len(faces) > MOST_FACES:         # outlines so ragged that nothing simplifies them
        raise Redo("poor", faces=len(faces))
    model = points, faces, *skin(points, faces, views, lo, hi)
    marks = judge(*model, held)
    if marks["outline"] < 0.75 or marks["colour"] > 45 or marks["wrong"] > 0.2:
        raise Redo("poor", **marks)
    return encode(*model), marks


def encode(points, faces, uv, texture) -> bytes:
    """The file of the map: quantised numbers and a JPEG, deflated. z = 0 at its foot, (0, 0) = the middle of the mast."""
    from PIL import Image
    p = points.copy()
    p[:, 2] -= p[:, 2].min()
    height = p[:, 2].max()
    foot = p[p[:, 2] < 0.05 * height]
    p[:, :2] -= (foot[:, :2].min(0) + foot[:, :2].max(0)) / 2
    x, y = p[p[:, 2] > 0.97 * height][:, :2].mean(0)
    if x or y:          # no scan knows its north: turned so that its antenna leans east, like the common model and its links (depth.js)
        p[:, :2] = np.stack([p[:, 0] * x + p[:, 1] * y, p[:, 1] * x - p[:, 0] * y], 1) / math.hypot(x, y)
    flat, area = mesh.normals(p, faces)
    # a corner of the picture belongs to one place: a point is written once for each place it has there
    key = np.c_[faces.reshape(-1, 1), np.rint(uv.reshape(-1, 2) * 16)].astype(np.int64)
    _, first, corner = np.unique(key, axis=0, return_index=True, return_inverse=True)
    corner = corner.reshape(-1, 3)
    if len(first) > 65535:
        raise Refused("too many points")
    at = faces.reshape(-1)[first]
    n = np.stack([np.bincount(faces.ravel(), np.repeat(flat[:, c] * area, 3), len(p)) for c in range(3)], 1)[at]
    n = np.rint(127 * n / np.maximum(np.linalg.norm(n, axis=1), 1e-20)[:, None]).astype("<i1")
    half, wide = float(np.abs(p).max()), float(np.linalg.norm(p[:, :2], axis=1).max())
    tip = p[p[:, 2] > 0.97 * height][:, :2].mean(0)
    out = np.zeros(len(first), [("at", "<i2", 4), ("n", "<i1", 4), ("uv", "<u2", 2)])
    out["at"][:, :3] = np.rint(p[at] / half * 32767)
    out["n"][:, :3] = n
    out["uv"] = np.rint((uv.reshape(-1, 2)[first] + 0.5) / len(texture) * 65535).clip(0, 65535)
    skin = io.BytesIO()
    Image.fromarray(texture).save(skin, "JPEG", quality=84, optimize=True)
    head = struct.pack("<6sHHH5fI", MAGIC, 1, len(first), len(faces), half, float(height), wide, *map(float, tip), len(skin.getvalue()))
    return zlib.compress(head + out.tobytes() + corner.astype("<u2").tobytes() + skin.getvalue(), 9)


def main(verb, folder, network=None, threads=THREADS):
    """One step of scans.py in a process of its own: the answer goes to ``folder``/answer.json, and its files beside it."""
    global THREADS
    THREADS, folder, answer = int(threads), Path(folder), {}
    try:
        if verb == "prepare":
            sets = prepare(sorted((folder / "photos").iterdir()), Path(network), folder / "work", lambda text: print(f"[scans] {text}", flush=True))
            for name, some in zip(("cut", "outlines", "held"), sets):
                (folder / name).write_bytes(some)
        elif verb == "build":
            (folder / "result").write_bytes(mesh.run_job((folder / "cut").read_bytes()))
        else:
            file, answer = accept(*((folder / name).read_bytes() for name in ("result", "held", "cut")))
            (folder / "model").write_bytes(file)
    except Redo as exc:
        answer = {"code": exc.code, **exc.details}
    except Refused as exc:
        answer = {"refused": str(exc)}
    (folder / "answer.json").write_text(json.dumps(answer))


if __name__ == "__main__":
    main(*sys.argv[1:])
