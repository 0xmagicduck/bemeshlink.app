# BeMeshLink BBS: its own image, container, database and secrets, independent of the BeMeshLink origin.
# Build from the repository root: docker build -f deploy/bbs/Dockerfile -t bemeshlink-bbs:<tag> .
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY deploy/bbs/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check --require-hashes --only-binary=:all: -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt
WORKDIR /app
COPY bbs /app/bbs
USER 10002:10002
EXPOSE 8790
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8790/healthz', timeout=4)"]
ENTRYPOINT ["python", "-m", "bbs"]
CMD ["serve"]
