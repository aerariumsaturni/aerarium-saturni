// Helper dei test sui temi (non e' un test: il glob di npm test e' tests/*.test.mjs).
// Lettura dei token di theme.css / tokens.css, contrasto WCAG 2.x, distanza di colore.

export function leggiTemi(css) {
  const temi = {};
  for (const m of css.matchAll(/:root\[data-theme="(\w+)"\][^{]*\{([^}]*)\}/g)) {
    const vars = {};
    for (const d of m[2].matchAll(/--([\w-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;/g)) {
      vars[d[1]] = d[2].toLowerCase();
    }
    temi[m[1]] = vars;
  }
  return temi;
}

const canali = (hex) => {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
};
const lineare = (c) => {
  const s = c / 255;
  return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
};

function lum(hex) {
  const ch = canali(hex).map(lineare);
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
}
export function contrasto(a, b) {
  const [x, y] = [lum(a), lum(b)];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

// sRGB -> XYZ (D65) -> Lab
export function lab(hex) {
  const [r, g, b] = canali(hex).map(lineare);
  const X = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047;
  const Y = 0.2126729 * r + 0.7151522 * g + 0.072175 * b;
  const Z = (0.0193339 * r + 0.119192 * g + 0.9503041 * b) / 1.08883;
  const f = (t) => (t > 216 / 24389 ? Math.cbrt(t) : (24389 / 27 * t + 16) / 116);
  const [fx, fy, fz] = [f(X), f(Y), f(Z)];
  return [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)];
}
// CIE76: distanza euclidea in Lab
export function deltaE(a, b) {
  const [x, y] = [lab(a), lab(b)];
  return Math.hypot(...x.map((v, i) => v - y[i]));
}
