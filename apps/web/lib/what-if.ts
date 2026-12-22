// "Bend the line" (SPEC §8): read "$400 flight, March 3" into an amount, a date and a label.
// Only parsing happens here; the API's money core computes the bent forecast.
import { parseAmountToMinor } from "./money";

export type WhatIf = { amountMinor: number; date: string; label: string };
export type WhatIfResult = { ok: true; value: WhatIf } | { ok: false; error: string };

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];

function iso(d: Date): string {
  return d.toISOString().slice(0, 10);
}

function utcDate(y: number, m: number, d: number): Date | null {
  const date = new Date(Date.UTC(y, m, d));
  return date.getUTCMonth() === m && date.getUTCDate() === d ? date : null;
}

/** The next date on or after `from` for month/day (this year or next). */
function nextMonthDay(from: Date, month: number, day: number): Date | null {
  const year = from.getUTCFullYear();
  const thisYear = utcDate(year, month, day);
  if (thisYear && thisYear >= from) return thisYear;
  return utcDate(year + 1, month, day);
}

function monthIndex(word: string): number {
  return MONTHS.indexOf(word.slice(0, 3).toLowerCase());
}

/** `today` is the user's local date as YYYY-MM-DD (from the API's Runway). */
export function parseWhatIf(text: string, today: string, currency: string, days = 35): WhatIfResult {
  const input = text.trim();
  if (!input) return { ok: false, error: "Type an amount and a date, like “$400 flight, March 3”." };
  const base = new Date(`${today}T00:00:00Z`);
  const tomorrow = new Date(base.getTime() + 86_400_000);
  let rest = input;
  let date: Date | null = null;

  const take = (re: RegExp, toDate: (m: RegExpExecArray) => Date | null) => {
    if (date) return;
    const m = re.exec(rest);
    if (!m) return;
    const d = toDate(m);
    if (d) {
      date = d;
      rest = (rest.slice(0, m.index) + " " + rest.slice(m.index + m[0].length)).trim();
    }
  };

  take(/\b(\d{4})-(\d{2})-(\d{2})\b/, (m) => utcDate(+m[1], +m[2] - 1, +m[3]));
  take(/\bin\s+(\d{1,2})\s+days?\b/i, (m) => new Date(base.getTime() + +m[1] * 86_400_000));
  take(/\btomorrow\b/i, () => tomorrow);
  take(/\b([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b/i, (m) =>
    monthIndex(m[1]) >= 0 ? nextMonthDay(tomorrow, monthIndex(m[1]), +m[2]) : null,
  );
  take(/\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]{3,9})\b/i, (m) =>
    monthIndex(m[2]) >= 0 ? nextMonthDay(tomorrow, monthIndex(m[2]), +m[1]) : null,
  );
  take(/\b(\d{1,2})\/(\d{1,2})\b/, (m) => nextMonthDay(tomorrow, +m[1] - 1, +m[2]));

  const amountMatch = /[$€£¥₹]?\s?\d[\d,]*(?:\.\d+)?/.exec(rest);
  if (!amountMatch) return { ok: false, error: "Add an amount, like “$400”." };
  const amountMinor = parseAmountToMinor(amountMatch[0], currency);
  if (!amountMinor) return { ok: false, error: "That amount doesn't look right. Try “$400” or “23.40”." };
  if (!date) return { ok: false, error: "Add a date, like “March 3” or “in 12 days”." };

  const chosen: Date = date;
  const last = new Date(base.getTime() + days * 86_400_000);
  if (chosen < tomorrow || chosen > last) {
    return { ok: false, error: `Pick a date between tomorrow and ${iso(last)}.` };
  }
  const label = (rest.slice(0, amountMatch.index) + " " + rest.slice(amountMatch.index + amountMatch[0].length))
    .replace(/[,;]+/g, " ")
    .replace(/\b(on|for|a|an)\b/gi, " ")
    .replace(/\s+/g, " ")
    .trim();
  return { ok: true, value: { amountMinor, date: iso(chosen), label: label || "purchase" } };
}
