# Image du job prediction-monitor (extension drift-predictions). Contexte = RACINE du repo :
#   docker build -f monitoring/drift_predictions/Dockerfile -t localhost:5001/prediction-monitor:1.0.0 .
# Elle embarque dataset.yaml et la référence des scores (make_reference.py, versionnée).
FROM python:3.12-slim AS builder
WORKDIR /build
COPY monitoring/drift_predictions/requirements.txt .
RUN pip install --no-cache-dir --no-compile --target=/deps -r requirements.txt \
    && find /deps -depth -type d \( -name tests -o -name __pycache__ \) -exec rm -rf {} +

FROM python:3.12-slim AS runtime
RUN groupadd --gid 10001 ml \
    && useradd --uid 10001 --gid ml --no-create-home --shell /usr/sbin/nologin ml
WORKDIR /app
COPY --from=builder /deps /deps
ENV PYTHONPATH=/deps \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DO_NOT_TRACK=1 \
    HOME=/tmp
COPY dataset.yaml ./
COPY src/__init__.py src/dataset_config.py src/
COPY monitoring/drift_predictions/predmon.py monitoring/drift_predictions/monitor.py \
     monitoring/drift_predictions/reference_scores.csv monitoring/drift_predictions/reference_meta.json \
     monitoring/drift_predictions/
USER 10001:10001
CMD ["python", "monitoring/drift_predictions/monitor.py"]
