FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-spa && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend /app/backend
COPY ampliar_sgd_tamburco.sql metas_digitalizacion.sql operaciones_sistema.sql /app/
WORKDIR /app/backend
RUN mkdir -p /app/backend/data && chown -R 10001:10001 /app/backend/data
ENV ARCHIVO_DATA=/app/backend/data
USER 10001
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8001} --no-server-header"]
