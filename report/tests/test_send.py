# Test dell'invio SMTP del riepilogo mensile (report/send.py).
# NESSUNA rete: smtplib.SMTP e' sostituito da un finto client che registra le
# chiamate (monkeypatch). Config SOLO da variabili d'ambiente.

from __future__ import annotations

import smtplib

import pytest

from report.send import (
    ENV_FROM,
    ENV_HOST,
    ENV_PASSWORD,
    ENV_PORT,
    ENV_STARTTLS,
    ENV_TO,
    ENV_USER,
    PORTA_DEFAULT,
    ConfigSMTP,
    componi_messaggio,
    invia_email,
)

HTML_ESEMPIO = "<html><body><p>MARCATORE-HTML-8317</p></body></html>"


@pytest.fixture(autouse=True)
def _italiano(monkeypatch: pytest.MonkeyPatch) -> None:
    """Subject and text follow APP_LANGUAGE; these tests read the Italian ones."""
    monkeypatch.setenv("APP_LANGUAGE", "it")


# ------------------------------------------------------------------- fixture


class _FintoSMTP:
    """Client SMTP finto: registra costruttore e chiamate, nessuna rete."""

    istanze: list["_FintoSMTP"] = []
    errore_invio: Exception | None = None

    def __init__(self, host: str, port: int, timeout: float | None = None) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.starttls_chiamato = False
        self.starttls_context = None
        self.login_args: tuple[str, str] | None = None
        self.messaggi: list = []
        type(self).istanze.append(self)

    def __enter__(self) -> "_FintoSMTP":
        return self

    def __exit__(self, *args) -> bool:
        return False

    def starttls(self, context=None) -> None:
        self.starttls_chiamato = True
        self.starttls_context = context

    def login(self, user: str, password: str) -> None:
        self.login_args = (user, password)

    def send_message(self, msg) -> None:
        if type(self).errore_invio is not None:
            raise type(self).errore_invio
        self.messaggi.append(msg)


@pytest.fixture()
def finto_smtp(monkeypatch: pytest.MonkeyPatch) -> type[_FintoSMTP]:
    """Sostituisce smtplib.SMTP col finto client e azzera il registro."""
    _FintoSMTP.istanze = []
    _FintoSMTP.errore_invio = None
    monkeypatch.setattr(smtplib, "SMTP", _FintoSMTP)
    return _FintoSMTP


@pytest.fixture()
def env_minima(monkeypatch: pytest.MonkeyPatch) -> None:
    """Env minima valida; le variabili opzionali vengono rimosse. Le chiavi REPORT_* restano
    alias deprecati delle NOTIFY_EMAIL_* (core/notify/channels/email.py): qui nessuna nuova."""
    for nuova in ("NOTIFY_EMAIL_SMTP_HOST", "NOTIFY_EMAIL_SMTP_PORT", "NOTIFY_EMAIL_SMTP_USER",
                  "NOTIFY_EMAIL_SMTP_PASSWORD", "NOTIFY_EMAIL_SMTP_STARTTLS",
                  "NOTIFY_EMAIL_FROM", "NOTIFY_EMAIL_TO"):
        monkeypatch.delenv(nuova, raising=False)
    monkeypatch.setenv(ENV_HOST, "smtp.test.locale")
    monkeypatch.setenv(ENV_FROM, "mittente@example.com")
    monkeypatch.setenv(ENV_TO, "destinatario@example.com")
    for chiave in (ENV_PORT, ENV_USER, ENV_PASSWORD, ENV_STARTTLS):
        monkeypatch.delenv(chiave, raising=False)


# ------------------------------------------------------------------ ConfigSMTP


def test_config_da_env_con_default(env_minima) -> None:
    config = ConfigSMTP.da_env()
    assert config.host == "smtp.test.locale"
    assert config.port == PORTA_DEFAULT == 587
    assert config.user is None
    assert config.password is None
    assert config.starttls is True  # default: produzione sicura
    assert config.mittente == "mittente@example.com"
    assert config.destinatario == "destinatario@example.com"


@pytest.mark.parametrize("mancante", [ENV_HOST, ENV_FROM, ENV_TO])
def test_config_variabile_obbligatoria_mancante(
    env_minima, monkeypatch: pytest.MonkeyPatch, mancante: str
) -> None:
    monkeypatch.delenv(mancante, raising=False)
    with pytest.raises(RuntimeError) as err:
        ConfigSMTP.da_env()
    # Il messaggio deve dire QUALE variabile manca (fail pulito, non silenzioso).
    assert mancante in str(err.value)


def test_config_porta_non_numerica(env_minima, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_PORT, "cinquecento")
    with pytest.raises(RuntimeError) as err:
        ConfigSMTP.da_env()
    assert ENV_PORT in str(err.value)


def test_config_starttls_valore_non_riconosciuto(
    env_minima, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_STARTTLS, "boh")
    with pytest.raises(RuntimeError) as err:
        ConfigSMTP.da_env()
    assert ENV_STARTTLS in str(err.value)


@pytest.mark.parametrize("valore,atteso", [
    ("true", True), ("TRUE", True), ("1", True), ("yes", True),
    ("false", False), ("False", False), ("0", False), ("no", False),
])
def test_config_starttls_parsing(
    env_minima, monkeypatch: pytest.MonkeyPatch, valore: str, atteso: bool
) -> None:
    monkeypatch.setenv(ENV_STARTTLS, valore)
    assert ConfigSMTP.da_env().starttls is atteso


# -------------------------------------------------------------- componi_messaggio


def test_messaggio_oggetto_mittente_destinatario(env_minima) -> None:
    msg = componi_messaggio("2026-06", HTML_ESEMPIO, ConfigSMTP.da_env())
    # Oggetto: "<APP_NAME> — riepilogo <mese>" (mese leggibile it-IT).
    assert msg["Subject"] == "Aerarium Saturni — riepilogo giugno 2026"
    assert msg["From"] == "mittente@example.com"
    assert msg["To"] == "destinatario@example.com"


def test_oggetto_e_testo_usano_app_name_configurato(
    env_minima, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_NAME", "Casa Mia")
    msg = componi_messaggio("2026-06", HTML_ESEMPIO, ConfigSMTP.da_env())
    assert msg["Subject"] == "Casa Mia — riepilogo giugno 2026"
    assert "Casa Mia — riepilogo giugno 2026" in msg.get_body(preferencelist=("plain",)).get_content()


def test_messaggio_multipart_html_e_testo(env_minima) -> None:
    msg = componi_messaggio("2026-06", HTML_ESEMPIO, ConfigSMTP.da_env())
    parte_html = msg.get_body(preferencelist=("html",))
    parte_testo = msg.get_body(preferencelist=("plain",))
    assert parte_html is not None and parte_testo is not None
    # L'HTML e' il documento renderizzato, intatto.
    assert "MARCATORE-HTML-8317" in parte_html.get_content()
    # L'alternativa testuale minima cita almeno il mese del riepilogo.
    assert "giugno 2026" in parte_testo.get_content()


# ------------------------------------------------------------------ invia_email


def test_invio_happy_path_con_default(finto_smtp, env_minima) -> None:
    invia_email(HTML_ESEMPIO, "2026-06")
    assert len(finto_smtp.istanze) == 1
    client = finto_smtp.istanze[0]
    assert (client.host, client.port) == ("smtp.test.locale", 587)
    assert client.starttls_chiamato is True          # default: STARTTLS attivo
    assert client.starttls_context is not None       # contesto TLS di default
    assert client.login_args is None                 # niente credenziali → niente login
    assert len(client.messaggi) == 1
    assert client.messaggi[0]["Subject"] == "Aerarium Saturni — riepilogo giugno 2026"


def test_invio_porta_e_starttls_da_env(
    finto_smtp, env_minima, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Configurazione da test locale (es. MailHog): porta 1025, niente STARTTLS.
    monkeypatch.setenv(ENV_PORT, "1025")
    monkeypatch.setenv(ENV_STARTTLS, "false")
    invia_email(HTML_ESEMPIO, "2026-06")
    client = finto_smtp.istanze[0]
    assert client.port == 1025
    assert client.starttls_chiamato is False


def test_invio_login_solo_con_credenziali(
    finto_smtp, env_minima, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_USER, "utente@example.com")
    monkeypatch.setenv(ENV_PASSWORD, "app-password-finta")
    invia_email(HTML_ESEMPIO, "2026-06")
    assert finto_smtp.istanze[0].login_args == (
        "utente@example.com", "app-password-finta",
    )


def test_invio_errore_smtp_propaga(finto_smtp, env_minima) -> None:
    # L'eccezione NON viene inghiottita: il fail-loud lo gestisce il chiamante
    # (report/run.py salva il fallback ed esce con codice != 0).
    finto_smtp.errore_invio = smtplib.SMTPException("boom")
    with pytest.raises(smtplib.SMTPException):
        invia_email(HTML_ESEMPIO, "2026-06")


def test_invio_config_mancante_niente_rete(
    finto_smtp, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Senza config obbligatoria: RuntimeError PRIMA di aprire qualunque socket.
    for chiave in (ENV_HOST, ENV_FROM, ENV_TO):
        monkeypatch.delenv(chiave, raising=False)
    with pytest.raises(RuntimeError):
        invia_email(HTML_ESEMPIO, "2026-06")
    assert finto_smtp.istanze == []


# ------------------------------------------------ invia_messaggio_semplice (deprecata)


def test_send_wrapper_backward_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    # la vecchia funzione resta, ma passa dal router delle notifiche (core.notify)
    import core.notify as notify_mod
    from report.send import invia_messaggio_semplice

    inviati = []
    monkeypatch.setattr(notify_mod, "notify", lambda msg: inviati.append(msg) or ["email"])
    invia_messaggio_semplice("oggetto di prova", "testo di prova")
    assert len(inviati) == 1
    assert (inviati[0].title, inviati[0].text) == ("oggetto di prova", "testo di prova")


def test_oggetto_in_inglese(env_minima, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_LANGUAGE", "en")
    msg = componi_messaggio("2026-06", HTML_ESEMPIO, ConfigSMTP.da_env())
    assert msg["Subject"] == "Aerarium Saturni — summary June 2026"
    assert "June 2026" in msg.get_body(preferencelist=("plain",)).get_content()
