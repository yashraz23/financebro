import { describe, expect, it } from "vitest";
import { formatAbout, formatMinor, minorToInput, parseAmountToMinor } from "./money";
import { parseWhatIf } from "./what-if";

describe("formatMinor", () => {
  it("formats minor units for 2-, 0- and 3-decimal currencies", () => {
    expect(formatMinor(114000, "USD")).toBe("$1,140.00");
    expect(formatMinor(114000, "USD", { whole: true })).toBe("$1,140");
    expect(formatMinor(100, "JPY")).toBe("¥100");
    expect(formatMinor(1234, "KWD")).toContain("1.234");
    expect(formatMinor(-3000, "USD")).toBe("-$30.00");
    expect(formatAbout(213000, "EUR")).toBe("about €2,130");
  });
});

describe("parseAmountToMinor", () => {
  it("reads typed amounts without floats", () => {
    expect(parseAmountToMinor("$23.40", "USD")).toBe(2340);
    expect(parseAmountToMinor("23.4", "USD")).toBe(2340);
    expect(parseAmountToMinor("1,234", "USD")).toBe(123400);
    expect(parseAmountToMinor("0.1", "USD")).toBe(10);
    expect(parseAmountToMinor("100", "JPY")).toBe(100);
  });
  it("accepts a negative balance only when asked", () => {
    expect(parseAmountToMinor("-45.10", "USD", { allowNegative: true })).toBe(-4510);
    expect(parseAmountToMinor("-$45", "USD", { allowNegative: true })).toBe(-4500);
    expect(parseAmountToMinor("$-45", "USD", { allowNegative: true })).toBe(-4500);
    expect(parseAmountToMinor("-45", "USD")).toBeNull();
    for (const unclear of ["45-", "4-5", "1-000", "--45"]) {
      expect(parseAmountToMinor(unclear, "USD", { allowNegative: true })).toBeNull();
    }
  });
  it("refuses unclear amounts instead of guessing", () => {
    expect(parseAmountToMinor("12.345", "USD")).toBeNull();
    expect(parseAmountToMinor("abc", "USD")).toBeNull();
    expect(parseAmountToMinor("1.5", "JPY")).toBeNull();
  });
});

describe("parseWhatIf", () => {
  const today = "2026-12-22";
  it("reads the spec's example", () => {
    expect(parseWhatIf("$400 flight, January 3", today, "USD")).toEqual({
      ok: true,
      value: { amountMinor: 40000, date: "2027-01-03", label: "flight" },
    });
  });
  it("reads other date shapes", () => {
    expect(parseWhatIf("concert tickets 120 in 12 days", today, "USD")).toMatchObject({
      ok: true,
      value: { amountMinor: 12000, date: "2027-01-03", label: "concert tickets" },
    });
    expect(parseWhatIf("$45.50 dinner tomorrow", today, "USD")).toMatchObject({
      value: { amountMinor: 4550, date: "2026-12-23" },
    });
    expect(parseWhatIf("2027-01-10 new tyres $380", today, "USD")).toMatchObject({
      value: { amountMinor: 38000, date: "2027-01-10" },
    });
    expect(parseWhatIf("5 Jan gift €60", today, "EUR")).toMatchObject({
      value: { amountMinor: 6000, date: "2027-01-05" },
    });
  });
  it("explains what's missing or out of range", () => {
    expect(parseWhatIf("flight March 3", today, "USD")).toMatchObject({ ok: false });
    expect(parseWhatIf("$400 flight", today, "USD")).toMatchObject({ ok: false });
    const far = parseWhatIf("$400 flight March 3", today, "USD");
    expect(far.ok).toBe(false);
    if (!far.ok) expect(far.error).toContain("between tomorrow");
  });
});

describe("minorToInput", () => {
  it("writes minor units as a plain decimal", () => {
    expect(minorToInput(2340, "USD")).toBe("23.40");
    expect(minorToInput(5, "USD")).toBe("0.05");
    expect(minorToInput(1234, "JPY")).toBe("1234");
    expect(minorToInput(1234, "KWD")).toBe("1.234");
    expect(parseAmountToMinor(minorToInput(12345678, "INR"), "INR")).toBe(12345678);
  });
});
