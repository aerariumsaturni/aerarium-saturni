# Aerarium Saturni — guida di marca

L'inglese è la fonte. Questo file è lo specchio completo in italiano di [BRAND.md](BRAND.md).

## Nome e storia

Aerarium Saturni è una dashboard self-hosted per il tuo patrimonio netto su banche, broker e conti manuali.

L'*aerarium Saturni* era il tesoro dello Stato romano. Si trovava, insieme agli archivi pubblici, nel Tempio di Saturno nel Foro. Otto colonne di quel tempio sono ancora in piedi. Il marchio le disegna.

Il nome è adatto al compito. Il prodotto tiene in un unico posto le cifre e le registrazioni dei tuoi conti, e lo gestisci tu.

Fonti: [Aerarium](https://en.wikipedia.org/wiki/Aerarium), [Aerarium nell'Encyclopaedia Romana](https://penelope.uchicago.edu/encyclopaedia_romana/romanforum/aerarium.html).

## Come si scrive il nome

- Nel testo scrivi **Aerarium Saturni**, per intero.
- Scrivi **AERARIVM SATVRNI** (la V classica al posto della U) solo nel logo e nei titoli di rilievo.
- Mai «Aerarium» da solo. Esistono marchi AERARIUM registrati, per esempio EUIPO 018746445 «AE AERARIUMCHAIN» (classi 9, 38, 42). Solo il nome completo se ne tiene lontano. La verifica è del 2026-12-21.
- Dove manca lo spazio, mostra solo il marchio. Il nome o è completo o è assente.

## Il marchio

Otto colonne del [Tempio di Saturno](https://en.wikipedia.org/wiki/Temple_of_Saturn) sotto la loro trabeazione. Non c'è il frontone, perché la rovina che resta non lo ha ([fonte](https://en.wikipedia.org/wiki/Temple_of_Saturn): il portico di otto colonne ancora in piedi, con l'iscrizione sul fregio).

| Dimensione | Versione | File |
|---|---|---|
| da 32 px in su | 8 colonne | `logo/mark.svg` |
| sotto i 32 px | 4 colonne | `logo/mark-small.svg` |

- **Spazio di rispetto:** lascia su ogni lato un margine pari all'altezza della trabeazione. La trabeazione è 10 unità sulle 64 del marchio, circa il 16% della sua altezza.
- **Dimensione minima:** il marchio a 8 colonne da 32 px, quello a 4 colonne da 16 px. Il wordmark e il lockup, da 120 px di larghezza.
- **Colore:** uno solo. Inchiostro `#221E19` su fondi chiari, avorio `#E9E4DA` su fondi scuri. I file `-light` e `-dark` hanno quei colori. I file senza suffisso usano `currentColor`.

Da fare:
- Usa i file di `logo/` così come sono.
- Passa al marchio a 4 colonne sotto i 32 px.
- Rispetta lo spazio di rispetto.

Da non fare:
- Aggiungere un frontone o un tetto.
- Ridisegnare le colonne, cambiarne il numero o inclinare il marchio.
- Aggiungere ombre, sfumature o contorni.
- Usare il marchio a 8 colonne sotto i 32 px: gli spazi si chiudono.
- Colorare il marchio con l'accento come grande riempimento.

## Colori

I colori stanno in `web/app/theme.css`. `brand/tokens.css` ne è una copia. I rapporti sono WCAG 2.x, calcolati da quei file.

Il tema chiaro è quello predefinito.

| Ruolo | Chiaro | Scuro |
|---|---|---|
| Sfondo | travertino `#F2EDE3` | notte `#16181C` |
| Testo | inchiostro `#221E19` | avorio `#E9E4DA` |
| Accento | rosso pompeiano `#A63A2B` | bronzo chiaro `#C08A4A` |
| Secondario | bronzo `#8C6A3F` | patina `#5F8F82` |
| Intestazione | inchiostro `#221E19`, testo travertino | grigio `#2A2D33`, testo bronzo chiaro |

Contrasto delle coppie in uso:

| Coppia | Chiaro | Scuro |
|---|---|---|
| Testo su sfondo | 14.20 | 14.03 |
| Testo secondario `#5A5146` / `#A8A498` su sfondo | 6.67 | 7.13 |
| Accento su sfondo (indicatori, glifi) | 5.52 | 5.90 |
| Testo dei valori `#7A5B33` / `#7FB0A2` su sfondo | 5.34 | 7.31 |
| Testo dell'intestazione su intestazione | 14.20 | 4.58 |
| Testo dei guadagni `#266830` / `#6CC07A` su sfondo | 5.80 | 8.01 |
| Testo delle perdite `#A8104F` / `#FF6B6B` su sfondo | 6.31 | 6.40 |
| Serie principale `#4A3F2C` / `#C08A4A` su sfondo | 8.83 | 5.90 |
| Serie secondaria `#8C6A3F` / `#5F8F82` su sfondo | 4.24 | 4.86 |

La regola è 4.5:1 per il testo e 3:1 per gli indicatori. La serie secondaria del tema chiaro è un colore di grafico, cioè un indicatore, e non si usa per il testo.

Guadagni e perdite hanno un verde e un rosso propri. Sono lontani dal rosso pompeiano dell'accento, quindi un'intestazione o una scheda rossa non si legge mai come una perdita. Nel tema chiaro la perdita è un cremisi tendente al blu, così si legge ancora come rosso. La serie principale dei grafici e le barre normali hanno un colore proprio, `series1` (inchiostro-bronzo nel chiaro, bronzo nello scuro), mai l'accento. L'accento resta raro: niente ampie superfici rosse.

## Caratteri

- **Cinzel** (SIL OFL), maiuscolo e spaziato, per il nome, il wordmark e i titoli di sezione e di scheda.
- **IBM Plex Sans** per il testo.
- **IBM Plex Mono** per cifre ed etichette dei dati.

Tutti e tre sono self-hosted. La dashboard non fa richieste a Google in esecuzione. Il wordmark in `logo/` è convertito in tracciati, quindi non richiede il font.

La prosa si compone in minuscolo normale, mai in maiuscolo.

## Tono di voce

Regole:
1. Calmo, concreto, frasi brevi.
2. Di' che cosa fa il prodotto e come.
3. Niente superlativi e niente parole da pubblicità. Nessuna promessa che il prodotto non può mantenere.
4. Niente problemi gonfiati. Descrivi la situazione com'è: conti presso più banche e nessun posto che li somma.
5. Gli errori e gli avvisi danno la soluzione, non il dramma. Nomina il problema, dai i numeri, elenca i passi.
6. Inglese per primo, italiano alla pari. Ogni testo esiste in entrambe le lingue.
7. Gli esempi usano cifre inventate. Niente nomi, numeri di conto o nomi di host.

Tre coppie. I testi «Da fare» sono nel prodotto oggi (`monitor/locales/it.json`).

**1. Disco pieno**

- Da non fare: «Emergenza critica di spazio! Il sistema sta per bloccarsi!»
- Da fare: «Il disco è quasi pieno» con il dettaglio «L'87% del disco è occupato (limite: 85%); 14 GB liberi.»

Il testo giusto nomina il problema e dà le cifre. L'altro dà allarme e nessun numero.

**2. Backup che manca**

- Da non fare: «Errore di backup rilevato. Contatta l'assistenza.»
- Da fare: «I backup non girano» con i passi «1. Lancia un backup a mano. 2. Se fallisce, leggi cosa stampa: il database o la cartella dei backup potrebbero non essere raggiungibili. 3. Controlla che quello che pianifica il backup sul tuo host sia attivo.»

Il testo giusto dice che cosa lanciare. È software self-hosted: non c'è un'assistenza da contattare.

**3. Una fonte senza dati nuovi**

- Da non fare: «Ops! Qualcosa è andato storto con i tuoi dati.»
- Da fare: «Example Bank: nessun dato nuovo» con il dettaglio «L'ultimo dato è del 3 marzo (9 giorni fa); il limite è 4 giorni.»

Il testo giusto dice quale fonte, da quando, e rispetto a quale limite.

## Motto e descrizione

Motto:

> Il tesoro dei tuoi conti, custodito da te.

Descrizione di GitHub, in una riga (resta in inglese, come il resto della pagina del repository):

> Self-hosted dashboard for your net worth across banks, brokers and manual accounts.

Motto inglese: *The treasury of your accounts, kept by you.*

## File in `brand/`

| Percorso | Contenuto |
|---|---|
| `logo/` | `mark`, `mark-small`, `wordmark`, `lockup`: ciascuno semplice, `-light` e `-dark` (12 SVG) |
| `favicon/favicon.svg` | marchio a 4 colonne, inchiostro su travertino |
| `favicon/favicon-{16,32,180,512}.png` | il 16 px è il marchio a 4 colonne, gli altri quello a 8 colonne |
| `social-preview.png` | 1280×640, chiaro: lockup, motto e tempio su travertino |
| `tokens.css` | i due temi come variabili CSS, copiati da `web/app/theme.css` |
| `build.mjs` | il generatore |

Per rigenerare, dalla radice del repo:

```
node brand/build.mjs            # loghi SVG, favicon.svg, tokens.css, web/app/icon.svg
node brand/build.mjs --raster   # anche i PNG
```

Il primo comando non richiede né rete né Chrome. `--raster` richiede Google Chrome e una connessione (il motto dell'anteprima social usa IBM Plex Sans da Google Fonts). L'intestazione di `build.mjs` spiega come rifare i contorni del wordmark da Cinzel Bold.
