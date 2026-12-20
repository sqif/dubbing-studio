import type { Language } from "./api";

/**
 * Static copy of `GET /api/languages`, used until (or if) the server answers.
 * Keep identical to docs/API_CONTRACT.md.
 */
export const LANGUAGES: readonly Language[] = [
  { code: "ar", name: "Arabic", native: "العربية", rtl: true },
  { code: "fr", name: "French", native: "Français", rtl: false },
  { code: "ru", name: "Russian", native: "Русский", rtl: false },
  { code: "es", name: "Spanish", native: "Español", rtl: false },
  { code: "en", name: "English", native: "English", rtl: false },
];

/** Right-to-left languages a source video might be in (not only the five targets). */
const RTL_CODES: ReadonlySet<string> = new Set([
  "ar",
  "arc",
  "ckb",
  "dv",
  "fa",
  "he",
  "iw",
  "ps",
  "sd",
  "syr",
  "ug",
  "ur",
  "yi",
]);

/** "pt-BR" -> "pt" */
function primarySubtag(code: string): string {
  return code.trim().toLowerCase().split(/[-_]/)[0] ?? "";
}

export function findLanguage(code: string | null | undefined): Language | undefined {
  if (!code) return undefined;
  const base = primarySubtag(code);
  return LANGUAGES.find((language) => language.code === base);
}

export function isRtlLanguage(code: string | null | undefined): boolean {
  if (!code) return false;
  const known = findLanguage(code);
  if (known) return known.rtl;
  return RTL_CODES.has(primarySubtag(code));
}

export function textDirection(code: string | null | undefined): "rtl" | "ltr" {
  return isRtlLanguage(code) ? "rtl" : "ltr";
}

/** English name of any language code ("de" -> "German"), falling back to the code itself. */
export function languageName(code: string | null | undefined): string {
  if (!code) return "Unknown";
  const known = findLanguage(code);
  if (known) return known.name;
  try {
    const names = new Intl.DisplayNames(["en"], { type: "language" });
    const name = names.of(code);
    if (name && name.toLowerCase() !== code.toLowerCase()) return name;
  } catch {
    // Invalid or unknown code: fall through.
  }
  return code.toUpperCase();
}
