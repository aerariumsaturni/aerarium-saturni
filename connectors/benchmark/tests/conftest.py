"""Fixture per i test del connettore benchmark (endpoint MSCI).

I test NON toccano mai la rete: il transport è un callable finto. I payload sono
costruiti con la STESSA struttura della risposta di
`getLevelDataForGraph`:

    {"msci_index_code": "892400", "index_variant_type": "NETR",
     "ISO_currency_symbol": "EUR",
     "indexes": {"INDEX_LEVELS": [{"level_eod": 525.0806, "calc_date": 20260925}, ...]}}

(nessun dato MSCI è salvato nel repo: i payload qui sono sintetici con la stessa forma.)
"""

from __future__ import annotations

import json


def make_msci_json(
    levels: list[tuple[int, float]] | None = None,
    *,
    code: str | None = "892400",
    variant: str | None = "NETR",
    currency: str | None = "EUR",
    **extra,
) -> str:
    """Payload MSCI sintetico: `levels` = [(calc_date AAAAMMGG, level_eod), ...].

    code/variant/currency = metadati di testa (None -> chiave ASSENTE).
    `extra` aggiunge chiavi accanto a INDEX_LEVELS (tollerate dal parser).
    """
    levels = levels or []
    indexes = {
        "INDEX_LEVELS": [
            {"level_eod": lvl, "calc_date": d} for d, lvl in levels
        ],
        **extra,
    }
    head: dict = {}
    if code is not None:
        head["msci_index_code"] = code
    if variant is not None:
        head["index_variant_type"] = variant
    if currency is not None:
        head["ISO_currency_symbol"] = currency
    return json.dumps({**head, "indexes": indexes})
