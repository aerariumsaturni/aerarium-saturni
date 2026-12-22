"""Compose shape: one worker image for every scheduled job, and the scheduler service."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import yaml

from core import settings
from scheduler import jobs as scheduler_jobs

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_TEXT = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
COMPOSE = yaml.safe_load(COMPOSE_TEXT)
SERVICES = COMPOSE["services"]
WORKER_SERVICES = ("scheduler", "ingestion", "report", "monitor", "backup", "cli", "control")


def test_project_name_is_set():
    assert COMPOSE["name"] == "aerarium-saturni"


def test_no_container_name():
    assert "container_name" not in COMPOSE_TEXT
    assert not [n for n, s in SERVICES.items() if "container_name" in s]


def test_no_docker_socket_anywhere():
    assert "docker.sock" not in COMPOSE_TEXT
    assert not (ROOT / "compose.claude-cli.yml").exists() or \
        "docker.sock" not in (ROOT / "compose.claude-cli.yml").read_text(encoding="utf-8")


def test_scheduler_service_shape():
    s = SERVICES["scheduler"]
    assert s["entrypoint"] == ["python", "-u", "-m", "scheduler"]
    assert s["command"] == ["--loop"]
    assert s["restart"] == "unless-stopped"
    assert s["init"] is True                      # signals reach the scheduler, zombies get reaped
    assert "ports" not in s
    assert "profiles" not in s                    # starts with `docker compose up -d`
    assert s["env_file"] in (".env", [".env"])
    assert s["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert "./secrets:/app/secrets:ro" in s["volumes"]
    assert "./backups:/backups" in s["volumes"]
    assert "./data/alpian:/app/data/alpian" in s["volumes"]
    assert "./data/report-fallback:/app/data/report-fallback" in s["volumes"]


def test_every_job_service_uses_the_worker_image():
    images = set()
    for name in WORKER_SERVICES:
        service = SERVICES[name]
        assert service["build"]["dockerfile"] == "worker/Dockerfile", name
        assert service["build"]["context"] == ".", name
        images.add(service["image"])
    assert len(images) == 1, "the services must share one image tag so it is built once"


def test_job_services_keep_their_entrypoints():
    assert SERVICES["ingestion"]["entrypoint"] == ["python", "-u", "/app/run_ingestion.py"]
    assert SERVICES["report"]["entrypoint"] == ["python", "-u", "-m", "report.run"]
    assert SERVICES["backup"]["entrypoint"] == ["python", "-m", "jobs.run_backup"]
    assert SERVICES["cli"]["entrypoint"] == ["python", "-m", "core.cli"]
    assert SERVICES["monitor"]["entrypoint"] == ["python", "-u", "-m", "monitor.run"]


def test_backup_environment_reaches_the_scheduler_and_the_backup_service():
    needed = {"PGHOST": "postgres", "PGUSER": "${POSTGRES_USER}", "PGPASSWORD": "${POSTGRES_PASSWORD}",
              "FINTECH_DB": "${POSTGRES_DB}", "METABASE_DB": "metabase"}
    for name in ("scheduler", "backup"):
        env = SERVICES[name]["environment"]
        for key, value in needed.items():
            assert env.get(key) == value, f"{name}: {key}"
        assert "BACKUP_RETENTION_DAYS" in env
        assert SERVICES[name]["environment"]["POSTGRES_HOST"] == "postgres"
    assert "./backups:/backups" in SERVICES["backup"]["volumes"]


def test_schedule_settings_are_never_interpolated():
    """An unset `${SCHEDULE_X:-}` would become empty, and an empty value disables the job."""
    assert not re.search(r"\$\{?SCHEDULE", COMPOSE_TEXT)
    for service in SERVICES.values():
        env = service.get("environment", {})
        assert not [k for k in env if k.startswith("SCHEDULE")]


def test_scheduler_settings_arrive_through_env_file_only():
    """Every setting the scheduler or its jobs read is a registered setting that .env can set;
    the scheduler's `environment` block must not shadow one with a fixed or empty value."""
    registered = {s.key for s in settings.all_settings()}
    keys = {job.setting for job in scheduler_jobs.JOBS.values()} | {"SCHEDULER_JOB_TIMEOUT_MINUTES", "APP_TIMEZONE"}
    assert keys <= registered
    env = set(SERVICES["scheduler"]["environment"])
    assert not keys & env, f"shadowed in the scheduler environment: {sorted(keys & env)}"
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in sorted(k for k in keys if k.startswith("SCHEDULE")):
        assert re.search(rf"^{key}=", example, re.M), key


def test_worker_overlay_for_the_claude_cli_if_present():
    overlay = ROOT / "compose.claude-cli.yml"
    assert overlay.exists()
    data = yaml.safe_load(overlay.read_text(encoding="utf-8"))
    for name in WORKER_SERVICES:
        assert name in data["services"], f"{name} would rebuild the shared image without the CLI"
        assert data["services"][name]["build"]["args"]["WITH_CLAUDE_CLI"] == "true"
    assert "${CLAUDE_CONFIG_DIR}" in overlay.read_text(encoding="utf-8")
    assert ":ro" in overlay.read_text(encoding="utf-8")


def test_worker_dockerfile_defaults():
    text = (ROOT / "worker" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^ARG WITH_CLAUDE_CLI=false$", text, re.M)
    assert "postgresql-client-16" in text
    assert "docker.sock" not in text


# --- compose.no-metabase.yml: small hosts (Metabase needs over 1 GB of RAM) ---

NO_METABASE = ROOT / "compose.no-metabase.yml"


def test_no_metabase_overlay_puts_only_metabase_behind_a_profile():
    overlay = yaml.safe_load(NO_METABASE.read_text(encoding="utf-8"))
    assert list(overlay["services"]) == ["metabase"]
    assert overlay["services"]["metabase"] == {"profiles": ["metabase"]}


def test_nothing_depends_on_metabase():
    for name, service in SERVICES.items():
        assert "metabase" not in (service.get("depends_on") or {}), name


def test_metabase_starts_by_default_without_the_overlay():
    assert "profiles" not in SERVICES["metabase"]


# --- the settings file (config/) ---

READ_SETTINGS = ("scheduler", "monitor", "ingestion", "report", "backup")


def test_every_process_that_reads_settings_mounts_the_folder_read_only():
    for name in READ_SETTINGS:
        assert "./config:/app/config:ro" in SERVICES[name]["volumes"], name


def test_only_the_cli_and_the_control_service_write_the_settings_folder():
    assert "./config:/app/config" in SERVICES["cli"]["volumes"]
    writers = [n for n, s in SERVICES.items()
               if any(str(v).split(":")[0] == "./config" and not str(v).endswith(":ro")
                      for v in s.get("volumes", []))]
    assert sorted(writers) == ["cli", "control"]


def test_the_api_sees_only_its_own_copy_of_the_settings():
    volumes = SERVICES["api"]["volumes"]
    assert "./config/api:/app/config:ro" in volumes
    assert not [v for v in volumes if str(v).startswith("./config:")]


def test_config_is_ignored_by_git_and_by_docker():
    assert re.search(r"^/?config/?$", (ROOT / ".gitignore").read_text(encoding="utf-8"), re.M)
    assert re.search(r"^/?config/?$", (ROOT / ".dockerignore").read_text(encoding="utf-8"), re.M)


def test_the_backup_goes_through_the_wrapper_that_applies_the_settings():
    """The scheduler and the `backup` service run `python -m jobs.run_backup`; the wrapper must be
    in the image (the Dockerfile copies the whole jobs/ folder, which .dockerignore does not
    exclude) and must start the script that is also copied."""
    assert SERVICES["backup"]["entrypoint"] == ["python", "-m", "jobs.run_backup"]
    assert scheduler_jobs.JOBS["backup"].argv(None) == ["python", "-m", "jobs.run_backup"]
    dockerfile = (ROOT / "worker" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^COPY jobs /app/jobs$", dockerfile, re.M)
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "jobs" not in ignored and "jobs/*.py" not in ignored
    assert (ROOT / "jobs" / "run_backup.py").exists() and (ROOT / "jobs" / "backup.sh").exists()
    assert 'SCRIPT = "jobs/backup.sh"' in (ROOT / "jobs" / "run_backup.py").read_text(encoding="utf-8")


# --- the control service (settings page) ---

def test_control_service_shape():
    s = SERVICES["control"]
    assert s["entrypoint"] == ["python", "-u", "-m", "control"]
    assert s["restart"] == "unless-stopped"
    assert s["env_file"] in (".env", [".env"])
    assert not {"ports", "expose", "profiles", "privileged", "network_mode", "depends_on"} & set(s)
    assert s["volumes"] == ["./config:/app/config", "./secrets:/app/secrets",
                            "./data/import:/app/data/import", "./data/alpian:/app/data/alpian",
                            "./backups:/backups:ro"]
    check = s["healthcheck"]["test"]
    assert check[:3] == ["CMD", "python", "-c"] and "127.0.0.1:8200/health" in check[3]
    compile(check[3], "healthcheck", "exec")


def test_the_dashboard_knows_the_control_service_but_does_not_wait_for_it():
    assert SERVICES["web"]["environment"]["CONTROL_INTERNAL_URL"] == "http://control:8200"
    for name, service in SERVICES.items():
        assert "control" not in (service.get("depends_on") or {}), name


def test_control_needs_no_new_key_in_an_older_env_file():
    block = COMPOSE_TEXT[COMPOSE_TEXT.index("  control:\n"):COMPOSE_TEXT.index("  # Ingestion on demand")]
    assert "${" not in block
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert not re.search(r"^#?CONTROL", env, re.M)


def test_control_is_in_the_image_with_the_versions_of_the_api():
    assert re.search(r"^COPY control /app/control$",
                     (ROOT / "worker" / "Dockerfile").read_text(encoding="utf-8"), re.M)
    worker = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    api = (ROOT / "api" / "requirements.txt").read_text(encoding="utf-8")
    for package in ("fastapi", "uvicorn"):
        pin = re.compile(rf"^{package}(?:\[\w+\])?==(\S+)$", re.M)
        assert pin.findall(worker) == pin.findall(api) != []


# --- remote access (Tailscale) ---

def test_tailscale_has_no_way_in_and_no_privilege():
    s = SERVICES["tailscale"]
    assert re.fullmatch(r"tailscale/tailscale:v\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", s["image"])
    assert s["entrypoint"] == ["sh", "/app/tailscale.sh"] and (ROOT / "remote" / "tailscale.sh").exists()
    assert s["restart"] == "unless-stopped" and s["init"] is True and s["read_only"] is True
    assert not {"ports", "expose", "profiles", "privileged", "network_mode", "devices", "env_file",
                "environment", "depends_on"} & set(s)
    assert s["cap_drop"] == ["ALL"] and sorted(s["cap_add"]) == ["DAC_OVERRIDE", "NET_RAW"]
    assert s["security_opt"] == ["no-new-privileges:true"]
    assert s["volumes"] == ["./remote/tailscale.sh:/app/tailscale.sh:ro", "./config/remote:/config/remote",
                            "tailscale:/var/lib/tailscale"]
    assert "tailscale" in COMPOSE["volumes"]


def test_a_new_script_makes_a_new_container():
    """`docker compose up -d` compares the definition, not the content of a mounted file."""
    text = (ROOT / "remote" / "tailscale.sh").read_text(encoding="utf-8")
    now = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    assert SERVICES["tailscale"]["labels"] == {"aerarium.script": now}, (
        f"remote/tailscale.sh has changed: in docker-compose.yml set aerarium.script to \"{now}\"")


def test_tailscale_shares_a_network_with_the_dashboard_only():
    on_it = [name for name, s in SERVICES.items() if "remote" in s.get("networks", [])]
    assert sorted(on_it) == ["tailscale", "web"]
    assert SERVICES["tailscale"]["networks"] == ["remote"]
    assert SERVICES["web"]["networks"] == ["default", "remote"]


def test_nothing_waits_for_tailscale():
    for name, service in SERVICES.items():
        assert "tailscale" not in (service.get("depends_on") or {}), name
