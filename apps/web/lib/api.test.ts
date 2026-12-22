import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, WAKING, apiGet } from "./api";

// SPEC §11: a sleeping free-tier API must show "Waking up", not an error.
describe("apiGet", () => {
  afterEach(() => vi.unstubAllGlobals());

  const respond = (status: number, body: unknown = {}) =>
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status })));

  it.each([502, 503, 504])("treats %i while the server starts as waking up", async (status) => {
    respond(status);
    await expect(apiGet("/runway", "token")).rejects.toMatchObject({ status: null, message: WAKING });
  });

  it("treats a timeout or network failure as waking up", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new DOMException("timed out", "TimeoutError"))));
    await expect(apiGet("/runway", "token")).rejects.toMatchObject({ status: null });
  });

  it("keeps real errors as they are", async () => {
    respond(404, { detail: "Account not found." });
    const error = await apiGet("/accounts/x", "token").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 404, message: "Account not found." });
  });

  it("sends reads with a timeout so a sleeping server can't hang the page", async () => {
    const fetchMock = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await apiGet("/runway", "token");
    const init = (fetchMock.mock.calls[0] as unknown[])[1] as RequestInit;
    expect(init.signal).toBeInstanceOf(AbortSignal);
  });
});
