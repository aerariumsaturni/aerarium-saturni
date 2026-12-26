"""abbinamento PURO dei movimenti PayPal con le gemelle bancarie.

Dati INVENTATI. Un caso per regola: esatto entro 0..7 giorni; +8 giorni = nessuna gemella;
riga senza «PAYPAL» non candidata; 1:1; cambio entro la tolleranza con candidata unica;
cambio con 2 candidate = in attesa + segnalazione; credito con accredito gemello; maturazione
a 9/10 giorni; guardia di freschezza delle banche; gemella tardiva su riga `saldo`;
determinismo rispetto all'ordine dell'input.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

import pytest

from analytics.paypal_abbinamento import (
    CARTA,
    IN_ATTESA,
    SALDO,
    MovimentoPayPal,
    RigaBanca,
    abbina,
)

D = date(2026, 6, 1)
FONTI = ("Buddy Bank", "Revolut")
R_USD = 1.25  # 1 EUR = 1.25 USD


def a_eur(importo: float, valuta: str, d: date):
    return {"EUR": importo, "USD": importo / R_USD}.get(valuta)


def fresche(giorno: date) -> dict[str, date]:
    return {f: giorno for f in FONTI}


def pp(id_, importo, giorno=D, valuta="EUR", stato=IN_ATTESA, gemella=None):
    return MovimentoPayPal(id=id_, raw_ref=f"eb:pp{id_}", data=giorno, importo=importo,
                           valuta=valuta, stato=stato, gemella_tx_id=gemella)


def banca(id_, importo, giorno=D, valuta="EUR", istituto="Revolut",
          testo="PAYPAL *NEGOZIOFINTO"):
    return RigaBanca(id=id_, istituto=istituto, data=giorno, importo=importo, valuta=valuta,
                     testo=testo)


def _esegui(movimenti, righe, oggi=D + timedelta(days=30), freschezza=None, **kw):
    esiti = abbina(movimenti, righe, oggi=oggi, fonti=FONTI,
                   freschezza=fresche(oggi) if freschezza is None else freschezza,
                   a_eur=a_eur, **kw)
    return {e.id: e for e in esiti}


@pytest.mark.parametrize("ritardo", [0, 1, 5, 6, 7])
def test_esatto_entro_0_7_giorni_e_carta(ritardo):
    e = _esegui([pp(1, -20.0)], [banca(100, -20.0, D + timedelta(days=ritardo))])[1]
    assert (e.stato, e.metodo, e.gemella_tx_id, e.ritardo_giorni) == (CARTA, "esatto", 100,
                                                                      ritardo)


def test_predefiniti():
    from analytics import paypal_abbinamento as pa
    assert (pa.TOLLERANZA_CAMBIO, pa.FINESTRA_GIORNI, pa.MATURAZIONE_GIORNI) == (0.05, 7, 10)


def test_stessa_cifra_a_8_giorni_nessuna_gemella():
    e = _esegui([pp(1, -20.0)], [banca(100, -20.0, D + timedelta(days=8))])[1]
    assert e.stato == SALDO and e.gemella_tx_id is None


def test_gemella_prima_della_data_paypal_non_vale():
    e = _esegui([pp(1, -20.0)], [banca(100, -20.0, D - timedelta(days=1))])[1]
    assert e.stato == SALDO


def test_riga_bancaria_senza_paypal_non_candidata():
    e = _esegui([pp(1, -20.0)], [banca(100, -20.0, testo="SUPERMERCATO FINTO")])[1]
    assert e.stato == SALDO


def test_filtro_testo_disattivabile_per_la_misura():
    e = _esegui([pp(1, -20.0)], [banca(100, -20.0, testo="SUPERMERCATO FINTO")],
                filtro_testo=False)[1]
    assert e.stato == CARTA


def test_paypal_minuscolo_e_candidato():
    e = _esegui([pp(1, -20.0)], [banca(100, -20.0, testo="Paypal Europe S.a.r.l.")])[1]
    assert e.stato == CARTA


def test_istituto_fuori_dalle_fonti_non_candidato():
    e = _esegui([pp(1, -20.0)], [banca(100, -20.0, istituto="Alpian")])[1]
    assert e.stato == SALDO


def test_verso_opposto_non_candidato():
    e = _esegui([pp(1, -20.0)], [banca(100, 20.0)])[1]
    assert e.stato == SALDO


def test_uno_a_uno_due_movimenti_uguali_una_gemella():
    esiti = _esegui([pp(1, -20.0), pp(2, -20.0)], [banca(100, -20.0, D + timedelta(days=1))])
    stati = sorted(e.stato for e in esiti.values())
    assert stati == [CARTA, SALDO]
    assert sum(1 for e in esiti.values() if e.gemella_tx_id == 100) == 1


def test_gemella_gia_usata_da_una_riga_carta_non_si_riusa():
    vecchio = pp(1, -20.0, stato=CARTA, gemella=100)
    e = _esegui([vecchio, pp(2, -20.0)], [banca(100, -20.0)])
    assert 1 not in e                      # le righe definitive non si rivalutano
    assert e[2].stato == SALDO


def test_piu_candidate_esatte_vince_la_data_piu_vicina_poi_id_basso():
    righe = [banca(103, -20.0, D + timedelta(days=3)), banca(102, -20.0, D + timedelta(days=1)),
             banca(101, -20.0, D + timedelta(days=1))]
    assert _esegui([pp(1, -20.0)], righe)[1].gemella_tx_id == 101


def test_cambio_entro_tolleranza_candidata_unica():
    # 25 USD = 20 EUR al fixing; la banca addebita 20,90 EUR (4,5% di scarto, come un
    # ricarico di conversione)
    e = _esegui([pp(1, -25.0, valuta="USD")], [banca(100, -20.90, D + timedelta(days=2))])[1]
    assert (e.stato, e.metodo, e.gemella_tx_id) == (CARTA, "cambio", 100)
    assert e.scarto_cambio == pytest.approx(0.045)


def test_cambio_oltre_tolleranza_non_e_gemella():
    e = _esegui([pp(1, -25.0, valuta="USD")], [banca(100, -21.2, D + timedelta(days=2))])[1]
    assert e.stato == SALDO                                    # 6% > 5%


def test_tolleranza_cambio_configurabile():
    e = _esegui([pp(1, -25.0, valuta="USD")], [banca(100, -21.2, D + timedelta(days=2))],
                tolleranza_cambio=0.07)[1]
    assert e.stato == CARTA


def test_cambio_con_due_candidate_resta_in_attesa_e_segnalato():
    righe = [banca(100, -20.2, D + timedelta(days=1)), banca(101, -19.9, D + timedelta(days=2))]
    e = _esegui([pp(1, -25.0, valuta="USD")], righe)[1]
    assert e.stato == IN_ATTESA and e.segnalazione == "ambigua" and e.gemella_tx_id is None


def test_cambio_senza_fixing_non_e_candidato():
    e = _esegui([pp(1, -25.0, valuta="GBP")], [banca(100, -20.0)])[1]
    assert e.stato == SALDO


def test_esatto_ha_precedenza_sul_cambio_di_un_altro_movimento():
    # il movimento USD (cambio) non deve rubare la gemella esatta del movimento EUR
    movs = [pp(1, -25.0, valuta="USD"), pp(2, -20.0, D + timedelta(days=1))]
    righe = [banca(100, -20.0, D + timedelta(days=2))]
    e = _esegui(movs, righe)
    assert (e[2].stato, e[2].gemella_tx_id) == (CARTA, 100)
    assert e[1].stato == SALDO


def test_credito_paypal_con_accredito_bancario_gemello_e_carta():
    e = _esegui([pp(1, 15.0)], [banca(100, 15.0, D + timedelta(days=3))])[1]
    assert (e.stato, e.gemella_tx_id) == (CARTA, 100)


def test_maturazione_a_9_giorni_in_attesa_a_10_saldo():
    a9 = _esegui([pp(1, -20.0)], [], oggi=D + timedelta(days=9))[1]
    a10 = _esegui([pp(1, -20.0)], [], oggi=D + timedelta(days=10))[1]
    assert a9.stato == IN_ATTESA and a10.stato == SALDO


def test_maturazione_configurabile():
    e = _esegui([pp(1, -20.0)], [], oggi=D + timedelta(days=10), maturazione_giorni=12)[1]
    assert e.stato == IN_ATTESA


def test_guardia_una_banca_ferma_blocca_la_maturazione():
    oggi = D + timedelta(days=10)
    freschezza = {"Buddy Bank": oggi, "Revolut": D + timedelta(days=9)}   # Revolut ferma
    e = _esegui([pp(1, -20.0)], [], oggi=oggi, freschezza=freschezza)[1]
    assert e.stato == IN_ATTESA


def test_guardia_banca_assente_blocca_la_maturazione():
    oggi = D + timedelta(days=10)
    e = _esegui([pp(1, -20.0)], [], oggi=oggi, freschezza={"Buddy Bank": oggi})[1]
    assert e.stato == IN_ATTESA


def test_gemella_trovata_anche_prima_della_maturazione():
    e = _esegui([pp(1, -20.0)], [banca(100, -20.0, D + timedelta(days=2))],
                oggi=D + timedelta(days=3))[1]
    assert e.stato == CARTA


def test_gemella_tardiva_su_riga_saldo_intatta_ma_segnalata():
    gia = pp(1, -20.0, stato=SALDO)
    e = _esegui([gia], [banca(100, -20.0, D + timedelta(days=4))])[1]
    assert e.stato == SALDO and e.gemella_tx_id is None
    assert e.segnalazione == "gemella_tardiva" and e.segnalazione_tx_id == 100


def test_riga_saldo_decisa_a_mano_non_si_segnala():
    manuale = MovimentoPayPal(id=1, raw_ref="eb:pp1", data=D, importo=-20.0, valuta="EUR",
                              stato=SALDO, metodo="manuale")
    assert _esegui([manuale], [banca(100, -20.0, D + timedelta(days=1))]) == {}


def test_riga_saldo_senza_gemella_non_compare_negli_esiti():
    assert _esegui([pp(1, -20.0, stato=SALDO)], []) == {}


def test_determinismo_input_permutato_stesso_esito():
    movs = [pp(i, -20.0, D + timedelta(days=i % 3)) for i in range(1, 9)]
    movs += [pp(20, -25.0, valuta="USD"), pp(21, 15.0)]
    righe = [banca(100 + i, -20.0, D + timedelta(days=i % 4)) for i in range(5)]
    righe += [banca(200, -20.3, D + timedelta(days=1)), banca(201, 15.0, D)]

    def firma(movimenti, banche):
        return sorted((e.id, e.stato, e.metodo, e.gemella_tx_id, e.segnalazione)
                      for e in _esegui(movimenti, banche).values())

    attesa = firma(movs, righe)
    rnd = random.Random(7)
    for _ in range(10):
        m2, r2 = movs[:], righe[:]
        rnd.shuffle(m2)
        rnd.shuffle(r2)
        assert firma(m2, r2) == attesa


# --- pagamento misto: saldo fino a zero, il resto dalla carta ---------------------------------

IERI, DOMANI = D - timedelta(days=1), D + timedelta(days=1)


def _saldi(*righe):
    return {"EUR": list(righe)}


@pytest.mark.parametrize("saldi", [
    _saldi((IERI, 4.5)),                                # speso prima della lettura del giorno
    _saldi((IERI, 1.0), (D, 4.5), (DOMANI, 0.0)),       # un'entrata di ieri, letta stamattina
])
def test_misto_saldo_e_carta(saldi):
    e = _esegui([pp(1, -35.0)], [banca(100, -30.5, D + timedelta(days=2))], saldi=saldi)[1]
    assert (e.stato, e.metodo, e.gemella_tx_id, e.ritardo_giorni) == (SALDO, "esatto", 100, 2)


def test_misto_dopo_un_altra_spesa_dello_stesso_giorno():
    e = _esegui([pp(1, -20.0), pp(2, -35.0)], [banca(100, -30.5)], saldi=_saldi((IERI, 24.5)))
    assert (e[1].stato, e[1].gemella_tx_id) == (SALDO, None)
    assert (e[2].stato, e[2].gemella_tx_id) == (SALDO, 100)


def test_senza_saldi_o_con_un_saldo_che_basta_matura_per_intero():
    for saldi in (None, {}, _saldi((IERI, 35.0)), _saldi((IERI, 80.0))):
        e = _esegui([pp(1, -35.0)], [banca(100, -30.5)], saldi=saldi)[1]
        assert (e.stato, e.gemella_tx_id) == (SALDO, None)


def test_forse_misto_resta_in_attesa_e_si_segnala():
    # saldo che non spiega la differenza, o due righe bancarie uguali: non si conta due volte
    for righe, saldo in (([banca(100, -30.5)], 3.0),
                         ([banca(100, -30.5), banca(101, -30.5)], 4.5)):
        e = _esegui([pp(1, -35.0)], righe, saldi=_saldi((IERI, saldo)))[1]
        assert (e.stato, e.segnalazione) == (IN_ATTESA, "ambigua")


def test_un_saldo_andato_sotto_zero_ha_pagato_tutto():
    e = _esegui([pp(1, -17.0)], [banca(100, -0.5)],
                saldi=_saldi((IERI, 5.5), (D + timedelta(days=4), -11.5)))[1]
    assert (e.stato, e.segnalazione, e.gemella_tx_id) == (SALDO, None, None)


def test_una_spesa_col_denaro_arrivato_lo_stesso_giorno_matura():
    e = _esegui([pp(1, 100.0), pp(2, -80.0)], [banca(100, -15.0)],
                saldi=_saldi((IERI, 0.0), (DOMANI, 20.0)))
    assert (e[2].stato, e[2].segnalazione, e[2].gemella_tx_id) == (SALDO, None, None)


def test_misto_non_vale_per_le_entrate_ne_senza_la_scritta_paypal():
    saldi = _saldi((IERI, 4.5))
    assert _esegui([pp(1, 35.0)], [banca(100, 30.5)], saldi=saldi)[1].gemella_tx_id is None
    assert _esegui([pp(1, -35.0)], [banca(100, -30.5, testo="NEGOZIO")],
                   saldi=saldi)[1].gemella_tx_id is None


def test_la_gemella_di_un_misto_non_si_riusa_e_non_e_tardiva():
    misto = pp(1, -35.0, stato=SALDO, gemella=100)
    e = _esegui([misto, pp(2, -30.5)], [banca(100, -30.5)])
    assert set(e) == {2} and e[2].gemella_tx_id is None
