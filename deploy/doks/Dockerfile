FROM caddy:2.11.3-alpine AS caddy

FROM python:3.12-slim-trixie AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 mosquitto tini \
    && rm -rf /var/lib/apt/lists/*
COPY --from=caddy /usr/bin/caddy /tmp/caddy-distribution
RUN cp --no-preserve=xattr /tmp/caddy-distribution /usr/local/bin/caddy && rm /tmp/caddy-distribution
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY meshinsight ./meshinsight
RUN pip install --no-cache-dir '.[mqtt,push,remote,postgres]' 'numpy>=1.26,<3' 'scipy>=1.11,<2' 'xgboost-cpu>=2,<4' 'boto3>=1.38,<2'
COPY deploy/digitalocean/regions.py deploy/digitalocean/spaces.py deploy/digitalocean/check.py deploy/digitalocean/mesh.caddy ./deploy/digitalocean/
COPY deploy/doks/runtime.py ./deploy/doks/runtime.py
COPY deploy/doks/pages/sw.js ./deploy/doks/pages/sw.js
COPY deploy/doks/bootstrap/state.py ./deploy/doks/bootstrap/state.py
COPY deploy/home/ ./deploy/home/
COPY deploy/doks/chart/files/mosquitto.conf ./deploy/doks/chart/files/mosquitto.conf
ENV PYTHONPATH=/app
USER 10001:10001
ENTRYPOINT ["/usr/bin/tini", "--", "python", "deploy/doks/runtime.py"]

FROM runtime AS scan
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && pip install --no-cache-dir torch==2.9.1 torchvision==0.24.1 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir 'opencv-python-headless>=4.7,<5' pillow \
    && pip install --no-cache-dir --no-deps 'egoblur @ git+https://github.com/facebookresearch/EgoBlur@28133e56a98e11fcce591dcd1d502a45b09d8fab' \
    && apt-get purge -y git && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
USER 10001:10001

FROM scan AS home
USER root
RUN pip install --no-cache-dir 'cupy-cuda12x[ctk]>=13,<15' 'numba>=0.61,<0.64'
ENV NUMBA_CACHE_DIR=/tmp/numba CUPY_CACHE_DIR=/tmp/cupy
USER 10001:10001
