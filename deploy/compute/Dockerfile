# BeMeshLink community worker: linux/amd64 and linux/arm64 (Raspberry Pi 3, 4 and 5 on a 64-bit OS).
FROM python:3.12-slim AS cpu
WORKDIR /app
# The array engine of the coverage tiles. Numba (compiled learned forest, ~12x on one core)
# ships wheels for amd64 and arm64 and brings a NumPy it supports; elsewhere NumPy alone.
RUN pip install --no-cache-dir 'numba>=0.61,<0.64' || pip install --no-cache-dir 'numpy>=1.26,<3' || true
# The learned layer's training (learned-fit-v1, trusted workers only); without it the worker does
# not announce training. xgboost-cpu: no CUDA build, Modal measured 8 cores faster than a T4 anyway.
RUN pip install --no-cache-dir 'xgboost-cpu>=2.0,<4' || true
# The code comes last: an update rebuilds only this layer.
COPY meshinsight/ meshinsight/
# /cache: blobs (terrain, clutter, models) and the Numba cache, on a named volume so updates keep them.
RUN mkdir -p /cache && chown 10001:10001 /cache
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 BEMESH_WORKER_CACHE=/cache NUMBA_CACHE_DIR=/cache/numba
USER 10001:10001
ENTRYPOINT ["python", "-m", "meshinsight.compute.worker"]

FROM cpu AS gpu
USER root
RUN pip install --no-cache-dir 'cupy-cuda12x[ctk]>=13,<15'
USER 10001:10001

# Street scan reconstruction for trusted GPU workers (street-recon-v1): the packages of the Modal
# image (deploy/digitalocean/modal_scan.py), gsplat compiled at build time for consumer and data
# centre cards (Turing 7.5 to Hopper 9.0). Several GB; build it only where it runs.
FROM nvidia/cuda:12.4.1-devel-ubuntu22.04 AS recon
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends software-properties-common \
    && add-apt-repository -y ppa:deadsnakes/ppa && apt-get update \
    && apt-get install -y --no-install-recommends python3.11 python3.11-venv python3.11-dev build-essential ninja-build \
       libsm6 libice6 libx11-6 libxext6 libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN python3.11 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH TORCH_CUDA_ARCH_LIST="7.5;8.0;8.6;8.9;9.0" TORCH_EXTENSIONS_DIR=/opt/torch-ext MAX_JOBS=8
# one resolution: pycolmap-cuda12 needs cuda-toolkit, whose 12.4.1 pins the CUDA runtime torch 2.5.1 pins
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cu124 \
    torch==2.5.1 torchvision==0.20.1 'cuda-toolkit[cudart,curand]==12.4.1' pycolmap-cuda12==4.2.1 gsplat==1.5.3 \
    'numpy<2' pillow jaxtyping rich ninja packaging setuptools typing_extensions 'cupy-cuda12x>=13,<15'
RUN python -c 'from gsplat.cuda._backend import _C; assert _C is not None' \
    && python -c 'import pycolmap; print(pycolmap.__version__, pycolmap.has_cuda)' \
    && chown -R 10001:10001 /opt/torch-ext
# gsplat reloads its extension in every process (a lock file, ninja's log): its folder stays the
# worker's. CuPy reports the card's memory, which street-recon-v1 jobs require (20 GB).
WORKDIR /app
COPY meshinsight/ meshinsight/
# /work: the walk being reconstructed (up to ~360 MB of pictures plus COLMAP's files), on a volume
RUN mkdir -p /cache /work && chown 10001:10001 /cache /work
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 BEMESH_WORKER_CACHE=/cache TMPDIR=/work
USER 10001:10001
ENTRYPOINT ["python", "-m", "meshinsight.compute.worker"]
