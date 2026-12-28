#!/bin/sh
# What a worker needs to prepare the photos of a repeater's scan (repeater-photos-v1): the packages and the network of
# deploy/doks/Dockerfile. Run by the Dockerfile beside it when the installer has BEMESH_WORKER_PHOTOS=1.
set -eu
pip install --no-cache-dir 'pycolmap==4.2.1' 'onnxruntime>=1.20,<2' 'pillow>=11'
python - "$1" <<'EOF'
import sys
import urllib.request
from hashlib import sha256
from pathlib import Path

import onnxruntime, PIL.Image, pycolmap  # noqa: E401, F401  a library that is missing shows here, not at the first scan

URL = "https://huggingface.co/ZhengPeng7/BiRefNet-V2_lite-DIS5K/resolve/d7cd1a5619e74af544957590039dcc3268f68eab/onnx/model.onnx"
SHA256 = "76ab71c2558d9cc77f53b63724edcd2bf7a42da8eeda48abc41b3332d42e8a52"
with urllib.request.urlopen(URL, timeout=300) as answer:
    raw = answer.read()
if sha256(raw).hexdigest() != SHA256:
    raise SystemExit("not the expected network")
path = Path(sys.argv[1])
path.parent.mkdir(parents=True, exist_ok=True)
path.write_bytes(raw)
path.parent.chmod(0o755)
path.chmod(0o644)
EOF
