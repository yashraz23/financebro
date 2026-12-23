// Where to go after signing in. Only a fixed list of app paths is accepted, never a URL from the
// address bar as typed: "/\evil.example", "//evil.example", tabs and encoded variants all slip past
// a simple "starts with /" check, so this compares the parsed result instead.
const ALLOWED = [/^\/join$/, /^\/splits$/, /^\/splits\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/];

export function safeNext(next: string | null | undefined, origin: string): string | null {
  if (!next || next.length > 200) return null;
  if (/[\\\u0000-\u001f\u007f]/.test(next) || /%(5c|0[0-9a-f]|1[0-9a-f]|7f)/i.test(next)) return null;
  let url: URL;
  try {
    url = new URL(next, origin);
  } catch {
    return null;
  }
  if (url.origin !== origin) return null;
  return ALLOWED.some((re) => re.test(url.pathname)) ? url.pathname : null;
}

/** The `next` query parameter of the current page, made safe. Browser only. */
export function nextFromLocation(): string | null {
  if (typeof window === "undefined") return null;
  return safeNext(new URLSearchParams(window.location.search).get("next"), window.location.origin);
}
