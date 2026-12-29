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

FROM base AS home-deps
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
# The repeaters' scans (extra "scan"): COLMAP on the processor, and the network that cuts a repeater out of its photos
# (BiRefNet v2 lite: MIT, its backbone under the DINOv3 licence). ONNX Runtime reports to Microsoft unless told not to.
# --chmod also sets the mode of the folder it creates: with 0644 nobody but root could enter it.
ENV ORT_DISABLE_TELEMETRY=1 MESHINSIGHT_SCAN_NETWORK=/opt/models/birefnet-v2-lite.onnx
RUN pip install --no-cache-dir 'pycolmap==4.2.1' 'onnxruntime>=1.20,<2' 'pillow>=11'
ADD --checksum=sha256:76ab71c2558d9cc77f53b63724edcd2bf7a42da8eeda48abc41b3332d42e8a52 --chmod=0755 \
    https://huggingface.co/ZhengPeng7/BiRefNet-V2_lite-DIS5K/resolve/d7cd1a5619e74af544957590039dcc3268f68eab/onnx/model.onnx /opt/models/birefnet-v2-lite.onnx

FROM base AS code
WORKDIR /app
COPY pyproject.toml README.md CHANGELOG.md LICENSE ./
COPY docs/modele-production.md docs/home-assistant.md ./docs/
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

FROM home-deps AS home
WORKDIR /app
# Opens the tunnel of the machine that leads (deploy/home/lease.py)
COPY --from=cloudflare/cloudflared:2026.12.0 /usr/local/bin/cloudflared /usr/local/bin/cloudflared
COPY --from=code /app /app
ENV PYTHONPATH=/app
USER 10001:10001
ENTRYPOINT ["/usr/bin/tini", "--", "python", "deploy/doks/runtime.py"]
