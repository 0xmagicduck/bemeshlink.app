"""The Modal app that trains the learned layer away from the analysis machine (meshinsight/remote.py).

Deploy it from the repository root, once per release (the function refuses jobs from another
meshinsight version, and the analysis then trains locally):

    pip install modal && modal token new        # once
    modal deploy deploy/digitalocean/modal_learned.py

At deploy time, BRUMESH_MODAL_CPU sets the cores (default 8) and BRUMESH_MODAL_GPU a card (default
none). Measured on 17 Brussels days (10,000 links), 2026-12-08: 8 cores 69 s, the reference
numbers exactly (NumPy and XGBoost on the CPU), about $0.0075 a training; a T4 with 4 cores 80 s,
about $0.0175: the trees and the quadrature are too small for the card, whose kernel launches
dominate. Modal reserves an eighth of a core when none is asked for."""
import os

import modal

GPU = os.environ.get("BRUMESH_MODAL_GPU", "none")
GPU = None if GPU.lower() in ("", "none") else GPU
CPU = float(os.environ.get("BRUMESH_MODAL_CPU", "8"))
NAME = os.environ.get("BRUMESH_MODAL_APP", "brumesh-learned")

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("numpy>=1.26", "scipy>=1.11", "xgboost>=2.0", "cupy-cuda12x[ctk]>=13")
    .add_local_python_source("meshinsight")
)
app = modal.App(NAME, image=image)


@app.function(gpu=GPU, cpu=CPU, timeout=900)
def fit(payload: bytes) -> bytes:
    from meshinsight import remote
    return remote.run_job(payload)


@app.function(gpu="L40S", cpu=12, memory=16384, timeout=165,
              env={"MESHINSIGHT_WORKERS": "12", "MESHINSIGHT_ACCEL": "gpu",
                   "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"})
def plan_sites(payload: bytes) -> bytes:
    from meshinsight import remote
    return remote.run_plan_job(payload)
