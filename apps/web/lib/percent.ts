// Percentages for splits are sent as basis points (25% = 2500) and turned from text with string
// operations, never floats (SPEC §2 rule 1). The API does the split itself.

/** "33.33" or "33.33%" -> 3333; "25" -> 2500; anything unclear -> null. */
export function percentToBasisPoints(text: string): number | null {
  const match = /^\s*(\d{1,3})(?:\.(\d{1,2}))?\s*%?\s*$/.exec(text);
  if (!match) return null;
  const [, whole, fraction = ""] = match;
  const value = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
  return value > 10000 ? null : value;
}

/** 3333 -> "33.33"; 2500 -> "25". */
export function basisPointsToPercent(bp: number): string {
  const whole = Math.trunc(bp / 100);
  const rest = String(bp % 100).padStart(2, "0").replace(/0+$/, "");
  return rest ? `${whole}.${rest}` : String(whole);
}
