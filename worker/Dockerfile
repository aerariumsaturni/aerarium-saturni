# The worker image: every scheduled job and every one-off command runs from this one image
# (scheduler, ingestion, report, monitor, backup, cli, control). Build it once with
# `docker compose up -d --build`; there is no per-job image any more.
#
# No secret in the image: .env and secrets/ are excluded by .dockerignore and arrive at run
# time (env_file, read-only bind mount).
FROM python:3.13-slim

# 1) System packages. pg_dump must match the server (postgres:16) and Debian's own client is
#    newer, so the client comes from the PostgreSQL project's apt repository (PGDG), which
#    publishes arm64 and amd64. gnupg is also what jobs/backup.sh uses to encrypt dumps.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends bash ca-certificates curl gnupg; \
    install -d /usr/share/postgresql-common/pgdg; \
    curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
        https://www.postgresql.org/media/keys/ACCC4CF8.asc; \
    . /etc/os-release; \
    echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends postgresql-client-16; \
    apt-get purge -y --auto-remove curl; \
    rm -rf /var/lib/apt/lists/*

# 2) Optional: the Claude CLI, for the AI features that run it as a subprocess. Off by default,
#    and when it is off this layer installs nothing. Build with
#    `--build-arg WITH_CLAUDE_CLI=true` or the compose.claude-cli.yml overlay.
#    Method: Anthropic's signed apt repository for Debian, stable channel, as documented at
#    https://code.claude.com/docs/en/setup ("Install with Linux package managers"), read
#    2026-12-21. It ships the native binary, so no Node.js is needed. The signing key
#    fingerprint is checked before the repository is trusted.
ARG WITH_CLAUDE_CLI=false
RUN set -eux; \
    if [ "$WITH_CLAUDE_CLI" = "true" ]; then \
        apt-get update; \
        apt-get install -y --no-install-recommends curl gnupg; \
        install -d -m 0755 /etc/apt/keyrings; \
        curl -fsSL https://downloads.claude.ai/keys/claude-code.asc -o /etc/apt/keyrings/claude-code.asc; \
        gpg --show-keys --with-colons /etc/apt/keyrings/claude-code.asc | grep -q '^fpr:::::::::31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE:'; \
        echo "deb [signed-by=/etc/apt/keyrings/claude-code.asc] https://downloads.claude.ai/claude-code/apt/stable stable main" \
            > /etc/apt/sources.list.d/claude-code.list; \
        apt-get update; \
        apt-get install -y --no-install-recommends claude-code; \
        apt-get purge -y --auto-remove curl; \
        rm -rf /var/lib/apt/lists/*; \
    fi

WORKDIR /app

# 3) Python dependencies before the code, so the layers cache. Root requirements plus the
#    report's numpy.
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY report/requirements.txt /app/report-requirements.txt
RUN pip install --no-cache-dir -r /app/report-requirements.txt

# 4) The code. Whole packages, so no import is missed: the provider registry discovers
#    connectors/*/provider.py at run time and the gates import each other. Tests, docs, .env
#    and secrets/ stay out (see .dockerignore).
COPY core /app/core
COPY connectors /app/connectors
COPY db /app/db
COPY analytics /app/analytics
COPY report /app/report
COPY monitor /app/monitor
COPY ai /app/ai
COPY scheduler /app/scheduler
COPY control /app/control
# The currency gate (analytics/check_gate_valuta.py) imports `api.queries`, a pure module.
# Only what the jobs need is copied: the web server, its routes and its dependencies stay in the api image.
COPY api/__init__.py /app/api/__init__.py
COPY api/queries.py /app/api/queries.py
# The notes and labels of those queries come from the API's language catalogs.
COPY api/language.py /app/api/language.py
COPY api/locales /app/api/locales
# The settings page imports an Alpian statement with the API's own function (control/worker.py).
COPY api/alpian_upload.py /app/api/alpian_upload.py
# The backup runs as `python -m jobs.run_backup` from /app: it applies the settings file, then
# starts jobs/backup.sh.
COPY jobs /app/jobs
# The ingestion orchestrator sits at /app/run_ingestion.py.
COPY jobs/run_ingestion.py /app/run_ingestion.py

# No default entrypoint: every Compose service sets its own. `python -m scheduler` is the
# long-running one.
CMD ["python", "-u", "-m", "scheduler", "--loop"]
