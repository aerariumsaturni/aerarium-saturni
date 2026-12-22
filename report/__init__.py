# Package report: riepilogo mensile via email.
# Stadio 2 (interfaccia LLM astratta) e stadio 3 (rendering email HTML).
# Contratto dati in ingresso: il fact-pack versione 1 (analytics/monthly_report.py).

from pathlib import Path

from core.i18n import register_catalog_dir

# Testi del report che passano da i18n: oggetto, blocchi incidenti e fonti manuali.
register_catalog_dir(Path(__file__).resolve().parent / "locales")
