# JASS Trace — imagen de la aplicación
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    JASS_ENFORCE_SECRETS=1

WORKDIR /app

# Dependencias primero: se reutiliza la capa mientras no cambie requirements.txt
COPY backend/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

# Código (el .dockerignore deja fuera pruebas, herramientas, secretos y el paquete opcional de Carrier)
COPY backend/ ./

# Usuario sin privilegios
RUN useradd --create-home --uid 1000 jass && chown -R jass:jass /app
USER jass

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"

# Un solo proceso a propósito: los respaldos y reportes programados corren dentro de la aplicación
# y se duplicarían con varios workers. Detrás del proxy (Caddy) se confía en las cabeceras X-Forwarded-*.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
