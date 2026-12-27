import { describe, expect, it } from "vitest";
import { safeNext } from "./safe-next";

const ORIGIN = "https://app.example";

describe("safeNext", () => {
  it("accepts the join page and group pages", () => {
    expect(safeNext("/join", ORIGIN)).toBe("/join");
    expect(safeNext("/splits", ORIGIN)).toBe("/splits");
    expect(safeNext("/splits/0b5d6a1e-3c2f-4a8b-9d7e-1f2a3b4c5d6e", ORIGIN)).toBe(
      "/splits/0b5d6a1e-3c2f-4a8b-9d7e-1f2a3b4c5d6e",
    );
  });

  it("drops any query or fragment", () => {
    expect(safeNext("/join?x=1#token", ORIGIN)).toBe("/join");
  });

  it.each([
    "//evil.example",
    "/\\evil.example",
    "/%5Cevil.example",
    "/%5cevil.example",
    "/\t/evil.example",
    "/%09/evil.example",
    "https:evil.example",
    "https://evil.example/join",
    "javascript:alert(1)",
    "/joinx",
    "/join/extra",
    "/splits/not-a-uuid",
    "/",
    "",
  ])("refuses %j", (next) => {
    expect(safeNext(next, ORIGIN)).toBeNull();
  });

  it("refuses nothing at all", () => {
    expect(safeNext(null, ORIGIN)).toBeNull();
    expect(safeNext(undefined, ORIGIN)).toBeNull();
  });
});
