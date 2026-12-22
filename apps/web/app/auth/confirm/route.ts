import type { EmailOtpType } from "@supabase/supabase-js";
import { NextResponse, type NextRequest } from "next/server";
import { createClient } from "@/lib/supabase/server";

// Confirmation links carry a token_hash (see scripts/gen-email-templates.mjs), so they work even
// when opened in a different browser from the one that signed up.
export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const tokenHash = searchParams.get("token_hash");
  const type = searchParams.get("type") as EmailOtpType | null;
  const target = request.nextUrl.clone();
  target.search = "";

  if (tokenHash && type) {
    const supabase = await createClient();
    const { error } = await supabase.auth.verifyOtp({ type, token_hash: tokenHash });
    if (!error) {
      target.pathname = "/";
      return NextResponse.redirect(target);
    }
  }
  target.pathname = "/login";
  target.searchParams.set("confirm", "failed");
  return NextResponse.redirect(target);
}
