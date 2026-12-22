"""Fixture XML SINTETICHE per i test del connettore FX BCE.

NB: NESSUN dato reale. Tassi inventati ma plausibili, costruiti per esercitare:
- parsing agnostico agli apici (singoli come il feed daily, doppi come gli storici);
- multi-giornata con un BUCO (venerdì -> lunedì, niente sabato/domenica) per testare
  il fallback "tasso più recente <= data";
- filtro valute (USD/CHF presenti; una valuta extra ignorata se non richiesta);
- EUR aggiunto a 1.0 dal connettore (non presente nel feed).
"""

from __future__ import annotations

import pytest


# --- Feed "daily" sintetico: una sola giornata, apici SINGOLI (come eurofxref-daily) -
ECB_DAILY_XML_SINGLE_QUOTES = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <gesmes:subject>Reference rates</gesmes:subject>
  <gesmes:Sender><gesmes:name>European Central Bank</gesmes:name></gesmes:Sender>
  <Cube>
    <Cube time='2026-06-26'>
      <Cube currency='USD' rate='1.1401'/>
      <Cube currency='CHF' rate='0.9218'/>
      <Cube currency='JPY' rate='184.3'/>
      <Cube currency='MXN' rate='19.9695'/>
      <Cube currency='GBP' rate='0.86253'/>
    </Cube>
  </Cube>
</gesmes:Envelope>
"""


# --- Feed "storico" sintetico: più giornate con un BUCO weekend, apici DOPPI ---------
# Giornate presenti: ven 2026-06-19, lun 2026-06-22, mar 2026-06-23.
# Manca sab 2026-06-20 e dom 2026-06-21: il lookup di una transazione del 2026-06-20
# deve ricadere sul tasso di venerdì 2026-06-19 (fallback al più recente <= data).
ECB_HIST_XML_DOUBLE_QUOTES = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <gesmes:subject>Reference rates</gesmes:subject>
  <gesmes:Sender><gesmes:name>European Central Bank</gesmes:name></gesmes:Sender>
  <Cube>
    <Cube time="2026-06-23">
      <Cube currency="USD" rate="1.1340"/>
      <Cube currency="CHF" rate="0.9216"/>
    </Cube>
    <Cube time="2026-06-22">
      <Cube currency="USD" rate="1.1300"/>
      <Cube currency="CHF" rate="0.9200"/>
    </Cube>
    <Cube time="2026-06-19">
      <Cube currency="USD" rate="1.2000"/>
      <Cube currency="CHF" rate="0.9500"/>
    </Cube>
  </Cube>
</gesmes:Envelope>
"""


@pytest.fixture()
def ecb_daily_xml() -> str:
    return ECB_DAILY_XML_SINGLE_QUOTES


@pytest.fixture()
def ecb_hist_xml() -> str:
    return ECB_HIST_XML_DOUBLE_QUOTES
