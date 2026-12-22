import { describe, expect, it } from "vitest";
import { checkSource, MAX_PIXELS, MAX_SOURCE_BYTES, PrepError, targetSize } from "./image-prep";

describe("targetSize", () => {
  it("leaves phone screenshots alone", () => {
    expect(targetSize(1290, 2796)).toEqual({ width: 1290, height: 2796 });
  });
  it("scales big photos to 12 megapixels, keeping the shape", () => {
    const { width, height } = targetSize(6000, 4000);
    expect(width * height).toBeLessThanOrEqual(MAX_PIXELS);
    expect(width / height).toBeCloseTo(1.5, 2);
  });
  it("keeps tall scrolling screenshots at full width when they fit", () => {
    expect(targetSize(1080, 9000)).toEqual({ width: 1080, height: 9000 });
  });
});

describe("checkSource", () => {
  it("refuses files over 10 MB and files that aren't images", () => {
    expect(() => checkSource(new Blob([new Uint8Array(MAX_SOURCE_BYTES + 1)], { type: "image/png" }))).toThrow(PrepError);
    expect(() => checkSource(new Blob(["%PDF"], { type: "application/pdf" }))).toThrow(PrepError);
    expect(() => checkSource(new Blob(["x"], { type: "image/png" }))).not.toThrow();
  });
});
