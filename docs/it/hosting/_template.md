# <Opzione di hosting>

Una frase: a chi serve questa guida e che risultato si ottiene.

## Requisiti

Hardware o piano, sistema operativo, disco e memoria, cosa serve possedere (dominio, account),
costo mensile indicativo.

## Installare Docker

Il modo supportato per installare Docker Engine o Docker Desktop su questo host, con il comando
per verificare che funzioni (`docker compose version`).

## Clonare e configurare

Clona il repository, crea `.env` da `.env.example` (vedi [configurazione](../configuration.md))
e proteggi il file come chiede la base di sicurezza.

## Avviare

Avvia lo stack con `docker compose up -d` e verifica che ogni servizio sia in salute.

## Accesso remoto senza esposizione pubblica

Come raggiungere la dashboard dal telefono o dal portatile senza aprire una porta su internet:
una VPN, o un reverse proxy con TLS e autenticazione. Mostra i passi esatti e come provarli.

## Backup e ripristino

Dove vanno i backup, come lasciano la macchina cifrati, come si ripristina uno di essi e come
verificare che il ripristino funzioni.

## Aggiornamenti

`git pull` e `docker compose up -d --build`, più quanto è specifico di questo host.

## Risoluzione dei problemi

I guasti incontrati scrivendo la guida, ciascuno con il suo sintomo e il suo rimedio.
