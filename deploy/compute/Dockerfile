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
