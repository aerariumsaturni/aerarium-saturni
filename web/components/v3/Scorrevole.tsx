"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

// Contenitore a scorrimento orizzontale con INDIZIO: quando il
// contenuto e' piu' largo del contenitore, il bordo dal lato in cui resta altro da
// vedere sfuma (mask-image, nessun colore cablato: vale per entrambi i temi). Se tutto ci
// sta non c'e' sfumatura. Misura con ResizeObserver + evento scroll; prima del mount
// nessuna sfumatura (il contenuto resta comunque scorrevole).
export default function Scorrevole({
  children,
  className = "",
  as = "div",
  ...rest
}: {
  children: ReactNode;
  className?: string;
  as?: "div" | "nav";
  "aria-label"?: string;
}) {
  const ref = useRef<HTMLElement | null>(null);
  const [lati, setLati] = useState<"" | "dx" | "sx" | "entrambi">("");

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const misura = () => {
      const resto = el.scrollWidth - el.clientWidth - el.scrollLeft;
      const dx = resto > 1;
      const sx = el.scrollLeft > 1;
      setLati(dx && sx ? "entrambi" : dx ? "dx" : sx ? "sx" : "");
    };
    misura();
    const ro = new ResizeObserver(misura);
    ro.observe(el);
    if (el.firstElementChild) ro.observe(el.firstElementChild);
    el.addEventListener("scroll", misura, { passive: true });
    return () => {
      ro.disconnect();
      el.removeEventListener("scroll", misura);
    };
  }, []);

  const Tag = as;
  return (
    <Tag
      ref={ref as never}
      data-sfuma={lati || undefined}
      className={"scorrevole overflow-x-auto " + className}
      {...rest}
    >
      {children}
    </Tag>
  );
}
