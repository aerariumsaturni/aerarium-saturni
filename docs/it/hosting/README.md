# Hosting

L'applicazione gira ovunque giri Docker Compose: un Raspberry Pi, un server di casa (Linux,
macOS o Windows), un VPS o una macchina virtuale in cloud. Il file Compose è lo stesso
ovunque; cambia come si installa Docker, come si raggiunge la dashboard e come si fanno i
backup. Questa parte sta in una guida per ogni opzione di hosting.

## Guide

Ogni guida dice in cima cosa è stato provato e cosa no.

- [Raspberry Pi](raspberry-pi.md): un Pi in casa, sempre acceso. Provata su un Pi 4 con 1 GB di RAM.
- [Computer di casa](home-computer.md): macOS, Windows o Linux. Provata su macOS; Windows non è stato provato.
- [VPS](vps.md): un piccolo server virtuale. Non provata su uno vero.

Sono scritte a partire da [`_template.md`](_template.md).

## Base di sicurezza

Ogni guida deve rispettarle tutte. Una guida che non ci riesce non viene accettata.

1. **`.env` non si versiona mai ed è leggibile solo da te.** Contiene tutti i segreti. Su Linux
   e macOS: `chmod 600 .env`. Su Windows tienilo nella cartella del tuo profilo utente.
2. **Nessuna porta della dashboard su un'interfaccia pubblica senza TLS e autenticazione.**
   Compose lega ogni porta pubblicata a `127.0.0.1`: lascialo così. Raggiungi la dashboard con
   una VPN (per esempio Tailscale o WireGuard) o con un reverse proxy che chiude il TLS e chiede
   l'autenticazione. Il monitor, `cli`, `control` e `tailscale` non pubblicano nessuna porta.
3. **I backup sono cifrati quando lasciano la macchina.** Un backup che resta sullo stesso disco
   dei dati non è un backup: copialo altrove, cifrato.
4. **Gli aggiornamenti sono `git pull` e `docker compose up -d --build`.** Niente altro, su ogni
   host. Un host troppo piccolo per costruire un'immagine può caricare immagini costruite altrove
   dallo stesso file Compose; la sua guida dice allora come, e perché.
5. **Lo scheduler è l'unico a eseguire i job.** Il servizio `scheduler` esegue ingestione,
   backup e report dal file Compose, quindi un host non ha bisogno di voci cron, timer systemd,
   agent launchd o attività di Utilità di pianificazione. Un timer dimenticato fa girare ogni
   job due volte. Tieni l'host acceso agli orari pianificati, oppure accetta che un job perso
   giri una volta sola al ritorno.

## La pagina delle impostazioni

La pagina delle impostazioni ha una password, ma il resto della dashboard (le pagine, l'API e Metabase) no. Per questo la base di sicurezza qui sopra vale per intero: le porte restano su `127.0.0.1`, e la password non è un motivo per aprirne una.

- **`control`, il servizio dietro la pagina, non ha una porta pubblicata.** Lo raggiunge solo `web`, sulla rete Compose. Non aggiungergli una voce `ports:` e non mettergli davanti un proxy.
- **Un reverse proxy davanti a `web` deve passare l'header `Host` originale e impostare `X-Forwarded-Proto`** (`https` quando il browser ha usato il TLS). La pagina rifiuta una scrittura quando l'`Origin` del browser non coincide con l'host da cui è stata aperta, o quando manca il protocollo: una pagina `https` vista come `http` fallisce con un errore "forbidden". La pagina accetta inoltre solo localhost, un indirizzo Tailscale e l'host indicato in `APP_BASE_URL`: imposta quella chiave per ogni altro nome.
- **`config/` contiene segreti.** Ha i token e le chiavi salvati dalla pagina e l'hash della password. Trattala come `.env` e `secrets/`: tienila privata, non farne mai il commit, copiala fuori dalla macchina solo cifrata.
- Leggi il codice di configurazione con `docker compose logs control`, dalla macchina stessa. Il codice vale una volta: funziona finché non si sceglie una password. Non condividerlo e non incollarlo in una chat, e scegli la password subito dopo il primo avvio, prima che la dashboard sia raggiungibile da altri.

## Host piccoli

Metabase richiede oltre 1 GB di RAM e non può girare su una macchina da 1 GB. Tutto il resto ci sta. Su un host così aggiungi l'overlay `compose.no-metabase.yml` a `COMPOSE_FILE` in `.env` (separatore `:` su macOS e Linux, `;` su Windows, oppure `COMPOSE_PATH_SEPARATOR`): `docker compose up -d` avvia allora sette servizi (`postgres`, `api`, `web`, `scheduler`, `monitor`, `control`, `tailscale`) e Metabase solo a richiesta. [Per iniziare](../getting-started.md#host-piccoli-senza-metabase) ha i passi e la verifica. Anche l'opzione della CLI di Claude richiede circa 4 GB di RAM, quindi non ci sta su un host così.

## Aggiungere un'opzione di hosting

1. Copia [`_template.md`](_template.md) in `docs/en/hosting/<opzione>.md` e compila ogni
   sezione, nell'ordine, senza rinominare i titoli.
2. Esegui tutta la procedura su una macchina pulita di quel tipo. Scrivi ciò che hai fatto
   davvero.
3. Verifica la guida sui cinque punti sopra.
4. Aggiungi la pagina italiana `docs/it/hosting/<opzione>.md` (vedi
   [traduzioni](../contributing/translations.md)), poi aggiungi la guida all'elenco qui sopra.
5. `core/tests/test_docs.py` verifica che la guida abbia le sezioni del modello e uno specchio
   italiano.
