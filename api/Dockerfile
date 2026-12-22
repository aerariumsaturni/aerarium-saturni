# API FastAPI read-only delle metriche. Solo lettura da Postgres.
# Privacy: NESSUN segreto nell'immagine — le credenziali Postgres arrivano da variabili
# d'ambiente a runtime (docker-compose), mai copiate nel build (.dockerignore esclude .env).
FROM python:3.13-slim

WORKDIR /app

# Dipendenze prima del codice, per sfruttare la cache dei layer.
COPY api/requirements.txt /app/api/requirements.txt
RUN pip install --no-cache-dir -r /app/api/requirements.txt

# Solo il codice necessario all'API: il package `api` (route + query) e la
# matematica `analytics`. Nessun connettore (l'API costruisce il DSN da env),
# nessun test, nessun .env (vedi .dockerignore).
COPY analytics /app/analytics
COPY api /app/api
# Settings, i18n and redaction shared by every image.
COPY core /app/core
# l'upload dell'estratto usa il parser e l'import del connettore Alpian (solo questo).
COPY connectors/__init__.py /app/connectors/__init__.py
COPY connectors/alpiancsv /app/connectors/alpiancsv
# Which bank accounts were closed (CASSA): this module only, without the connector.
COPY connectors/enablebanking/__init__.py /app/connectors/enablebanking/__init__.py
COPY connectors/enablebanking/closed.py /app/connectors/enablebanking/closed.py

EXPOSE 8000
# host 0.0.0.0 DENTRO il container; sull'host l'esposizione è solo 127.0.0.1 (compose).
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
