import "server-only";

import { apiUrl } from "@/lib/env";

export type Profile = {
  user_id: string;
  email: string | null;
  country: string | null;
  home_currency: string | null;
  time_zone: string | null;
  buffer_minor: number;
};

export type Account = {
  id: string;
  name: string;
  type: "checking" | "savings" | "cash" | "credit_card" | "loan";
  currency: string;
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number | null,
  ) {
    super(message);
  }
}

/** GET from the API as the signed-in user. The API, not this app, decides what they can see. */
export async function apiGet<T>(path: string, accessToken: string): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${apiUrl()}${path}`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      cache: "no-store",
    });
  } catch {
    throw new ApiError("We couldn't reach the server. It may be waking up; try again in a minute.", null);
  }
  if (!res.ok) throw new ApiError(`The server answered ${res.status}.`, res.status);
  return (await res.json()) as T;
}
