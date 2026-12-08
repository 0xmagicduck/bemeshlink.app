"""Street scan pilot: blur faces and licence plates with EgoBlur Gen2 before anything is viewable.

Runs in its own environment (torch 2.9.1 and the ``egoblur`` package, which EgoBlur Gen2 requires;
see docs/scan-de-rue.md), never in the dashboard's standard library core:

    blur-venv/bin/python meshinsight/blur.py --models DIR --src DIR --dst DIR --report FILE NNNN.jpg ...

Every picture named is read from ``--src``, its faces and plates are detected and
blurred, and the copy is written to ``--dst`` under the same name. Settings lean towards blurring
too much: thresholds below EgoBlur's camera-rgb defaults (0.674 faces, 0.745 plates), boxes grown
by 25 %, plates blurred over the whole rectangle. The report lists the models (with their SHA-256)
and the detections per picture; a picture that could not be processed is absent from ``--dst``.
"""

from __future__ import annotations

import sys as _sys
import os as _os
# Run as a script from meshinsight/, whose signal.py would shadow the standard library's
_here = _os.path.dirname(_os.path.abspath(__file__))
_sys.path[:] = [p for p in _sys.path if _os.path.abspath(p or ".") != _here]

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

FACE_THRESHOLD = 0.5
PLATE_THRESHOLD = 0.5
NMS_IOU = 0.5
GROW = 1.25
FACE_MODEL = "ego_blur_face_gen2.jit"
PLATE_MODEL = "ego_blur_lp_gen2.jit"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _grow(box, w, h, scale=GROW):
    x1, y1, x2, y2 = (float(v) for v in box[:4])
    cx, cy, bw, bh = (x1 + x2) / 2, (y1 + y2) / 2, (x2 - x1) * scale, (y2 - y1) * scale
    return (max(0, int(cx - bw / 2)), max(0, int(cy - bh / 2)), min(w, int(cx + bw / 2 + 1)), min(h, int(cy + bh / 2 + 1)))


def blur_boxes(image, faces, plates):
    """The picture with every box blurred beyond recognition: faces in an ellipse, plates over
    their whole rectangle (an ellipse would leave readable corners)."""
    import cv2
    import numpy as np
    h, w = image.shape[:2]
    out = image.copy()
    for kind, boxes in (("face", faces), ("plate", plates)):
        for box in boxes:
            x1, y1, x2, y2 = _grow(box, w, h)
            if x2 - x1 < 2 or y2 - y1 < 2:
                continue
            region = out[y1:y2, x1:x2]
            # a kernel as large as the region itself: no detail survives
            k = max(3, (max(x2 - x1, y2 - y1) // 2) | 1)
            blurred = cv2.blur(cv2.resize(region, (max(1, (x2 - x1) // 8), max(1, (y2 - y1) // 8))), (3, 3))
            blurred = cv2.GaussianBlur(cv2.resize(blurred, (x2 - x1, y2 - y1), interpolation=cv2.INTER_LINEAR), (k, k), 0)
            if kind == "plate":
                out[y1:y2, x1:x2] = blurred
            else:
                mask = np.zeros((y2 - y1, x2 - x1), np.uint8)
                cv2.ellipse(mask, ((x2 - x1) // 2, (y2 - y1) // 2), ((x2 - x1) // 2, (y2 - y1) // 2), 0, 0, 360, 255, -1)
                region[mask > 0] = blurred[mask > 0]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", type=Path, required=True)
    ap.add_argument("--src", type=Path, required=True)
    ap.add_argument("--dst", type=Path, required=True)
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    ap.add_argument("names", nargs="+")
    args = ap.parse_args(argv)

    import cv2
    import torch
    from gen2.script.constants import RESIZE_MAX_GEN2, RESIZE_MIN_GEN2
    from gen2.script.detectron2.export.torchscript_patch import patch_instances
    from gen2.script.predictor import PATCH_INSTANCES_FIELDS, ClassID, EgoblurDetector

    if args.device == "cuda" and not torch.cuda.is_available():
        print("no CUDA device", file=sys.stderr)
        return 2
    face_path, plate_path = args.models / FACE_MODEL, args.models / PLATE_MODEL
    resize = {"min_size_test": RESIZE_MIN_GEN2, "max_size_test": RESIZE_MAX_GEN2}
    started = time.time()
    detectors = {
        "faces": EgoblurDetector(model_path=str(face_path), device=args.device, detection_class=ClassID.FACE,
                                 score_threshold=FACE_THRESHOLD, nms_iou_threshold=NMS_IOU, resize_aug=resize),
        "plates": EgoblurDetector(model_path=str(plate_path), device=args.device, detection_class=ClassID.LICENSE_PLATE,
                                  score_threshold=PLATE_THRESHOLD, nms_iou_threshold=NMS_IOU, resize_aug=resize),
    }
    args.dst.mkdir(parents=True, exist_ok=True)
    per = []
    with patch_instances(fields=PATCH_INSTANCES_FIELDS):
        for name in args.names:
            if Path(name).name != name or not name.endswith(".jpg"):
                raise SystemExit(f"bad picture name: {name}")
            image = cv2.imread(str(args.src / name), cv2.IMREAD_COLOR)        # BGR, as EgoBlur expects
            if image is None:
                per.append({"name": name, "ok": False})
                continue
            tensor = torch.from_numpy(image.transpose(2, 0, 1).copy()).to(args.device)
            found = {}
            for kind, det in detectors.items():
                res = det.run(tensor)
                found[kind] = [list(map(float, b)) for b in (res[0] if res else [])]
            out = blur_boxes(image, found["faces"], found["plates"])
            if not cv2.imwrite(str(args.dst / name), out, [cv2.IMWRITE_JPEG_QUALITY, 88]):
                per.append({"name": name, "ok": False})
                continue
            per.append({"name": name, "ok": True, "faces": len(found["faces"]), "plates": len(found["plates"])})
    report = {"tool": "egoblur-gen2", "models": {"faces": {"file": FACE_MODEL, "sha256": _sha256(face_path)},
                                                 "plates": {"file": PLATE_MODEL, "sha256": _sha256(plate_path)}},
              "thresholds": {"faces": FACE_THRESHOLD, "plates": PLATE_THRESHOLD, "nms_iou": NMS_IOU, "grow": GROW},
              "images": per, "seconds": round(time.time() - started, 1)}
    args.report.write_text(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
