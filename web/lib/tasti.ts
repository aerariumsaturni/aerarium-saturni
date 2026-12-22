// Scorciatoie da tastiera della UI v3: «/» = cerca (CASSA), CTRL+K = console chat.

export function eCtrlK(e: { key: string; ctrlKey: boolean; metaKey: boolean }): boolean {
  return (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k";
}

// Vero se il tasto arriva mentre si scrive in un campo: allora «/» non ruba il focus.
export function staScrivendo(t: { tagName?: string; isContentEditable?: boolean } | null): boolean {
  if (!t || typeof t.tagName !== "string") return false;
  return !!t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName);
}

export function eSlashCerca(e: { key: string; ctrlKey: boolean; metaKey: boolean; target: unknown }): boolean {
  return e.key === "/" && !e.ctrlKey && !e.metaKey && !staScrivendo(e.target as { tagName?: string });
}
