#!/bin/sh
# Street scan pilot: the two GPU environments of the reconstruction, once per server, as root.
#   /opt/brumesh/blur-venv   Python 3.12, torch 2.9.1 + EgoBlur Gen2 (faces, licence plates)
#   /opt/brumesh/recon-venv  Python 3.10, torch 2.4.1, gsplat 1.5.3 (prebuilt), pycolmap-cuda12
# Each needs a few GB of downloads. The EgoBlur models are not downloadable without a form on
# projectaria.com/tools/egoblur: put ego_blur_face_gen2.jit and ego_blur_lp_gen2.jit (Apache-2.0)
# in /opt/brumesh/models/egoblur first. install.sh never runs this script.
set -eu
APP=/opt/brumesh
EGOBLUR_COMMIT=28133e56a98e11fcce591dcd1d502a45b09d8fab
export UV_PYTHON_INSTALL_DIR="$APP/uv-python" UV_HTTP_TIMEOUT=600
for m in ego_blur_face_gen2.jit ego_blur_lp_gen2.jit; do
    [ -r "$APP/models/egoblur/$m" ] || { echo "missing $APP/models/egoblur/$m (see the header)" >&2; exit 1; }
done
[ -x "$APP/uv-venv/bin/uv" ] || { python3 -m venv "$APP/uv-venv" && "$APP/uv-venv/bin/pip" install -q uv; }
UV="$APP/uv-venv/bin/uv"
"$UV" python install 3.10 3.12

[ -x "$APP/recon-venv/bin/python" ] || "$UV" venv -q -p 3.10 "$APP/recon-venv"
P="$APP/recon-venv/bin/python"
"$UV" pip install --python "$P" torch==2.4.1 torchvision==0.19.1 --index-url https://download.pytorch.org/whl/cu124
"$UV" pip install --python "$P" "gsplat==1.5.3" --index-url https://docs.gsplat.studio/whl/pt24cu124 --no-deps
# gsplat is installed without its dependencies (they would pull another torch): these are what it imports
"$UV" pip install --python "$P" pycolmap-cuda12 "numpy<2" pillow jaxtyping rich ninja packaging setuptools typing_extensions
"$P" -c "import torch, gsplat, pycolmap; assert torch.cuda.is_available() and pycolmap.has_cuda; print('recon-venv ok', torch.__version__, gsplat.__version__, pycolmap.__version__)"

[ -x "$APP/blur-venv/bin/python" ] || "$UV" venv -q -p 3.12 "$APP/blur-venv"
P="$APP/blur-venv/bin/python"
"$UV" pip install --python "$P" torch==2.9.1 torchvision==0.24.1 --index-url https://download.pytorch.org/whl/cu126
"$UV" pip install --python "$P" "numpy>=1.24,<3" "opencv-python-headless>=4.7,<5" pillow
"$UV" pip install --python "$P" --no-deps "egoblur @ git+https://github.com/facebookresearch/EgoBlur@$EGOBLUR_COMMIT"
"$P" -c "import torch, gen2.script.predictor; assert torch.cuda.is_available(); print('blur-venv ok', torch.__version__)"
chmod -R a+rX "$APP/uv-python" "$APP/recon-venv" "$APP/blur-venv" "$APP/models"
