"""Connettore tassi di cambio di riferimento BCE (ECB euro fx reference rates).

Popola fx_rates e converte i saldi/movimenti non-EUR di Revolut in EUR base.

Stesso pattern del connettore IBKR/Enable Banking: fetch -> normalize -> db,
con DIALECT postgres|sqlite per testare l'idempotenza senza Docker.
"""
