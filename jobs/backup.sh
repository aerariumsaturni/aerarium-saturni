#!/usr/bin/env bash
# Job di backup giornaliero.
#
# Gira DENTRO un container `postgres:16` (stesse tool di pg_dump/pg_restore della
# versione del server) e parla col servizio `postgres` sulla rete Docker interna.
# NON serve un'immagine custom: usa l'image stock postgres:16.
#
# Sequenza:
#   1. pg_dump -Fc (custom format, compresso) di `fintech` e `metabase` -> /backups
#   2. Retention: elimina i *.dump piu' vecchi di N giorni (BACKUP_RETENTION_DAYS, def. 14)
#   3. Restore-test: ricrea un DB scratch, pg_restore dell'ultimo dump di `fintech`,
#      ricava dal CATALOGO l'elenco di TUTTE le tabelle applicative (ogni schema tranne
#      pg_catalog/information_schema/pg_toast) e per ognuna confronta conteggio righe e
#      checksum del contenuto tra origine e scratch; confronta anche l'insieme delle
#      tabelle. Qualsiasi divergenza -> exit 1 (allarme). Scratch pulito alla fine.
#      Niente elenco cablato: una tabella nuova entra nel confronto da sola.
#
# Principio: un backup mai ripristinato non e' un backup.
# Privacy: nessun segreto in chiaro. PGPASSWORD/PGHOST/PGUSER arrivano da env (compose -> .env).
set -euo pipefail

# --- Config da env (con default sicuri) -------------------------------------
PGHOST="${PGHOST:-postgres}"
PGUSER="${PGUSER:-fintech}"
export PGHOST PGUSER
# PGPASSWORD deve arrivare da env (compose). Fail esplicito se manca.
: "${PGPASSWORD:?PGPASSWORD is not set (it must come from .env through compose)}"
export PGPASSWORD

BACKUP_DIR="${BACKUP_DIR:-/backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
# .env values do not pass through the settings checks: a retention that is not a positive whole
# number (0, -1, "1_4", "abc") must never reach `find -mtime ... -delete`, which would remove
# every dump or fail halfway.
case "${RETENTION_DAYS}" in
  ''|*[!0-9]*|0|0[0-9]*) echo "BACKUP_RETENTION_DAYS must be a positive integer (value: '${RETENTION_DAYS}')" >&2; exit 2 ;;
esac
FINTECH_DB="${FINTECH_DB:-fintech}"
METABASE_DB="${METABASE_DB:-metabase}"
SCRATCH_DB="${SCRATCH_DB:-restore_test}"

# Restore-test: le tabelle da confrontare NON sono piu' cablate qui (prima erano 5 su 9): si ricavano dal catalogo, vedi sez. 3.
# Checksum per tabella (md5 del contenuto ordinato) oltre al conteggio: 1 = attivo (default).
# Costo trascurabile sul DB attuale (< 1 MB); mettere 0 solo se il DB diventasse enorme.
RESTORE_CHECKSUM="${BACKUP_RESTORE_CHECKSUM:-1}"

# --- Cifratura a riposo + off-site (opt-in) ------------------------
# Cifratura: se BACKUP_GPG_RECIPIENT è impostato, i dump VERIFICATI vengono cifrati con
# la CHIAVE PUBBLICA gpg del destinatario. Modello a chiave pubblica: il server NON
# detiene alcun segreto di decifratura (cifra con la pubblica); la chiave PRIVATA resta
# off-site, in custodia, per il restore. gpg è già nell'immagine stock postgres:16.
# ⚠️ Perdere la chiave privata = backup irrecuperabili: custodirla off-site.
GPG_RECIPIENT="${BACKUP_GPG_RECIPIENT:-}"
GPG_PUBKEY_FILE="${BACKUP_GPG_PUBKEY_FILE:-}"
# Off-site: se BACKUP_OFFSITE_DIR è impostato, gli artefatti finali (cifrati se la
# cifratura è attiva) vengono copiati lì = 3a gamba della regola 3-2-1.
OFFSITE_DIR="${BACKUP_OFFSITE_DIR:-}"

TS="$(date -u +%Y%m%d-%H%M%S)"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"; }

# --- Registro dei run (migrazione 014, tabella job_runs) ---------------------
# Una riga per esecuzione, scritta dal trap EXIT: ok se exit 0, failed altrimenti, con il
# motivo noto (FAIL_REASON). FAIL-SOFT: se il DB o la tabella non ci sono lo script non cambia
# esito. Il testo dell'errore e' fatto solo di messaggi di questo script (nessun segreto).
# Le variabili passano a psql con -v e si citano con :'nome': nessun problema di quoting.
JOB_STARTED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
FAIL_REASON=""
record_job_run() {
  local rc="$1" status="ok" error=""
  if [[ "${rc}" -ne 0 ]]; then
    status="failed"
    error="backup exit ${rc}${FAIL_REASON:+: ${FAIL_REASON}}"
  fi
  psql -X -d "${FINTECH_DB}" -v ON_ERROR_STOP=1 -v job=backup -v started="${JOB_STARTED}" \
       -v status="${status}" -v error="${error:0:500}" >/dev/null 2>&1 <<'SQL' \
    || log "   (writing the run to job_runs failed: ignored)"
INSERT INTO job_runs (job, started_at, finished_at, status, error)
VALUES (:'job', :'started'::timestamptz, now(), :'status', NULLIF(:'error', ''));
SQL
}

# Pulizia comune a ogni uscita: DB scratch, GNUPGHOME temporaneo, poi la riga in job_runs.
GNUPG_TMP=""
cleanup_scratch() {
  psql -d postgres -v ON_ERROR_STOP=1 -c \
    "DROP DATABASE IF EXISTS ${SCRATCH_DB} WITH (FORCE);" >/dev/null 2>&1 || true
}
cleanup_gpg() { [[ -n "${GNUPG_TMP}" ]] && rm -rf "${GNUPG_TMP}" 2>/dev/null || true; }
on_exit() {
  local rc=$?
  trap - EXIT
  cleanup_scratch
  cleanup_gpg
  record_job_run "${rc}"
  exit "${rc}"
}
trap on_exit EXIT

log "=== Backup: START (host=${PGHOST} user=${PGUSER} dir=${BACKUP_DIR}) ==="
mkdir -p "${BACKUP_DIR}"

# --- 1) Dump custom-format di entrambi i DB ---------------------------------
FINTECH_DUMP="${BACKUP_DIR}/${FINTECH_DB}-${TS}.dump"
METABASE_DUMP="${BACKUP_DIR}/${METABASE_DB}-${TS}.dump"

log "1) pg_dump -Fc ${FINTECH_DB} -> ${FINTECH_DUMP}"
pg_dump -Fc -d "${FINTECH_DB}" -f "${FINTECH_DUMP}"
log "   ${FINTECH_DB}: $(du -h "${FINTECH_DUMP}" | cut -f1)"

log "1) pg_dump -Fc ${METABASE_DB} -> ${METABASE_DUMP}"
pg_dump -Fc -d "${METABASE_DB}" -f "${METABASE_DUMP}"
log "   ${METABASE_DB}: $(du -h "${METABASE_DUMP}" | cut -f1)"

# --- 2) Retention: elimina i dump piu' vecchi di N giorni --------------------
log "2) Retention: deleting *.dump / *.dump.gpg older than ${RETENTION_DAYS} days in ${BACKUP_DIR}"
# -mtime +N elimina i file modificati piu' di N*24h fa. -print per log. Copre sia i dump
# in chiaro sia quelli cifrati (a regime, con cifratura attiva, sono *.dump.gpg).
deleted="$(find "${BACKUP_DIR}" -maxdepth 1 -type f \( -name '*.dump' -o -name '*.dump.gpg' \) -mtime "+${RETENTION_DAYS}" -print -delete | wc -l | tr -d ' ')"
log "   deleted ${deleted} expired dumps"

# --- 3) Restore-test su DB scratch usa-e-getta ------------------------------
log "3) Restore test: recreating ${SCRATCH_DB} and restoring ${FINTECH_DB} from the latest dump"

# Il drop dello scratch anche su errore/exit e' garantito da on_exit (trap EXIT in cima).

# Drop + create scratch (idempotente). WITH (FORCE) termina eventuali connessioni residue.
psql -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS ${SCRATCH_DB} WITH (FORCE);"
psql -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE ${SCRATCH_DB};"

# pg_restore dell'ultimo dump di fintech nello scratch.
# --no-owner/--no-privileges: lo scratch puo' avere ownership diversa, non rilevante per i conteggi.
log "   pg_restore ${FINTECH_DUMP} -> ${SCRATCH_DB}"
pg_restore --no-owner --no-privileges -d "${SCRATCH_DB}" "${FINTECH_DUMP}"

# Elenco delle tabelle applicative dal catalogo (identificatori gia' quotati con %I).
# -X: ignora eventuali psqlrc; ON_ERROR_STOP: un errore SQL = exit non-zero.
list_tables() {
  psql -X -v ON_ERROR_STOP=1 -d "$1" -tA -c \
    "SELECT format('%I.%I', schemaname, tablename) FROM pg_tables
      WHERE schemaname NOT IN ('pg_catalog','information_schema')
        AND schemaname NOT LIKE 'pg_toast%' AND schemaname NOT LIKE 'pg_temp%'
      ORDER BY 1;"
}
# "<conteggio>|<md5>" di una tabella. Il checksum e' l'md5 degli md5 di riga ordinati:
# indipendente dall'ordine fisico, sensibile a qualsiasi valore diverso.
table_fingerprint() {
  local db="$1" tbl="$2" sql
  if [[ "${RESTORE_CHECKSUM}" == "1" ]]; then
    sql="SELECT count(*) || '|' || coalesce(md5(string_agg(h, '' ORDER BY h)), '-')
           FROM (SELECT md5(t::text) AS h FROM ${tbl} t) s;"
  else
    sql="SELECT count(*) || '|nochk' FROM ${tbl};"
  fi
  psql -X -v ON_ERROR_STOP=1 -d "${db}" -tA -c "${sql}"
}

# Bookkeeping tables that the running stack writes at any moment, also while this job holds the
# job lock: the scheduler its state and heartbeat, the monitor its heartbeat and the incidents,
# the settings page its requests, the accesses to a bank and the record of an upload. They change
# between the dump and the comparison, so a content checksum of the live table would fail the
# backup for nothing. Only their content is not compared: they must still exist in the restored
# database. A table that holds money data never goes here.
VOLATILE_TABLES=" public.scheduler_state public.monitor_heartbeat public.incidents public.job_requests public.bank_accesses public.manual_uploads "

fail_restore() {
  FAIL_REASON="restore test FAILED: $*"
  log "=== Backup: FAIL — ${FAIL_REASON} ==="
  exit 1
}

if ! src_tables="$(list_tables "${FINTECH_DB}")"; then fail_restore "the catalog of ${FINTECH_DB} cannot be read"; fi
if ! dst_tables="$(list_tables "${SCRATCH_DB}")"; then fail_restore "the catalog of ${SCRATCH_DB} cannot be read"; fi
n_tables="$(printf '%s\n' "${src_tables}" | grep -c . || true)"
if [[ "${n_tables}" -eq 0 ]]; then
  fail_restore "no application table in ${FINTECH_DB} (empty catalog?)"
fi

log "   Application tables from the catalog (${n_tables}): $(echo ${src_tables})"
mismatch=0
# 3a) Stesso insieme di tabelle su origine e restore.
if [[ "${src_tables}" != "${dst_tables}" ]]; then
  log "     FAIL the set of tables differs:"
  diff <(printf '%s\n' "${src_tables}") <(printf '%s\n' "${dst_tables}") \
    | sed -n 's/^< /       only in source: /p; s/^> /       only in restore: /p' || true
  mismatch=1
fi

# 3b) Conteggio (+ checksum) per ogni tabella dell'origine.
log "   Comparison per table (${FINTECH_DB} vs ${SCRATCH_DB}), checksum=${RESTORE_CHECKSUM}:"
while IFS= read -r tbl; do
  [[ -z "${tbl}" ]] && continue
  if [[ "${VOLATILE_TABLES}" == *" ${tbl} "* ]]; then
    if grep -qxF "${tbl}" <<< "${dst_tables}"; then
      log "     OK   ${tbl}: present in the restore, content not compared (written continuously)"
    else
      log "     FAIL ${tbl}: missing from the restore"
      mismatch=1
    fi
    continue
  fi
  src="$(table_fingerprint "${FINTECH_DB}" "${tbl}")" || src="ERROR"
  dst="$(table_fingerprint "${SCRATCH_DB}" "${tbl}")" || dst="ERROR"
  if [[ "${src}" == "${dst}" && "${src}" != "ERROR" ]]; then
    log "     OK   ${tbl}: ${src%%|*} rows, checksum ${src#*|}"
  else
    log "     FAIL ${tbl}: source=${src} != restore=${dst}"
    mismatch=1
  fi
done <<< "${src_tables}"

# cleanup_scratch verra' invocato da on_exit (trap EXIT).

if [[ "${mismatch}" -ne 0 ]]; then
  fail_restore "tables or contents differ (see the FAIL lines above)"
fi
log "   restore-test OK on ${n_tables} tables"

# --- 4) Cifratura a riposo (opt-in, gpg chiave pubblica) --------------------
# Si cifra DOPO il restore-test (sul plaintext verificato): così non serve la chiave
# privata sul server e si cifra un dump noto-buono. Plaintext rimosso dopo la verifica.
ARTIFACTS=("${FINTECH_DUMP}" "${METABASE_DUMP}")

if [[ -n "${GPG_RECIPIENT}" ]]; then
  log "4) Encryption at rest: gpg --encrypt --recipient ${GPG_RECIPIENT} (public key)"
  if [[ -z "${GPG_PUBKEY_FILE}" || ! -f "${GPG_PUBKEY_FILE}" ]]; then
    FAIL_REASON="encryption: BACKUP_GPG_PUBKEY_FILE missing or not found"
    log "   FAIL: BACKUP_GPG_RECIPIENT is set but BACKUP_GPG_PUBKEY_FILE is missing or not found (${GPG_PUBKEY_FILE})."
    exit 2
  fi
  # GNUPGHOME temporaneo e isolato: la chiave pubblica NON e' un segreto, nessuna chiave
  # privata coinvolta. gpg pretende permessi 700 sulla home.
  GNUPGHOME="$(mktemp -d)"; export GNUPGHOME; chmod 700 "${GNUPGHOME}"
  GNUPG_TMP="${GNUPGHOME}"   # rimosso da on_exit (trap EXIT in cima)
  gpg --batch --quiet --import "${GPG_PUBKEY_FILE}"
  enc_artifacts=()
  for f in "${ARTIFACTS[@]}"; do
    out="${f}.gpg"
    gpg --batch --yes --trust-model always --recipient "${GPG_RECIPIENT}" \
        --output "${out}" --encrypt "${f}"
    if [[ ! -s "${out}" ]]; then
      FAIL_REASON="encryption: encrypted file not produced"
      log "   FAIL: encryption did not produce ${out}"
      exit 2
    fi
    # Rimozione del plaintext verificato (shred se disponibile, altrimenti rm).
    if command -v shred >/dev/null 2>&1; then shred -u "${f}"; else rm -f "${f}"; fi
    log "   encrypted $(basename "${f}") -> $(basename "${out}") ($(du -h "${out}" | cut -f1))"
    enc_artifacts+=("${out}")
  done
  ARTIFACTS=("${enc_artifacts[@]}")
else
  log "4) Encryption at rest: OFF (BACKUP_GPG_RECIPIENT not set) — plain dumps."
fi

# --- 5) Copia off-site (opt-in, 3a gamba della regola 3-2-1) -----------------
if [[ -n "${OFFSITE_DIR}" ]]; then
  log "5) Off-site: copying the files of this run to ${OFFSITE_DIR}"
  if [[ ! -d "${OFFSITE_DIR}" ]]; then
    FAIL_REASON="off-site: BACKUP_OFFSITE_DIR does not exist"
    log "   FAIL: BACKUP_OFFSITE_DIR is set but the directory does not exist (${OFFSITE_DIR}). Mount it (external disk, NAS or cloud mount)."
    exit 3
  fi
  for f in "${ARTIFACTS[@]}"; do
    cp -p "${f}" "${OFFSITE_DIR}/"
    log "   copied $(basename "${f}") -> ${OFFSITE_DIR}/"
  done
  # Per una destinazione CLOUD (S3/Backblaze/Drive): montare un percorso rclone-mount,
  # oppure sostituire questo cp con `rclone copy` (da configurare sul server).
else
  log "5) Off-site: OFF (BACKUP_OFFSITE_DIR not set) — backup in one place only (3-2-1 incomplete)."
fi

log "=== Backup: OK — dump${GPG_RECIPIENT:+ + encryption}${OFFSITE_DIR:+ + off-site} + retention + restore test passed ==="
exit 0
