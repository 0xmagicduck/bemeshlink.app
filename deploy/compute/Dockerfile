FROM python:3.12-slim AS cpu
WORKDIR /app
COPY meshinsight/__init__.py meshinsight/database.py meshinsight/s3.py meshinsight/
COPY meshinsight/compute/ meshinsight/compute/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
ENTRYPOINT ["python", "-m", "meshinsight.compute.worker"]

FROM cpu AS gpu
USER root
RUN pip install --no-cache-dir 'cupy-cuda12x[ctk]>=13,<15'
USER 10001:10001
