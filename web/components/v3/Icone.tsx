// Icone in linea per l'interfaccia: tratto quadrato e giunti vivi, come gli angoli del
// resto (nessun raggio). Colore e spessore dal testo circostante (currentColor).

const COMUNI = {
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.75,
  strokeLinecap: "butt",
  strokeLinejoin: "miter",
  "aria-hidden": true,
  focusable: false,
} as const;

export function Ingranaggio({ size = 18 }: { size?: number }) {
  return (
    <svg {...COMUNI} width={size} height={size}>
      <circle cx="12" cy="12" r="5.25" />
      <circle cx="12" cy="12" r="1.75" />
      <path d="M12 2.5v4M12 17.5v4M2.5 12h4M17.5 12h4M5.3 5.3l2.8 2.8M15.9 15.9l2.8 2.8M18.7 5.3l-2.8 2.8M8.1 15.9l-2.8 2.8" strokeWidth={3} />
    </svg>
  );
}

export function Occhio({ size = 18 }: { size?: number }) {
  return (
    <svg {...COMUNI} width={size} height={size}>
      <path d="M2 12s3.5-6.5 10-6.5S22 12 22 12s-3.5 6.5-10 6.5S2 12 2 12z" />
      <rect x="9.75" y="9.75" width="4.5" height="4.5" />
    </svg>
  );
}

export function OcchioBarrato({ size = 18 }: { size?: number }) {
  return (
    <svg {...COMUNI} width={size} height={size}>
      <path d="M2 12s3.5-6.5 10-6.5S22 12 22 12s-3.5 6.5-10 6.5S2 12 2 12z" />
      <path d="M4 20L20 4" />
    </svg>
  );
}
