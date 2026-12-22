// Marchio di Aerarium Saturni: le otto colonne del Tempio di Saturno sotto una
// trabeazione piana (nessun frontone). Geometria in una scatola 64x64, unica
// fonte per il componente React, i loghi SVG e le icone (brand/build.mjs).
// Modulo TS puro, senza React, così lo importano anche test e script.

export type Rett = { x: number; y: number; w: number; h: number };

// 8 colonne larghe 3.2, passo 6.6, centrate su x=32. Sotto i 32 px si usa la
// versione a 4 colonne (a 16 px gli spazi restano di almeno 1 px).
export const COLONNE_8: Rett[] = [
  { x: 4, y: 8, w: 56, h: 5 },
  { x: 6, y: 15, w: 52, h: 3 },
  { x: 7.3, y: 20, w: 3.2, h: 32 },
  { x: 13.9, y: 20, w: 3.2, h: 32 },
  { x: 20.5, y: 20, w: 3.2, h: 32 },
  { x: 27.1, y: 20, w: 3.2, h: 32 },
  { x: 33.7, y: 20, w: 3.2, h: 32 },
  { x: 40.3, y: 20, w: 3.2, h: 32 },
  { x: 46.9, y: 20, w: 3.2, h: 32 },
  { x: 53.5, y: 20, w: 3.2, h: 32 },
  { x: 4, y: 54, w: 56, h: 3 },
];

export const COLONNE_4: Rett[] = [
  { x: 4, y: 10, w: 56, h: 8 },
  { x: 7.5, y: 22, w: 7, h: 30 },
  { x: 21.5, y: 22, w: 7, h: 30 },
  { x: 35.5, y: 22, w: 7, h: 30 },
  { x: 49.5, y: 22, w: 7, h: 30 },
  { x: 4, y: 54, w: 56, h: 4 },
];

export function rettSvg(r: Rett): string {
  return `<rect x="${r.x}" y="${r.y}" width="${r.w}" height="${r.h}"/>`;
}

// Frammento SVG (solo i rettangoli, in un <g> colorato), usato anche dal lockup.
export function marchioGruppo(variante: 8 | 4, colore: string): string {
  const rr = variante === 8 ? COLONNE_8 : COLONNE_4;
  return `<g fill="${colore}">${rr.map(rettSvg).join("")}</g>`;
}

// SVG autonomo. Con `sfondo` un rettangolo 64x64 di quel colore sta dietro.
export function marchioSvg(variante: 8 | 4, colore: string, sfondo?: string): string {
  const bg = sfondo ? `<rect x="0" y="0" width="64" height="64" fill="${sfondo}"/>` : "";
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">${bg}${marchioGruppo(variante, colore)}</svg>\n`;
}
