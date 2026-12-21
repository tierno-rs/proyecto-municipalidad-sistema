# Imagen del Archivo Digital de Gerencia para un servidor (VM o VPS).
# Se construye desde la carpeta raíz del proyecto:  docker build -f backend/Dockerfile -t archivo-gerencia .
# Lo normal es usar docker-compose.yml, que además levanta MySQL (MariaDB) y HTTPS.

# 1) Pantalla (React): se compila aquí, así el servidor no necesita Node.
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# 2) Backend (FastAPI) con Tesseract.
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-spa ca-certificates tzdata \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend /app/backend
COPY ampliar_sgd_tamburco.sql operaciones_sistema.sql /app/
COPY --from=web /web/dist /app/frontend/dist
# Datos persistentes (PDF, cola de carga, respaldos): montar un volumen en /datos.
RUN mkdir -p /datos /respaldos && chown -R 10001:10001 /datos /respaldos
ENV ARCHIVO_DATA=/datos \
    ARCHIVO_WEB=/app/frontend/dist \
    PYTHONUNBUFFERED=1 \
    TZ=America/Lima
WORKDIR /app/backend
USER 10001
EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8001/api/vivo', timeout=4).status == 200 else 1)"
# Un solo proceso: la cola de OCR y los respaldos automáticos corren dentro del servidor.
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8001} --no-server-header"]
