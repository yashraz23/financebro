"use client";

import { useCallback, useEffect, useRef, useState } from "react";

// Cloudflare Turnstile on the sign-in, sign-up and demo forms (SPEC §9 "block signup bots"). Supabase
// checks the token, so skipping this page doesn't skip the check. Off when no site key is set (local).
const SITE_KEY = process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY;
const SRC = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";

type Turnstile = {
  render: (el: HTMLElement, options: Record<string, unknown>) => string;
  reset: (id: string) => void;
  remove: (id: string) => void;
};
const turnstile = () => (window as unknown as { turnstile?: Turnstile }).turnstile;

let loading: Promise<void> | null = null;
function load(): Promise<void> {
  loading ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = SRC;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      loading = null;
      reject(new Error("captcha didn't load"));
    };
    document.head.append(script);
  });
  return loading;
}

export const CAPTCHA_FIRST = "Finish the \u201cI'm not a robot\u201d check first. If it isn't showing, reload the page.";

/** `take()` gives the token for one request (a token works once) and asks for a new one; null
 * means the visitor hasn't passed the check yet; undefined means it's off. */
export function useCaptcha(shown = true) {
  const box = useRef<HTMLDivElement>(null);
  const id = useRef<string | null>(null);
  const token = useRef<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!SITE_KEY || !shown) return;
    let gone = false;
    load()
      .then(() => {
        if (gone || !box.current || id.current) return;
        id.current = turnstile()!.render(box.current, {
          sitekey: SITE_KEY,
          callback: (t: string) => (token.current = t),
          "expired-callback": () => (token.current = null),
          "error-callback": () => (token.current = null),
        });
      })
      .catch(() => setFailed(true));
    return () => {
      gone = true;
      if (id.current) turnstile()?.remove(id.current);
      id.current = null;
    };
  }, [shown]);

  const take = useCallback((): string | null | undefined => {
    if (!SITE_KEY) return undefined;
    const t = token.current;
    token.current = null;
    if (t && id.current) turnstile()?.reset(id.current);
    return t;
  }, []);

  const widget = SITE_KEY ? (
    <div>
      <div ref={box} />
      {failed && <p role="alert">The robot check didn&apos;t load. Turn off any blocker for this page and reload.</p>}
    </div>
  ) : null;
  return { take, widget };
}
