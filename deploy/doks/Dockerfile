FROM caddy:2.11.3-alpine AS caddy

# Dependencies come before the code so a commit only rebuilds the small code layer. Keep this list
# in step with the mqtt, push, remote and postgres extras of pyproject.toml: the project itself is
# not installed, the entry point runs it from /app through PYTHONPATH.
FROM python:3.12-slim-trixie AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 mosquitto tini \
    && rm -rf /var/lib/apt/lists/*
COPY --from=caddy /usr/bin/caddy /tmp/caddy-distribution
RUN cp --no-preserve=xattr /tmp/caddy-distribution /usr/local/bin/caddy && rm /tmp/caddy-distribution
RUN pip install --no-cache-dir 'paho-mqtt>=1.6' 'pywebpush>=2' 'modal>=1.0' 'psycopg[binary]>=3.2' \
    'numpy>=1.26,<3' 'scipy>=1.11,<2' 'xgboost-cpu>=2,<4' 'boto3>=1.38,<2'

FROM base AS scan-deps
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && pip install --no-cache-dir torch==2.9.1 torchvision==0.24.1 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir 'opencv-python-headless>=4.7,<5' pillow \
    && pip install --no-cache-dir --no-deps 'egoblur @ git+https://github.com/facebookresearch/EgoBlur@28133e56a98e11fcce591dcd1d502a45b09d8fab' \
    && apt-get purge -y git && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*

FROM scan-deps AS home-deps
# GPU=0 leaves out CuPy and its CUDA libraries (several GB): the VPS has no GPU, its workers at home do.
ARG GPU=1
RUN pip install --no-cache-dir 'numba>=0.61,<0.64' \
    && if [ "$GPU" = 1 ]; then pip install --no-cache-dir 'cupy-cuda12x[ctk]>=13,<15'; fi
ENV NUMBA_CACHE_DIR=/tmp/numba CUPY_CACHE_DIR=/tmp/cupy
# The assistant (extra "assistant" of pyproject.toml), with its embedding model in the image: the container is
# read-only and never downloads it. The name is assistant.DEFAULTS["embedder"].
ENV MESHINSIGHT_EMBED_CACHE=/opt/fastembed
RUN pip install --no-cache-dir 'anthropic>=2.24,<3' 'fastembed>=0.10,<1' \
    && python -c "from fastembed import TextEmbedding; TextEmbedding('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2', cache_dir='/opt/fastembed')" \
    && chmod -R a+rX /opt/fastembed

FROM base AS code
WORKDIR /app
COPY pyproject.toml README.md CHANGELOG.md LICENSE ./
COPY docs/modele-production.md ./docs/
COPY meshinsight ./meshinsight
COPY deploy/digitalocean/regions.py deploy/digitalocean/spaces.py deploy/digitalocean/check.py deploy/digitalocean/mesh.caddy ./deploy/digitalocean/
COPY deploy/doks/runtime.py ./deploy/doks/runtime.py
COPY deploy/doks/pages/sw.js ./deploy/doks/pages/sw.js
COPY deploy/doks/bootstrap/state.py ./deploy/doks/bootstrap/state.py
COPY deploy/home/ ./deploy/home/
COPY deploy/doks/chart/files/mosquitto.conf ./deploy/doks/chart/files/mosquitto.conf

FROM base AS runtime
WORKDIR /app
COPY --from=code /app /app
ENV PYTHONPATH=/app
USER 10001:10001
ENTRYPOINT ["/usr/bin/tini", "--", "python", "deploy/doks/runtime.py"]

FROM scan-deps AS scan
WORKDIR /app
COPY --from=code /app /app
ENV PYTHONPATH=/app
USER 10001:10001
ENTRYPOINT ["/usr/bin/tini", "--", "python", "deploy/doks/runtime.py"]

FROM home-deps AS home
WORKDIR /app
COPY --from=code /app /app
ENV PYTHONPATH=/app
USER 10001:10001
ENTRYPOINT ["/usr/bin/tini", "--", "python", "deploy/doks/runtime.py"]
