"""Manutenzione dei consensi Enable Banking: vedere le scadenze e rinnovarli senza fare danni.

Perché esiste: rinnovare i consensi ogni pochi mesi deve essere semplice, senza dover
cancellare, fare backup, ecc.:

`link.py` è il bootstrap originale e ha due spigoli, pericolosi sulla manutenzione ricorrente:
  1. `session` **sovrascrive** `account_uids` → rifare il link di UNA banca cancella i conti
     dell'altra dalla sessione (i conti si recuperavano solo da un backup);
  2. non dice nulla su quando scadono i consensi: te ne accorgi quando l'ingest salta un conto.

Qui il rinnovo è: `stato` (cosa scade e quando) → `rinnova` (apre la SCA) → `completa` (fonde).
Il merge è additivo, il file di sessione viene salvato con backup automatico e permessi 600.

  docker compose run --rm cli enablebanking consenso stato
  docker compose run --rm cli enablebanking consenso rinnova --banca "Revolut" --paese IT
  docker compose run --rm cli enablebanking consenso completa --banca "Revolut" --paese IT "<code-o-url>"

Privacy: session_id, uid dei conti e chiavi non vengono MAI stampati (test-canarino in
`tests/test_consenso.py`). Il file di stato resta in `secrets/` (git-ignored).

Formato del file: si continua a scrivere `account_uids` al livello superiore (è ciò che legge
`run.py`: unione di tutti i conti) e si aggiunge `banche` con un record per banca. Il vecchio
formato «legacy» (chiavi `_<banca>_valid_until`) resta leggibile: si migra da sé al primo rinnovo.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core import filelock
from core.i18n import register_catalog_dir, t

from .uscita import parse_data as _parse_data
from .uscita import uids_attivi, uids_scaduti_in_uscita  # noqa: F401  (uids_attivi: riesportata per i test)

# I testi per l'utente vivono nel catalogo del connettore (en + it), non qui.
register_catalog_dir(Path(__file__).resolve().parent / "locales")

STATE_FILE = Path("secrets/eb_session.json")
SOGLIA_GIORNI_DEFAULT = 21
# 90 days: the PSD2 limit for strong re-authentication.
# Asking some banks for 180 days makes them answer the redirect with `error=invalid_request`
# (no code). Do not raise this default without testing against the bank.
DURATA_GIORNI_DEFAULT = 90
# Duration per bank: PayPal accepts 180 days (tried: a 180-day request was
# accepted). A bank not listed here stays at the 90-day default.
DURATA_GIORNI_PER_BANCA: dict[str, int] = {"PayPal": 180}


def durata_giorni(banca: str) -> int:
    """Giorni di consenso da chiedere per `banca` (ripiego: DURATA_GIORNI_DEFAULT)."""
    return DURATA_GIORNI_PER_BANCA.get(banca, DURATA_GIORNI_DEFAULT)

# Stati HTTP che dichiarano un conto DEFINITIVAMENTE non più accessibile. Tutto il
# resto (429, 5xx, errori di rete) è incerto: in caso di dubbio il conto si TIENE,
# perché rimuoverne uno buono è molto peggio che tenerne uno morto (verrebbe solo
# saltato dall'ingestione, che ha l'isolamento per-conto).
STATI_UID_MORTO = (401, 403, 404)


@dataclass
class Consenso:
    banca: str
    paese: str | None
    valid_until: dt.datetime | None
    n_conti: int | None
    n_in_uscita: int = 0
    in_uscita_fino: dt.datetime | None = None

    def scaduto(self, oggi: dt.datetime) -> bool:
        return self.valid_until is not None and self.valid_until < oggi

    def in_scadenza(self, oggi: dt.datetime, soglia: int = SOGLIA_GIORNI_DEFAULT) -> bool:
        g = giorni_rimanenti(self, oggi)
        return g is not None and g <= soglia


def giorni_rimanenti(c: Consenso, oggi: dt.datetime) -> int | None:
    """Giorni interi che mancano alla scadenza (negativi se già scaduto)."""
    if c.valid_until is None:
        return None
    return (c.valid_until - oggi).days


def carica(path: Path | str = STATE_FILE) -> dict:
    path = Path(path)
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _nome_leggibile(slug: str, stato: dict) -> str:
    """`_revolut_valid_until` -> «Revolut»; usa il nome vero dell'ASPSP se combacia."""
    aspsp = stato.get("aspsp") or {}
    nome_aspsp = aspsp.get("name") if isinstance(aspsp, dict) else None
    if nome_aspsp and re.sub(r"[^a-z]", "", nome_aspsp.lower()) == slug:
        return nome_aspsp
    return slug.capitalize()


def consensi(stato: dict) -> list[Consenso]:
    """Elenco dei consensi noti, dal formato nuovo (`banche`) o ricostruiti dal legacy."""
    elenco: list[Consenso] = []
    banche = stato.get("banche")
    if isinstance(banche, dict):
        for nome, rec in banche.items():
            if not isinstance(rec, dict):
                continue
            uscita = rec.get("in_uscita") if isinstance(rec.get("in_uscita"), dict) else {}
            elenco.append(
                Consenso(
                    banca=nome,
                    paese=rec.get("paese"),
                    valid_until=_parse_data(rec.get("valid_until")),
                    n_conti=len(rec.get("account_uids") or []) or None,
                    n_in_uscita=len(uscita.get("account_uids") or []),
                    in_uscita_fino=_parse_data(uscita.get("valid_until")),
                )
            )
    noti = {c.banca for c in elenco}

    # legacy: chiavi `_<slug>_valid_until` + la coppia aspsp/valid_until di primo livello
    for chiave, valore in stato.items():
        m = re.fullmatch(r"_([a-z0-9]+)_valid_until", str(chiave))
        if not m:
            continue
        nome = _nome_leggibile(m.group(1), stato)
        if nome in noti:
            continue
        elenco.append(Consenso(banca=nome, paese=None, valid_until=_parse_data(valore), n_conti=None))
        noti.add(nome)

    aspsp = stato.get("aspsp")
    if isinstance(aspsp, dict) and aspsp.get("name") and aspsp["name"] not in noti:
        elenco.append(
            Consenso(
                banca=aspsp["name"],
                paese=aspsp.get("country"),
                valid_until=_parse_data(stato.get("valid_until")),
                n_conti=None,
            )
        )
    return elenco


def unisci_sessione(
    stato: dict,
    *,
    banca: str,
    paese: str | None,
    session_id: str,
    uids: list[str],
    valid_until: str | None,
    oggi: dt.datetime,
) -> dict:
    """Nuovo stato con la sessione della banca aggiornata. **Additivo**: i conti delle altre
    banche restano (è la differenza con `link.py session`, che li sovrascriveva)."""
    nuovo = json.loads(json.dumps(stato))  # copia profonda: mai mutare l'originale
    banche = dict(nuovo.get("banche") or {})
    rec = {
        "paese": paese,
        "session_id": session_id,
        "account_uids": list(uids),
        "valid_until": valid_until,
        "aggiornato": oggi.replace(microsecond=0).isoformat(),
    }
    uscita = _in_uscita_dopo_rinnovo(banche.get(banca), uids)
    if uscita:
        rec["in_uscita"] = uscita
    banche[banca] = rec
    nuovo["banche"] = banche

    # `account_uids` di primo livello = unione (è ciò che legge run.py), ordine stabile
    unione: list[str] = []
    for u in list(nuovo.get("account_uids") or []) + list(uids):
        if u and u not in unione:
            unione.append(u)
    nuovo["account_uids"] = unione
    return nuovo


def _in_uscita_dopo_rinnovo(vecchio: Any, uids_nuovi: list[str]) -> dict | None:
    """Gli uid del consenso che si sta sostituendo, con la sua scadenza.

    Rinnovando PRIMA della scadenza (anche a pochi giorni dal termine) i vecchi uid
    rispondono ancora 200 e la sonda li tiene nel file, ma l'ingestione non li chiama più
    (`uids_attivi`). Con la scadenza se ne vanno da soli (`scarta_uscite_scadute`). Un'uscita precedente
    non ancora scaduta si fonde, con la scadenza più lontana delle due. Without a known expiry the
    ids stay tied to their bank all the same, with `valid_until` None: only a probe removes them.
    """
    if not isinstance(vecchio, dict):
        return None
    nuovi = set(uids_nuovi)
    candidati = [(u, vecchio.get("valid_until")) for u in vecchio.get("account_uids") or []]
    prec = vecchio.get("in_uscita")
    if isinstance(prec, dict):
        candidati += [(u, prec.get("valid_until")) for u in prec.get("account_uids") or []]
    uscenti: list[str] = []
    scadenze: list[Any] = []
    for u, scad in candidati:
        if u and u not in nuovi and u not in uscenti:
            uscenti.append(u)
            scadenze.append(scad)
    if not uscenti:
        return None
    note = all(_parse_data(s) is not None for s in scadenze)
    return {"account_uids": uscenti, "valid_until": max(scadenze, key=_parse_data) if note else None}


def scarta_uscite_scadute(stato: dict, oggi: dt.datetime,
                          banca: str | None = None) -> tuple[dict, list[str]]:
    """Nuovo stato senza gli uid in uscita scaduti (nessuna chiamata: la data basta). With
    `banca`, only those of that bank."""
    nuovo = json.loads(json.dumps(stato))
    scaduti = uids_scaduti_in_uscita(nuovo, oggi, banca)
    if not scaduti:
        return nuovo, []
    rimossi = [u for u in nuovo.get("account_uids") or [] if u in scaduti]
    nuovo["account_uids"] = [u for u in nuovo.get("account_uids") or [] if u not in scaduti]
    for nome, rec in nuovo.get("banche", {}).items():
        if banca is not None and nome != banca:
            continue
        uscita = rec.get("in_uscita") if isinstance(rec, dict) else None
        if isinstance(uscita, dict) and set(uscita.get("account_uids") or []) <= scaduti:
            del rec["in_uscita"]
    return nuovo, rimossi


def _togli_uids(stato: dict, togliere: set[str]) -> None:
    """Toglie gli uid da `account_uids`, dai record delle banche e dalle loro uscite (in place)."""
    if not togliere:
        return
    stato["account_uids"] = [u for u in stato.get("account_uids") or [] if u not in togliere]
    for rec in stato.get("banche", {}).values():
        if not isinstance(rec, dict):
            continue
        if rec.get("account_uids"):
            rec["account_uids"] = [u for u in rec["account_uids"] if u not in togliere]
        uscita = rec.get("in_uscita")
        if isinstance(uscita, dict):
            uscita["account_uids"] = [u for u in uscita.get("account_uids") or [] if u not in togliere]
            if not uscita["account_uids"]:
                del rec["in_uscita"]


def pota_uids_non_validi(uids: list[str], sonda) -> tuple[list[str], list[str]]:
    """Separa i conti ancora accessibili da quelli definitivamente morti.

    Serve dopo il rinnovo di UNA banca: l'ASPSP emette uid NUOVI per i suoi conti e
    i vecchi diventano 401. Il merge additivo (giusto TRA banche diverse) altrimenti
    li accumula: dopo qualche rinnovo restano uid vecchi, in parte già morti.
    `sonda(uid)` ritorna lo stato HTTP (o None se la chiamata non è riuscita).
    """
    tenuti, rimossi = [], []
    for uid in uids:
        (rimossi if sonda(uid) in STATI_UID_MORTO else tenuti).append(uid)
    return tenuti, rimossi


def uids_da_sondare(stato: dict, banca: str) -> list[str]:
    """uid preesistenti attribuibili a `banca` (candidati alla potatura dopo il suo rinnovo).

    - con un record `banche[banca]`: i suoi uid, compresi quelli già in uscita;
    - senza (formato legacy, o banca mai rinnovata con questo modulo): gli uid di primo livello
      NON attribuiti ad altre banche in `banche` (nel legacy puro = tutti, come prima).
    """
    banche = stato.get("banche") if isinstance(stato.get("banche"), dict) else {}
    rec = banche.get(banca)
    if isinstance(rec, dict):
        uscita = rec.get("in_uscita") if isinstance(rec.get("in_uscita"), dict) else {}
        return [u for u in list(rec.get("account_uids") or []) + list(uscita.get("account_uids") or []) if u]
    from . import banks

    return banks.unassigned(stato)


LOCK_TIMEOUT_SECONDS = 10.0


def blocca(path: Path | str):
    """Lock for "read, change, write" on the session file: the settings page and the terminal
    may both renew. Readers need no lock, the write is atomic. `TimeoutError` if it is busy."""
    return filelock.exclusive(Path(path).with_suffix(".lock"), LOCK_TIMEOUT_SECONDS)


def scrivi(path: Path | str, stato: dict) -> None:
    """Atomic write (temporary file, then rename), readable by the owner only."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".eb-", suffix=".tmp")   # mode 600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(stato, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def errori_del_file():
    """Turns a session file that cannot be read, locked or written into a `ConsentError`."""
    from . import consent

    try:
        yield
    except (OSError, json.JSONDecodeError):
        raise consent.ConsentError("service", "SESSION_FILE") from None


def _leggi(path: Path | str) -> dict:
    with errori_del_file():
        return carica(path)


def salva_con_backup(path: Path | str, stato: dict, *, oggi: dt.datetime) -> Path | None:
    """Scrive lo stato dopo aver copiato il precedente in `<nome>.<timestamp>.bak.json` (mai
    sopra un backup esistente). Scrittura atomica e permessi 600."""
    path = Path(path)
    backup = None
    if path.exists():
        timbro, n = oggi.strftime("%Y%m%d-%H%M%S"), 1
        backup = path.with_suffix(f".{timbro}.bak.json")
        while backup.exists():
            n += 1
            backup = path.with_suffix(f".{timbro}-{n}.bak.json")
        shutil.copy2(path, backup)
        os.chmod(backup, 0o600)
    scrivi(path, stato)
    return backup


# --- chiamate a Enable Banking (isolate: i test le sostituiscono) ----------

def _avvia_auth(banca: str, paese: str, giorni: int) -> dict:
    from . import consent

    esito = consent.start(banca, paese, consent.redirect_url(), str(uuid.uuid4()), giorni)
    return {"url": esito.url, "valid_until": esito.valid_until}


def _sonda_uid(uid: str) -> int | None:
    """Stato HTTP di un conto (sola lettura). None se la chiamata non riesce."""
    from . import consent

    return consent.probe_account(uid)


def _crea_sessione(code_or_url: str) -> dict:
    from . import consent

    return consent.create_session(code_or_url)


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


def _connect():
    """The database that logs the bank accesses. Without it no bank is called."""
    from . import consent, quota

    _load_dotenv()
    try:
        return quota.connect()
    except Exception:  # noqa: BLE001 - down, or not configured
        raise consent.ConsentError("service", "NOT_RECORDED") from None


def registra_accessi(stato: dict, uids: list[str], oggi: dt.datetime) -> None:
    """One `manual` access for each bank that owns one of `uids`, before calling any of them."""
    from . import banks, consent

    nomi, slugs = banks.bank_of(stato), banks.slugs(stato)
    with contextlib.closing(_connect()) as conn:
        for banca in dict.fromkeys(slugs[nomi[u]] if u in nomi else banks.UNASSIGNED for u in uids):
            consent.record_access(conn, banca, "manual", oggi)


# --- CLI ------------------------------------------------------------------

# Ogni comando suggerito passa dal servizio `cli` di Compose: uguale su Windows, macOS e Linux.
COMMAND_PREFIX = "docker compose run --rm cli enablebanking"


def _comando(modulo: str, argomenti: str) -> str:
    return f"{COMMAND_PREFIX} {modulo} {argomenti}".rstrip()


def _riga_stato(c: Consenso, oggi: dt.datetime, soglia: int) -> str:
    if c.valid_until is None:
        return f"  {c.banca:<14} {t('enablebanking.consenso.row.unknown_expiry')}"
    g = giorni_rimanenti(c, oggi)
    if c.scaduto(oggi):
        segno = t("enablebanking.consenso.row.expired")
    elif c.in_scadenza(oggi, soglia):
        segno = t("enablebanking.consenso.row.expiring" + ("_one" if g == 1 else ""), days=g)
    else:
        segno = t("enablebanking.consenso.row.ok" + ("_one" if g == 1 else ""), days=g)
    if c.n_conti:
        conti = t("enablebanking.consenso.row.accounts" + ("_one" if c.n_conti == 1 else ""),
                  count=c.n_conti)
    else:
        conti = t("enablebanking.consenso.row.accounts_unknown")
    if c.n_in_uscita and c.in_uscita_fino is not None:
        conti += t("enablebanking.consenso.row.old_accounts", count=c.n_in_uscita,
                   date=c.in_uscita_fino.date())
    return f"  {c.banca:<14} {c.valid_until.date()}  {segno:<26} ({conti})"


def _cmd_stato(args, oggi: dt.datetime) -> int:
    elenco = consensi(_leggi(args.file))
    if not elenco:
        print(t("enablebanking.consenso.stato.none"))
        return 0
    print(t("enablebanking.consenso.stato.header", today=oggi.date(), days=args.giorni))
    for c in sorted(elenco, key=lambda c: (c.valid_until is None, c.valid_until or oggi)):
        print(_riga_stato(c, oggi, args.giorni))
    critici = [c for c in elenco if c.scaduto(oggi) or c.in_scadenza(oggi, args.giorni)]
    if critici:
        nomi = ", ".join(c.banca for c in critici)
        print("\n" + t("enablebanking.consenso.stato.renew", banks=nomi))
        print("  " + _comando("consenso", f'rinnova --banca "{critici[0].banca}"'))
        return 1
    return 0


def _cmd_avvisa(args, oggi: dt.datetime) -> int:
    """Per il timer settimanale: silenzioso se va tutto bene, avviso se qualcosa scade.
    Passa dal router delle notifiche (tipo `consent_expiring`, canali scelti nel .env)."""
    elenco = consensi(_leggi(args.file))
    critici = [c for c in elenco if c.scaduto(oggi) or c.in_scadenza(oggi, args.giorni)]
    if not critici:
        return 0
    righe = [_riga_stato(c, oggi, args.giorni) for c in critici]
    segnaposto = t("enablebanking.consenso.placeholder.bank")
    corpo = t(
        "enablebanking.consenso.avvisa.body", rows="\n".join(righe),
        command=_comando("consenso", f'rinnova --banca "{segnaposto}"'),
    )
    if args.solo_stampa:
        print(corpo)
        return 1
    from core import notify as notify_mod

    notify_mod.notify(notify_mod.Message(
        type="consent_expiring", title=t("enablebanking.consenso.avvisa.title", count=len(critici)), text=corpo))
    print(t("enablebanking.consenso.avvisa.sent", banks=", ".join(c.banca for c in critici)))
    return 1


def _cmd_pulisci(args, oggi: dt.datetime) -> int:
    """Sonda TUTTI i conti in sessione e toglie quelli definitivamente morti.
    Serve quando il file è già in uno stato sporco (es. un rinnovo fatto prima che
    `completa` potasse da sé). Fa il backup come ogni scrittura."""
    stato, scaduti = scarta_uscite_scadute(_leggi(args.file), oggi)
    if scaduti:
        print(t("enablebanking.consenso.pulisci.expired_leaving", count=len(scaduti)))
    uids = list(stato.get("account_uids") or [])
    if not uids and not scaduti:
        print(t("enablebanking.consenso.pulisci.none"))
        return 0
    if uids:
        registra_accessi(stato, uids, oggi)
    tenuti, rimossi = pota_uids_non_validi(uids, _sonda_uid)
    print(t("enablebanking.consenso.pulisci.probed", probed=len(uids), valid=len(tenuti),
            invalid=len(rimossi)))
    if not rimossi and not scaduti:
        return 0
    if args.dry_run:
        print(t("enablebanking.consenso.pulisci.dry_run"))
        return 0
    with errori_del_file(), blocca(args.file):
        stato, _ = scarta_uscite_scadute(carica(args.file), oggi)   # a renewal may have finished
        _togli_uids(stato, set(rimossi))
        backup = salva_con_backup(args.file, stato, oggi=oggi)
    print(t("enablebanking.consenso.pulisci.removed", count=len(rimossi) + len(scaduti), backup=backup))
    return 0


def _paese(args) -> str:
    """`--paese`, else the country the bank was connected with, else IT."""
    from . import banks

    if args.paese:
        return args.paese
    try:
        return banks.country_of(carica(args.file), args.banca) or "IT"
    except (OSError, ValueError):
        return "IT"


def _cmd_rinnova(args, oggi: dt.datetime) -> int:
    args.paese = _paese(args)
    if args.giorni_durata is None:       # il flag esplicito vince sulla durata per banca
        args.giorni_durata = durata_giorni(args.banca)
    esito = _avvia_auth(args.banca, args.paese, args.giorni_durata)
    placeholder = t("enablebanking.consenso.placeholder.url_or_code")
    print(t("enablebanking.consenso.rinnova.title", bank=args.banca, country=args.paese,
            days=args.giorni_durata))
    print(t("enablebanking.consenso.rinnova.requested", until=esito.get("valid_until")))
    print(t("enablebanking.consenso.rinnova.step1"))
    print(esito["url"])
    print(t("enablebanking.consenso.rinnova.step2"))
    print("   " + _comando("consenso", f'completa --banca "{args.banca}" --paese {args.paese} "{placeholder}"') + "\n")
    print(t("enablebanking.consenso.rinnova.untouched"))
    return 0


def _cmd_completa(args, oggi: dt.datetime) -> int:
    from . import consent

    if not consent.extract_code(args.codice):
        raise RuntimeError(t("enablebanking.consenso.error.no_code"))
    try:
        with contextlib.closing(_connect()) as conn:
            esito = consent.complete(args.codice, args.banca, _paese(args), args.file, conn, oggi,
                                     prune=not args.no_pulizia, whole_file=True, create=_crea_sessione, probe=_sonda_uid)
    except consent.ConsentError as exc:
        if exc.code != "no_accounts":
            raise
        print(t("enablebanking.consenso.completa.no_accounts"))
        return 2
    print(t("enablebanking.consenso.completa.renewed", bank=esito.bank, count=esito.accounts))
    scadenza = esito.valid_until or t("enablebanking.consenso.completa.undeclared")
    print(t("enablebanking.consenso.completa.expiry", until=scadenza))
    print(t("enablebanking.consenso.completa.totals", before=esito.before, after=esito.after))
    if esito.removed > esito.expired:
        print(t("enablebanking.consenso.completa.removed_invalid", count=esito.removed - esito.expired))
    if esito.expired:
        print(t("enablebanking.consenso.completa.removed_expired", count=esito.expired))
    if esito.leaving and esito.leaving_until:
        print(t("enablebanking.consenso.completa.leaving", count=esito.leaving,
                bank=esito.bank, date=str(esito.leaving_until)[:10]))
    if esito.backup:
        print(t("enablebanking.consenso.completa.backup", backup=esito.backup))
    print(t("enablebanking.consenso.completa.verify", command=_comando("link", "fetch")))
    return 0


def main(argv: list[str] | None = None, *, oggi: dt.datetime | None = None) -> int:
    oggi = oggi or dt.datetime.now(dt.timezone.utc)
    p = argparse.ArgumentParser(
        prog="python -m connectors.enablebanking.consenso",
        description=t("enablebanking.consenso.cli.description"),
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def _con_file(parser):
        # --file vive SOLO nei sottocomandi: duplicarlo anche nel parser padre lo faceva
        # tornare None quando non veniva passato (c'e' un test di regressione).
        parser.add_argument("--file", default=str(STATE_FILE),
                            help=t("enablebanking.consenso.cli.file"))
        return parser

    s = _con_file(sub.add_parser("stato", help=t("enablebanking.consenso.cli.stato")))
    s.add_argument("--giorni", type=int, default=SOGLIA_GIORNI_DEFAULT)

    a = _con_file(sub.add_parser("avvisa", help=t("enablebanking.consenso.cli.avvisa")))
    a.add_argument("--giorni", type=int, default=SOGLIA_GIORNI_DEFAULT)
    a.add_argument("--solo-stampa", action="store_true", dest="solo_stampa",
                   help=t("enablebanking.consenso.cli.solo_stampa"))

    pl = _con_file(sub.add_parser("pulisci", help=t("enablebanking.consenso.cli.pulisci")))
    pl.add_argument("--dry-run", action="store_true", dest="dry_run",
                    help=t("enablebanking.consenso.cli.dry_run"))

    r = _con_file(sub.add_parser("rinnova", help=t("enablebanking.consenso.cli.rinnova")))
    r.add_argument("--banca", required=True)
    r.add_argument("--paese", default=None)
    r.add_argument("--giorni-durata", type=int, default=None, dest="giorni_durata",
                   help=t("enablebanking.consenso.cli.giorni_durata"))

    c = _con_file(sub.add_parser("completa", help=t("enablebanking.consenso.cli.completa")))
    c.add_argument("codice", help=t("enablebanking.consenso.cli.codice"))
    c.add_argument("--banca", required=True)
    c.add_argument("--paese", default=None)
    c.add_argument("--no-pulizia", action="store_true", dest="no_pulizia",
                   help=t("enablebanking.consenso.cli.no_pulizia"))

    args = p.parse_args(argv)
    args.file = Path(args.file)

    # Gli errori dell'API EB sono previsti (codice sbagliato/scaduto, ASPSP giù): si
    # riportano in una riga leggibile, non con un traceback addosso all'utente.
    from . import consent

    try:
        return _esegui(args, oggi)
    except consent.ConsentError as exc:
        print(t("enablebanking.consenso.error.prefix", error=consent.describe(exc)))
        if exc.detail == "WRONG_AUTHORIZATION_CODE":
            print(t("enablebanking.consenso.error.wrong_code"))
        return 2
    except RuntimeError as exc:
        print(t("enablebanking.consenso.error.prefix", error=exc))
        if "WRONG_AUTHORIZATION_CODE" in str(exc):
            print(t("enablebanking.consenso.error.wrong_code"))
        return 2


def _esegui(args, oggi: dt.datetime) -> int:
    if args.cmd == "stato":
        return _cmd_stato(args, oggi)
    if args.cmd == "pulisci":
        return _cmd_pulisci(args, oggi)
    if args.cmd == "avvisa":
        return _cmd_avvisa(args, oggi)
    if args.cmd == "rinnova":
        return _cmd_rinnova(args, oggi)
    return _cmd_completa(args, oggi)


if __name__ == "__main__":
    raise SystemExit(main())
