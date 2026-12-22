import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { brand } from "./brand";

describe("brand", () => {
  it("comes from the repo-root brand.json", () => {
    const raw = JSON.parse(readFileSync(new URL("../../../brand.json", import.meta.url), "utf8"));
    expect(brand.name).toBe(raw.name);
    expect(brand.shortName).toBe(raw.short_name);
    expect(brand.tagline).toBe(raw.tagline);
  });

  it("has a usable name", () => {
    expect(brand.name.trim().length).toBeGreaterThan(0);
  });
});
