# backup.sh registra ogni esecuzione in job_runs (migrazione 014): controllo statico dello
# script + prova con psql/pg_dump finti (solo dove c'e' bash).
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "backup.sh"


def test_backup_sh_has_job_run_insert():
    testo = SCRIPT.read_text(encoding="utf-8")
    assert "INSERT INTO job_runs" in testo
    assert "trap on_exit EXIT" in testo
    # un solo trap EXIT: un secondo lo sovrascriverebbe e il run non verrebbe registrato
    assert testo.count("trap on_exit EXIT") == 1
    assert "trap cleanup_scratch" not in testo and "trap 'cleanup_scratch" not in testo
    # valori passati a psql con -v e citati :'nome' (niente concatenazione nello SQL)
    assert ":'status'" in testo and ":'error'" in testo


@pytest.mark.skipif(os.name == "nt", reason="stub shebang scripts need a POSIX host")
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash non disponibile")
def test_failed_dump_records_failed_run(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "psql.log"
    (bin_dir / "psql").write_text(
        '#!/bin/bash\necho "ARGS: $*" >> "$STUB_LOG"\n'
        'if [[ " $* " == *" -v job=backup "* ]]; then echo "STDIN: $(cat)" >> "$STUB_LOG"; fi\n',
        encoding="utf-8")
    (bin_dir / "pg_dump").write_text('#!/bin/bash\necho boom >&2\nexit 5\n', encoding="utf-8")
    for exe in bin_dir.iterdir():
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "STUB_LOG": str(log),
           "PGPASSWORD": "x", "BACKUP_DIR": str(tmp_path / "dumps")}
    proc = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
    assert proc.returncode == 5
    registro = log.read_text(encoding="utf-8")
    assert "-v job=backup" in registro and "-v status=failed" in registro
    assert "backup exit 5" in registro
    assert "INSERT INTO job_runs" in registro


# --- restore-test: the tables the running stack rewrites are not compared by content ---

STUB_PSQL = r'''#!/bin/bash
db=""; args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do [[ "${args[i]}" == "-d" ]] && db="${args[i+1]}"; done
sql="$*"
echo "psql db=${db} $*" >> "$STUB_LOG"
if [[ " $* " == *" -v job=backup "* ]]; then cat >/dev/null; exit 0; fi
if [[ "$sql" == *pg_tables* ]]; then
  printf '%s\n' public.job_runs public.monitor_heartbeat public.scheduler_state
  exit 0
fi
if [[ "$sql" == *"count(*)"* ]]; then
  if [[ "$sql" == *scheduler_state* || "$sql" == *monitor_heartbeat* ]]; then
    [[ "$db" == restore_test ]] && echo "1|restored" || echo "1|live-and-newer"
  else
    echo "3|same"
  fi
fi
exit 0
'''


def _run_backup(tmp_path, psql_body):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    (bin_dir / "psql").write_text(psql_body, encoding="utf-8")
    (bin_dir / "pg_dump").write_text('#!/bin/bash\nwhile [[ $# -gt 0 ]]; do '
                                     '[[ "$1" == -f ]] && : > "$2"; shift; done\n', encoding="utf-8")
    (bin_dir / "pg_restore").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
    for exe in bin_dir.iterdir():
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "STUB_LOG": str(log),
           "PGPASSWORD": "x", "BACKUP_DIR": str(tmp_path / "dumps")}
    return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)


@pytest.mark.skipif(os.name == "nt", reason="stub shebang scripts need a POSIX host")
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash non disponibile")
def test_heartbeat_tables_changing_after_the_dump_do_not_fail_the_restore_test(tmp_path):
    proc = _run_backup(tmp_path, STUB_PSQL)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "restore-test OK" in proc.stdout
    assert "FAIL" not in proc.stdout


@pytest.mark.skipif(os.name == "nt", reason="stub shebang scripts need a POSIX host")
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash non disponibile")
@pytest.mark.parametrize("table", ["job_requests", "bank_accesses", "incidents", "manual_uploads"])
def test_a_row_written_by_the_page_or_the_monitor_meanwhile_does_not_fail_the_backup(tmp_path, table):
    body = STUB_PSQL.replace("public.scheduler_state\n", f"public.scheduler_state public.{table}\n"
                             ).replace("*scheduler_state* ||", f"*scheduler_state* || \"$sql\" == *{table}* ||")
    proc = _run_backup(tmp_path, body)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"OK   public.{table}: present in the restore" in proc.stdout


@pytest.mark.skipif(os.name == "nt", reason="stub shebang scripts need a POSIX host")
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash non disponibile")
def test_other_tables_are_still_compared_by_content(tmp_path):
    body = STUB_PSQL.replace('echo "3|same"',
                             '[[ "$db" == restore_test ]] && echo "3|restored" || echo "3|live"')
    proc = _run_backup(tmp_path, body)
    assert proc.returncode == 1
    assert "FAIL public.job_runs" in proc.stdout


@pytest.mark.skipif(os.name == "nt", reason="stub shebang scripts need a POSIX host")
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash non disponibile")
def test_a_heartbeat_table_missing_from_the_restore_fails(tmp_path):
    body = STUB_PSQL.replace(
        "printf '%s\\n' public.job_runs public.monitor_heartbeat public.scheduler_state",
        "if [[ \"$db\" == restore_test ]]; then printf '%s\\n' public.job_runs public.monitor_heartbeat;"
        " else printf '%s\\n' public.job_runs public.monitor_heartbeat public.scheduler_state; fi")
    proc = _run_backup(tmp_path, body)
    assert proc.returncode == 1
    assert "public.scheduler_state" in proc.stdout and "FAIL" in proc.stdout


@pytest.mark.skipif(os.name == "nt", reason="needs a POSIX host")
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash non disponibile")
@pytest.mark.parametrize("valore", ["0", "-1", "1_4", "abc", "007", "3.5", "1 2"])
def test_una_retention_non_valida_non_cancella_nulla(tmp_path, valore):
    dumps = tmp_path / "dumps"
    dumps.mkdir()
    vecchio = dumps / "fintech-2020.dump"
    vecchio.write_bytes(b"x")
    os.utime(vecchio, (1_000_000_000, 1_000_000_000))
    env = {**os.environ, "PGPASSWORD": "x", "BACKUP_DIR": str(dumps),
           "BACKUP_RETENTION_DAYS": valore}
    proc = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
    assert proc.returncode == 2
    assert "BACKUP_RETENTION_DAYS" in proc.stderr
    assert vecchio.exists()
