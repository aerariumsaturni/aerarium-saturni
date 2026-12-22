# Stadio 3-bis del riepilogo mensile: invio dell'email via SMTP (smtplib).
#
# Il codice SMTP vive nel canale email delle notifiche (core/notify/channels/email.py):
# qui restano la composizione del messaggio del report e l'API storica del modulo.
# Configurazione SOLO da variabili d'ambiente (nessun segreto nel codice;
# in produzione arrivano da .env, git-ignored). Nomi nuovi NOTIFY_EMAIL_SMTP_* /
# NOTIFY_EMAIL_FROM / NOTIFY_EMAIL_TO; quelli qui sotto restano alias deprecati:
#   REPORT_SMTP_HOST       host SMTP (obbligatoria; es. smtp.gmail.com)
#   REPORT_SMTP_PORT       porta (default 587, submission STARTTLS)
#   REPORT_SMTP_USER       utente per il login (opzionale: MailHog non lo vuole)
#   REPORT_SMTP_PASSWORD   password/app-password (opzionale, come sopra)
#   REPORT_SMTP_STARTTLS   true (default, produzione) | false (SOLO test locali)
#   REPORT_EMAIL_FROM      mittente (obbligatoria)
#   REPORT_EMAIL_TO        destinatario (obbligatoria)
#
# Il login avviene SOLO se user e password sono entrambi presenti (i server di
# test come MailHog non hanno autenticazione). Qualunque errore SMTP PROPAGA:
# il fail-loud sul recapito (fallback su disco + exit code != 0) e' compito
# del chiamante, report/run.py.

from __future__ import annotations

import logging
from dataclasses import dataclass
from email.message import EmailMessage

from core import settings
from core.i18n import t
from core.notify.channels.email import SmtpConfig, deliver

# Riuso del formato mese leggibile del template ("2026-06" -> "giugno 2026" o "June 2026"):
# stesso pacchetto, stessa lingua dell'email.
from report.render import _mese

log = logging.getLogger(__name__)

# Nomi STORICI delle variabili d'ambiente (alias deprecati, riusati dai test).
ENV_HOST = "REPORT_SMTP_HOST"
ENV_PORT = "REPORT_SMTP_PORT"
ENV_USER = "REPORT_SMTP_USER"
ENV_PASSWORD = "REPORT_SMTP_PASSWORD"
ENV_STARTTLS = "REPORT_SMTP_STARTTLS"
ENV_FROM = "REPORT_EMAIL_FROM"
ENV_TO = "REPORT_EMAIL_TO"

# Porta di default: 587 = message submission con STARTTLS (Gmail compresa).
PORTA_DEFAULT = 587


@dataclass(frozen=True)
class ConfigSMTP:
    """Configurazione dell'invio, letta e validata una volta sola."""

    host: str
    port: int
    user: str | None
    password: str | None
    starttls: bool
    mittente: str
    destinatario: str

    @classmethod
    def da_env(cls) -> "ConfigSMTP":
        # Errori (RuntimeError) con il nome della chiave mancante o non valida, mai il valore.
        c = SmtpConfig.from_settings()
        return cls(host=c.host, port=c.port, user=c.user, password=c.password,
                   starttls=c.starttls, mittente=c.sender, destinatario=c.recipient)


def _testo_alternativo(mese: str) -> str:
    """Alternativa text/plain minima (client senza HTML): rimanda ai numeri
    dell'HTML, che restano l'unica rappresentazione renderizzata dal fact-pack."""
    return f"{_oggetto(mese)}\n\n{t('report.send.alt_text')}\n"


def _oggetto(mese: str) -> str:
    lang = settings.get("APP_LANGUAGE")
    return t("report.page_title", lang, name=settings.get("APP_NAME"), month=_mese(mese, lang))


def componi_messaggio(mese: str, html: str, config: ConfigSMTP) -> EmailMessage:
    """Costruisce il messaggio multipart/alternative (testo minimo + HTML)."""
    msg = EmailMessage()
    msg["Subject"] = _oggetto(mese)
    msg["From"] = config.mittente
    msg["To"] = config.destinatario
    msg.set_content(_testo_alternativo(mese))
    msg.add_alternative(html, subtype="html")
    return msg


def invia_messaggio_semplice(oggetto: str, testo: str, config: ConfigSMTP | None = None) -> None:
    """DEPRECATA: usare `core.notify.notify(Message(...))` con il tipo d'avviso giusto.
    Resta per compatibilita': passa dal router delle notifiche (tipo `source_broken`,
    canali scelti dall'utente). Con `config` esplicita invia per email come prima.
    Errori: PROPAGANO (fail-loud; `DeliveryError` e' un RuntimeError)."""
    log.warning("report.send.invia_messaggio_semplice e' deprecata: usare core.notify.notify")
    if config is not None:
        msg = EmailMessage()
        msg["Subject"] = oggetto
        msg["From"] = config.mittente
        msg["To"] = config.destinatario
        msg.set_content(testo)
        _spedisci(msg, config)
        return
    from core import notify as notify_mod

    notify_mod.notify(notify_mod.Message(type="source_broken", title=oggetto, text=testo))


def invia_email(html: str, mese: str, config: ConfigSMTP | None = None) -> None:
    """Invia il riepilogo del mese via SMTP. Errori: PROPAGANO (fail-loud a
    carico del chiamante). La config viene letta da env se non fornita."""
    config = config or ConfigSMTP.da_env()
    msg = componi_messaggio(mese, html, config)
    _spedisci(msg, config)


def _spedisci(msg: EmailMessage, config: ConfigSMTP) -> None:
    """Consegna vera e propria: delega al canale email (unico punto che parla con l'SMTP)."""
    deliver(msg, SmtpConfig(host=config.host, port=config.port, user=config.user,
                            password=config.password, starttls=config.starttls,
                            sender=config.mittente, recipient=config.destinatario))
