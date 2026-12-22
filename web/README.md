# web/: the dashboard frontend

The visualisation layer of the dashboard. Next.js (App Router), TypeScript, Tailwind and
Recharts. The theme is light by default, with a dark one a button away; numbers are in a
monospace face, green for up and red for down.

## Principles

- **It reads only from the API** (FastAPI), never from Postgres. The maths (TWR, XIRR,
  money paid in) lives on the Python side: the frontend asks and draws.
- **Loopback only.** In Docker the internal port `3000` is mapped to `127.0.0.1:3001` (the
  host port `3000` belongs to Metabase). The dashboard is never exposed to the internet by
  this repository; remote access goes through the settings page or your own tunnel.
- **No secret in the code or the image.** The environment variable that matters here is
  `API_INTERNAL_URL`, the internal address of the API on the Docker network.
- **No CORS and no database access from the browser.** The browser talks only to the Next
  server (same origin). The `app/api/*` routes are thin proxies to the API; pages are
  rendered on the server with their first data (SSR).

## Layout of the code

```
app/
  layout.tsx          fonts, the script that avoids a flash of the wrong theme/layout, the shell
  theme.css           the ONLY place for colours: the light and dark themes
  globals.css         Tailwind and global rules (no colours)
  page.tsx            CASSA (home): accounts, spending of the month, movements
  spese/              SPESE: categories of the month against the average, with detail
  investimenti/       INVESTIMENTI: net worth, returns, charts, positions
  piano/              FIRE and Monte Carlo
  chat/               the chat
  settings/           the settings pages
  icon.svg            favicon
  api/*/route.ts      thin proxies to the API
components/
  shell/              the shell: desktop and mobile header, tab bar, console bar, month bar
  cassa/, spese/, investimenti/, chat/, settings/   the content of each section
  Fire.tsx, MonteCarlo.tsx, Piano.tsx   FIRE and Monte Carlo cards, with shared overrides
  v3/                 shared primitives (panels, tables)
lib/
  api.ts              types of the API contract and the fetchers (server and client)
  format.ts           numbers, dates and months in the language and time zone of the application
  i18n.ts, lang.ts    catalogues and the language in use (messages/*.json)
  mese.ts             navigation by month (YYYY-MM)
  preferenze.ts       theme and layout per device (localStorage) and the anti-flash script
  sezioni.ts          sections of the header and the tab bar
  ccyServer.ts        the currency asked for on the server (URL, then cookie)
  ranges.ts           time axis with ticks that adapt to the period
messages/             texts of the interface, `en` and `it`
```

## Running it

### In Docker (the intended way)

From the root of the repository:

```bash
docker compose up -d web        # builds and starts; needs postgres and api to be healthy
```

The dashboard is on **http://127.0.0.1:3001**.

### Locally (development)

```bash
npm install
npm run dev      # http://127.0.0.1:3001, reads the API on 127.0.0.1:8000
```

The API address (server side) can be changed with the `API_INTERNAL_URL` variable.

To try the interface without a database, `tests/mock/api-mock.mjs` is a fake API with invented
data (see `compose.demo.yml`).

## Notes

- `output: "standalone"` (next.config.mjs) gives a minimal Docker image. The Docker build
  copies `.next/static` next to `server.js`.
- Dates and numbers are written for the language and the time zone of the application, never
  for those of the machine. Otherwise the server (a container) and the browser would write
  different text and the page would fail to hydrate.
- Recharts charts use `isAnimationActive={false}`: with the animation under
  `ResponsiveContainer` the clip path stays at width 0 and the curve is not drawn. It is also
  more sober, in line with the style.

The pictures in the READMEs come from `tests/mock/screenshot-readme.mjs`, on the two mocks
(`api-mock.mjs` and `control-mock.mjs`).
