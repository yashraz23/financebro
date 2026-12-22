// Display and input helpers for money. No money math happens here (SPEC §2 rule 1): amounts arrive
// from the API as integer minor units and are only formatted; typed amounts are turned into minor
// units with string operations, never floats.

const LOCALE = "en";

export function fractionDigits(currency: string): number {
  try {
    return new Intl.NumberFormat(LOCALE, { style: "currency", currency }).resolvedOptions().maximumFractionDigits ?? 2;
  } catch {
    return 2;
  }
}

/** 114000 USD -> "$1,140.00"; with whole: true -> "$1,140". */
export function formatMinor(
  minor: number,
  currency: string,
  opts: { whole?: boolean; signed?: boolean } = {},
): string {
  const digits = fractionDigits(currency);
  const shown = opts.whole ? 0 : digits;
  return new Intl.NumberFormat(LOCALE, {
    style: "currency",
    currency,
    minimumFractionDigits: shown,
    maximumFractionDigits: shown,
    signDisplay: opts.signed ? "exceptZero" : "auto",
  }).format(minor / 10 ** digits);
}

/** "about $1,140" for balances the app can't be sure of (SPEC §6). */
export function formatAbout(minor: number, currency: string): string {
  return `about ${formatMinor(minor, currency, { whole: true })}`;
}

/**
 * "$23.40" / "23.4" / "1,234" -> integer minor units, or null if it isn't a clear amount.
 * More decimal places than the currency allows is refused, not rounded (SPEC §2 rule 8).
 */
export function parseAmountToMinor(
  text: string,
  currency: string,
  opts: { allowNegative?: boolean } = {},
): number | null {
  // Balances can be negative (an overdrawn account); purchases and bills never are.
  const trimmed = text.trim();
  const minuses = (trimmed.match(/[-−]/g) ?? []).length;
  const firstDigit = trimmed.search(/\d/);
  // At most one minus, and only before the first digit ("-45", "-$45", "$-45"); "45-" or "4-5" is
  // not a clear amount.
  if (minuses > 1 || (minuses === 1 && (firstDigit === -1 || trimmed.search(/[-−]/) > firstDigit))) return null;
  if (minuses === 1 && !opts.allowNegative) return null;
  const negative = minuses === 1;
  const cleaned = trimmed.replace(/[-−]/g, "").replace(/^[^\d]+/, "").replace(/[^\d.,]+$/, "").replace(/,/g, "");
  const match = /^(\d+)(?:\.(\d+))?$/.exec(cleaned);
  if (!match) return null;
  const digits = fractionDigits(currency);
  const [, whole, fraction = ""] = match;
  if (fraction.length > digits) return null;
  const value = Number(whole + fraction.padEnd(digits, "0"));
  if (!Number.isSafeInteger(value)) return null;
  return negative ? -value : value;
}

/** 2340 USD -> "23.40" for an editable input (string operations only, no float division). */
export function minorToInput(minor: number, currency: string): string {
  const digits = fractionDigits(currency);
  const text = String(Math.abs(Math.trunc(minor))).padStart(digits + 1, "0");
  return digits === 0 ? text : `${text.slice(0, -digits)}.${text.slice(-digits)}`;
}
