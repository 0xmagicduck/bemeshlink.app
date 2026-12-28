# BeMeshLink community worker: linux/amd64 and linux/arm64 (Raspberry Pi 3, 4 and 5 on a 64-bit OS).
# The dependencies come in stages of their own, before the code: an update (several a week) then
# rebuilds the code's layer only, and never downloads CuPy and its CUDA libraries (~1.9 GB) again.
FROM python:3.12-slim AS cpu-deps
WORKDIR /app
# The array engine of the coverage tiles. Numba (compiled learned forest, ~12x on one core)
# ships wheels for amd64 and arm64 and brings a NumPy it supports; elsewhere NumPy alone.
# SciPy: with Numba, the 3D models of the repeaters (repeater-mesh-v1).
RUN pip install --no-cache-dir 'numba>=0.61,<0.64' 'scipy>=1.11,<2' || pip install --no-cache-dir 'numpy>=1.26,<3' || true
# The learned layer's training (learned-fit-v1, trusted workers only); without it the worker does
# not announce training. xgboost-cpu: no CUDA build, Modal measured 8 cores faster than a T4 anyway.
RUN pip install --no-cache-dir 'xgboost-cpu>=2.0,<4' || true
# /cache: blobs (terrain, clutter, models) and the Numba cache, on a named volume so updates keep them.
RUN mkdir -p /cache && chown 10001:10001 /cache
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 BEMESH_WORKER_CACHE=/cache NUMBA_CACHE_DIR=/cache/numba

FROM cpu-deps AS cpu
COPY meshinsight/ meshinsight/
USER 10001:10001
ENTRYPOINT ["python", "-m", "meshinsight.compute.worker"]

# After the CPU's: Docker without BuildKit runs every stage above the one it is asked for.
FROM cpu-deps AS gpu-deps
RUN pip install --no-cache-dir 'cupy-cuda12x[ctk]>=13,<15'

FROM gpu-deps AS gpu
COPY meshinsight/ meshinsight/
USER 10001:10001
ENTRYPOINT ["python", "-m", "meshinsight.compute.worker"]
