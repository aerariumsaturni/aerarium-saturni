# Aerarium Saturni — brand guide

English is the source. [BRAND.it.md](BRAND.it.md) is the full Italian mirror.

## Name and story

Aerarium Saturni is a self-hosted dashboard for your net worth across banks, brokers and manual accounts.

The *aerarium Saturni* was the state treasury of Rome. It was kept, with the public records, in the Temple of Saturn in the Forum. Eight columns of that temple still stand. The mark draws them.

The name fits the job. The product keeps the figures and the records of your accounts in one place, and you run it yourself.

Sources: [Aerarium](https://en.wikipedia.org/wiki/Aerarium), [Aerarium in the Encyclopaedia Romana](https://penelope.uchicago.edu/encyclopaedia_romana/romanforum/aerarium.html).

## Writing the name

- In text, write **Aerarium Saturni**, in full.
- Write **AERARIVM SATVRNI** (classical V for U) only in the logo and in display titles.
- Never write "Aerarium" alone. There are registered AERARIUM trademarks, for example EUIPO 018746445 "AE AERARIUMCHAIN" (classes 9, 38, 42). The full name is the only form that stays clear of them. The check was made on 2026-12-21.
- Where space is short, show the mark alone. The name is either complete or absent.

## The mark

Eight columns of the [Temple of Saturn](https://en.wikipedia.org/wiki/Temple_of_Saturn) under their entablature. There is no pediment, because the surviving ruin has none ([source](https://en.wikipedia.org/wiki/Temple_of_Saturn): the portico of eight columns that still stand, with the frieze inscription).

| Size | Version | File |
|---|---|---|
| 32 px and up | 8 columns | `logo/mark.svg` |
| Below 32 px | 4 columns | `logo/mark-small.svg` |

- **Clear space:** keep a margin equal to the height of the entablature on every side. The entablature is 10 units of the 64-unit mark, so about 16% of the mark's height.
- **Minimum size:** the 8-column mark from 32 px, the 4-column mark from 16 px. The wordmark and the lockup, from 120 px wide.
- **Colour:** one colour. Ink `#221E19` on light grounds, ivory `#E9E4DA` on dark ones. The `-light` and `-dark` files carry those colours. The plain files use `currentColor`.

Do:
- Use the files in `logo/` as they are.
- Switch to the 4-column mark below 32 px.
- Keep the clear space.

Don't:
- Add a pediment or a roof.
- Redraw the columns, change their number, or tilt the mark.
- Add shadows, gradients or outlines.
- Set the 8-column mark below 32 px: the gaps close.
- Recolour the mark with the accent as a large fill.

## Colours

The colours live in `web/app/theme.css`. `brand/tokens.css` is a copy. Ratios are WCAG 2.x, computed from those files.

Light is the default theme.

| Role | Light | Dark |
|---|---|---|
| Background | travertine `#F2EDE3` | night `#16181C` |
| Text | ink `#221E19` | ivory `#E9E4DA` |
| Accent | Pompeian red `#A63A2B` | light bronze `#C08A4A` |
| Secondary | bronze `#8C6A3F` | patina `#5F8F82` |
| Header | ink `#221E19`, text travertine | grey `#2A2D33`, text light bronze |

Contrast of the pairs in use:

| Pair | Light | Dark |
|---|---|---|
| Text on background | 14.20 | 14.03 |
| Secondary text `#5A5146` / `#A8A498` on background | 6.67 | 7.13 |
| Accent on background (indicators, glyphs) | 5.52 | 5.90 |
| Value text `#7A5B33` / `#7FB0A2` on background | 5.34 | 7.31 |
| Header text on header | 14.20 | 4.58 |
| Gain text `#266830` / `#6CC07A` on background | 5.80 | 8.01 |
| Loss text `#A8104F` / `#FF6B6B` on background | 6.31 | 6.40 |
| Main series `#4A3F2C` / `#C08A4A` on background | 8.83 | 5.90 |
| Secondary series `#8C6A3F` / `#5F8F82` on background | 4.24 | 4.86 |

The rule is 4.5:1 for text and 3:1 for indicators. The secondary series in light is a chart colour, an indicator, and is not used for text.

Gains and losses have their own green and red. They are far from the Pompeian red accent, so a red header or tab never reads as a loss. In light the loss is a crimson leaning blue, so it still reads as red. The main chart series and the normal bars use their own colour, `series1` (ink-bronze in light, bronze in dark), never the accent. The accent stays rare: no wide red surfaces.

## Type

- **Cinzel** (SIL OFL), uppercase and tracked, for the name, the wordmark, and section and card titles.
- **IBM Plex Sans** for text.
- **IBM Plex Mono** for figures and data labels.

All three are self-hosted. The dashboard makes no request to Google at run time. The wordmark in `logo/` is converted to paths, so it needs no font.

Prose is set in normal case, never in capitals.

## Tone of voice

Rules:
1. Calm, concrete, short sentences.
2. Say what the product does and how.
3. No superlatives and no hype words. No claims the product cannot back.
4. No inflated pain points. Describe the situation as it is: accounts at several banks, and no single place that adds them up.
5. Error and alert texts give the fix, not drama. Name the problem, give the numbers, list the steps.
6. English first, Italian equal. Every text exists in both.
7. Examples use invented figures. No names, account numbers or hostnames.

Three pairs. The "do" texts are in the product today (`monitor/locales/en.json`).

**1. A full disk**

- Don't: "Critical storage emergency! Your system is about to crash!"
- Do: "The disk is almost full" with the detail "87% of the disk is used (limit: 85%); 14 GB are free."

The do names the problem and gives the figures. The don't gives alarm and no number.

**2. A missing backup**

- Don't: "Backup failure detected. Please contact support."
- Do: "Backups are not running" with the steps "1. Run a backup by hand. 2. If it fails, read its output: the database or the backup folder may be unreachable. 3. Check that whatever schedules the backup on your host is running."

The do tells you what to run. This is self-hosted software: there is no support desk to contact.

**3. A source with no new data**

- Don't: "Oops! Something went wrong with your data."
- Do: "Example Bank: no new data" with the detail "The latest data is from 3 March (9 days ago); the limit is 4 days."

The do says which source, since when, and against what limit.

## Tagline and description

Tagline:

> The treasury of your accounts, kept by you.

GitHub description, one line:

> Self-hosted dashboard for your net worth across banks, brokers and manual accounts.

Italian tagline: *Il tesoro dei tuoi conti, custodito da te.*

## Files in `brand/`

| Path | Content |
|---|---|
| `logo/` | `mark`, `mark-small`, `wordmark`, `lockup`: each plain, `-light` and `-dark` (12 SVG) |
| `favicon/favicon.svg` | 4-column mark, ink on travertine |
| `favicon/favicon-{16,32,180,512}.png` | 16 px is the 4-column mark, the others the 8-column mark |
| `social-preview.png` | 1280×640, light: lockup, tagline and temple on travertine |
| `tokens.css` | the two themes as CSS variables, copied from `web/app/theme.css` |
| `build.mjs` | the generator |

To regenerate, from the repo root:

```
node brand/build.mjs            # SVG logos, favicon.svg, tokens.css, web/app/icon.svg
node brand/build.mjs --raster   # also the PNGs
```

The first command needs neither network nor Chrome. `--raster` needs Google Chrome and a network connection (the tagline in the social preview uses IBM Plex Sans from Google Fonts). The header of `build.mjs` describes how to rebuild the wordmark outlines from Cinzel Bold.
