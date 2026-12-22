import { COLONNE_4, COLONNE_8 } from "@/lib/marchio";

// Marchio nell'header: stessi rettangoli dei loghi SVG, colore dal testo
// circostante (currentColor), così segue i temi senza hex nei componenti.
export default function Marchio({
  colonne,
  size,
  className,
}: {
  colonne: 8 | 4;
  size: number;
  className?: string;
}) {
  const rr = colonne === 8 ? COLONNE_8 : COLONNE_4;
  return (
    <svg
      viewBox="0 0 64 64"
      width={size}
      height={size}
      fill="currentColor"
      aria-hidden="true"
      className={className}
    >
      {rr.map((r) => (
        <rect key={`${r.x}-${r.y}`} x={r.x} y={r.y} width={r.w} height={r.h} />
      ))}
    </svg>
  );
}
