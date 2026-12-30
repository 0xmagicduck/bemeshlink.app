# The status page of the services: its own image, container and data, away from the machine it watches. Standard library only.
# Build from the repository root (deploy/status/compose.yaml does).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 STATUS_HOST=0.0.0.0
WORKDIR /app
COPY status /app/status
COPY meshinsight/web/favicon.svg /app/meshinsight/web/
COPY meshinsight/web/vendor/archivo-text.woff2 meshinsight/web/vendor/archivo-titles.woff2 meshinsight/web/vendor/archivo-OFL.txt /app/meshinsight/web/vendor/
RUN python -c "from status.page import VERSION; from zoneinfo import ZoneInfo; ZoneInfo('Europe/Brussels')"
RUN install -d -o 10003 -g 10003 /data
USER 10003:10003
EXPOSE 8795
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8795/healthz', timeout=4)"]
ENTRYPOINT ["python", "-m", "status"]
