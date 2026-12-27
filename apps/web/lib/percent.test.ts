import { describe, expect, it } from "vitest";
import { basisPointsToPercent, percentToBasisPoints } from "./percent";

describe("percentToBasisPoints", () => {
  it.each([
    ["25", 2500],
    ["33.33", 3333],
    ["33.3", 3330],
    ["0.5%", 50],
    ["100", 10000],
    [" 12.5 % ", 1250],
  ])("%j -> %d", (text, bp) => {
    expect(percentToBasisPoints(text)).toBe(bp);
  });

  it.each(["", "abc", "33.333", "101", "-5", "1,5", "1e2"])("refuses %j", (text) => {
    expect(percentToBasisPoints(text)).toBeNull();
  });
});

describe("basisPointsToPercent", () => {
  it("shows the shortest exact form", () => {
    expect(basisPointsToPercent(3333)).toBe("33.33");
    expect(basisPointsToPercent(2500)).toBe("25");
    expect(basisPointsToPercent(1250)).toBe("12.5");
    expect(basisPointsToPercent(5)).toBe("0.05");
  });
});
