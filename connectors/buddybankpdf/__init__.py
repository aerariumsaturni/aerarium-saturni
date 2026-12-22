"""Connettore di BACKFILL una-tantum dal PDF «LISTA MOVIMENTI» Buddybank.

Importa lo storico bancario Buddybank PRE-finestra Enable Banking:
cutoff = prima data EB del conto, si scrive SOLO il pre-finestra, zero dedup fuzzy
(i dati prima del cutoff non vengono mai riscritti dal fetch live).
"""
