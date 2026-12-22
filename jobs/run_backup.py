"""Backup entry point: lay the settings file over the environment, then run `jobs/backup.sh`.

The backup is a shell script, which cannot read `config/settings.json`. This wrapper applies the
overlay first and replaces itself with the script, so the script sees the page's values
(`BACKUP_RETENTION_DAYS`, `BACKUP_GPG_RECIPIENT`) and keeps its own exit code.

    python -m jobs.run_backup           # from /app, as the `backup` service and the scheduler do
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

SCRIPT = "jobs/backup.sh"


def main() -> None:
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:     # `python jobs/run_backup.py` puts only jobs/ on the path
        sys.path.insert(0, root)
    try:
        from core import overrides
        overrides.apply()
    except Exception as exc:  # noqa: BLE001 - a settings problem must never stop a backup
        logging.getLogger("jobs.run_backup").error(
            "settings file not applied, the backup runs with .env values (%s)", type(exc).__name__)
    os.execvp("bash", ["bash", SCRIPT])


if __name__ == "__main__":
    main()
