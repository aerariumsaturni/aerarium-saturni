# Translations

The application is translated in two places: **catalogs** (the texts the program shows: alerts,
report, fix steps) and **docs** (these pages). English is the source of both. Italian ships
complete. Any other language is a contribution, and it may be partial.

## Catalogs: `locales/<lang>.json`

Every package that shows text keeps a `locales/` folder: `core/locales`, `monitor/locales`,
`report/locales`, `analytics/locales` (the sentences of the monthly fact-pack), `api/locales`, and `connectors/<id>/locales` for each provider. One file per language, named
by its code (`en`, `it`, `pt-BR`). Languages are **discovered from the files**: there is no list
of languages in code.

A catalog is flat JSON: key → text. Placeholders are written `{name}` and must be the same in
every language.

```json
{
  "monitor.title.broken_one": "{title}",
  "monitor.title.broken_many": "{count} things need fixing"
}
```

The `_format` block of a core catalog says how that language writes dates and months, so a new
language needs no code change.

Rules:

- `en` is the reference and is always complete. `it` is complete too.
- Any other language may be partial: a missing key falls back to English, never crashes.
- The build fails for a key that is not in `en`, for `{placeholders}` that differ from `en`, and
  for a key missing in `it`.

### Adding a language

1. Copy `core/locales/en.json` to `core/locales/<lang>.json` and translate the values (keep the
   keys and the `{placeholders}`). Do the same for the other `locales/` folders you want to cover.
2. Set `APP_LANGUAGE=<lang>` in `.env`.
3. Run the catalog checks and see how much is translated:

   ```bash
   python -m pytest core/tests/test_i18n.py -q
   ```

`core.i18n.coverage()` returns the share of English keys each language translates;
`core.i18n.catalog_problems()` lists what must be fixed.

## Docs: `docs/<lang>/`

`docs/en/` is the source. `docs/it/` mirrors it page for page, with the same sections, and
shell commands are copied unchanged (commands are never translated). A test fails when an English
page has no Italian page.

Another language lives in `docs/<lang>/` and may translate only some pages. Each page starts
with a line saying which English revision it was translated from:

```text
translated-from: <git revision of the English page>
```

When the English page changes, the translation shows as outdated by comparing that revision.

## The dashboard (web)

The web app has its own catalogs, in `web/messages/`: `dashboard.<lang>.json` for the dashboard
(cash, spending, investments, plan, ask), `<lang>.json` for the settings pages and
`remote.<lang>.json` for remote access. They are flat JSON like the others, with `{placeholders}`;
a count uses two keys, `key_one` for one and `key` for any other number. A test
(`web/tests/dashboard-i18n.test.mjs`) fails when the two languages differ, when the code asks for
a key that does not exist, when a key is never used, and when Italian text is left in the code.

Which language the page speaks:

1. `APP_LANGUAGE` of the application. The `api` service reads it (it is one of the few values
   the settings page also saves for it) and says it in the answer the page layout already reads
   (`/api/valute`). A change made in the settings page is in the next page load, with no restart.
2. When the API does not answer: the language the dashboard used last (a plain cookie).
3. Then the language of the browser, and English when nothing says otherwise.

The settings service is not needed for any of this: the dashboard speaks the right language when
it is down. `<html lang>` follows the language, and the server and the browser write the same text.

Numbers, dates and months follow the language and the time zone of the application
(`APP_TIMEZONE`): `1,234.50` and `Oct 9` in English, `1.234,50` and `09/10` in Italian.

Category names are stored in Italian (`Spesa alimentare`): they are keys of the database and of
the API, and they stay as they are there. The dashboard shows them through `cat.<name>` keys, and
a search in the cash page matches both the Italian and the English name. The English names live in
`api/locales/en.json` and in `web/messages/dashboard.en.json`; a test keeps the two the same.

The texts the API writes itself (the notes under the FIRE and Monte Carlo panels, the rules of the
saving rate, errors) come from `api/locales/<lang>.json` in the language in use.

### Words used in the dashboard

The same word for the same thing, everywhere. Italian is the source of the meaning, English is
plain finance English in the same case as the Italian (headings in capitals stay in capitals).

| Italian | English | Means |
|---|---|---|
| cassa | cash | the section with your bank accounts and what you spent this month |
| conto, conti | account, accounts | a bank account |
| liquidità | liquidity | the total of your bank accounts, in one currency |
| spese | spending | the section, and the money spent (`speso`: spent) |
| spesa | expense | one purchase |
| spese fisse, spese variabili | fixed spending, variable spending | rent and insurance against everything else |
| entrate | income | money that came in |
| movimento, movimenti | transaction, transactions | one line of a bank account |
| giroconto | transfer | money moved between your own accounts |
| controparte | counterparty | who paid you or whom you paid |
| categoria | category | `Non categorizzato` is `Uncategorized` |
| media (6 mesi) | average (6-month) | the monthly average of the last six months |
| investimenti | investments | the section with the broker account |
| titolo, posizioni | security, positions | what you hold at the broker |
| patrimonio | net worth | the broker account plus the bank accounts |
| versato, versamenti | contributed, contributions | money you paid in |
| guadagno | gain | |
| rendimento | return | |
| ritenute | tax withheld | on dividends |
| piano | plan | the section with FIRE and Monte Carlo |
| ipotesi | assumptions | |
| traiettorie | paths | the runs of the Monte Carlo simulation |
| chiedi | ask | the chat |
| impostazioni | settings | |

Do not translate: `NAV`, `TWR`, `XIRR`, `FIRE`, `ISIN`, `ETF`, `Monte Carlo`, `p10`, `p50`, `p90`, the
names of banks and brokers, setting keys and commands.

## What to translate and what not

Translate sentences. Do not translate: setting keys (`APP_LANGUAGE`), commands, file names,
code, product names. Keep the tone plain and direct, like the English.
