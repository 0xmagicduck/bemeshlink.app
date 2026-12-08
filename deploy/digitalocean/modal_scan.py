"""The Modal app that reconstructs street scans on a large card (meshinsight/recon.py --remote modal).

The home worker blurs every picture first (EgoBlur, on its own card) and sends only the blurred
copies, their positions and the profile; this function runs structure from motion and Gaussian
splatting at the ``hd`` profile and sends back the splats, the cameras and the result. Deploy it
from the repository root, once per release (the function refuses jobs from another meshinsight
version, and the walk is then reconstructed at home, at the ``local`` profile):

    pip install modal && modal token new        # once
    modal deploy deploy/digitalocean/modal_scan.py

At deploy time, BRUMESH_SCAN_GPU sets the card (default L40S, 48 GB), BRUMESH_SCAN_CPU the cores
(default 8: COLMAP's mapping and bundle adjustment run on the CPU). gsplat has no prebuilt wheel for
the Python versions Modal accepts, so the image compiles its CUDA kernels once, at build time, for
the A100, A10/L4, L40S and H100 architectures."""
import os

import modal

GPU = os.environ.get("BRUMESH_SCAN_GPU", "L40S")
CPU = float(os.environ.get("BRUMESH_SCAN_CPU", "8"))
NAME = os.environ.get("BRUMESH_SCAN_APP", "brumesh-scan")

image = (
    modal.Image.from_registry("nvidia/cuda:12.4.1-devel-ubuntu22.04", add_python="3.11")
    .apt_install("build-essential", "ninja-build")
    # one resolution: pycolmap-cuda12 needs cuda-toolkit, whose 12.4.1 pins the CUDA runtime torch 2.5.1
    # pins (torch 2.4.1 pins an older one, and pip then swaps torch for a CPU build)
    .pip_install("torch==2.5.1", "torchvision==0.20.1", "cuda-toolkit[cudart,curand]==12.4.1", "pycolmap-cuda12==4.2.1",
                 "gsplat==1.5.3", "numpy<2", "pillow", "jaxtyping", "rich", "ninja", "packaging", "setuptools",
                 "typing_extensions", extra_index_url="https://download.pytorch.org/whl/cu124")
    .env({"TORCH_CUDA_ARCH_LIST": "8.0;8.6;8.9;9.0", "TORCH_EXTENSIONS_DIR": "/opt/torch-ext", "MAX_JOBS": "8"})
    .run_commands("python -c 'from gsplat.cuda._backend import _C; assert _C is not None'")
    # pycolmap's C++ backend links the X11 client libraries (COLMAP's GUI code), absent from the CUDA image
    .apt_install("libsm6", "libice6", "libx11-6", "libxext6", "libgl1", "libglib2.0-0", "libgomp1")
    .run_commands("python -c 'import pycolmap; print(pycolmap.__version__, pycolmap.has_cuda)'")
    .add_local_python_source("meshinsight")
)
app = modal.App(NAME, image=image)


@app.function(gpu=GPU, cpu=CPU, memory=32768, timeout=3000)
def reconstruct(payload: bytes) -> bytes:
    from meshinsight import recon
    return recon.run_job(payload)
