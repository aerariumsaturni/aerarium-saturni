-- Crea il database applicativo dedicato di Metabase (nota operativa 4).
-- Metabase NON usa il default H2 effimero: persiste dashboard/domande/datasource
-- in un Postgres dedicato, nella STESSA istanza del DB dati `fintech` ma separato.
-- Questo script gira SOLO al primo init del container (volume pgdata vuoto):
-- per i volumi gia' inizializzati il DB va creato a mano.
CREATE DATABASE metabase;
