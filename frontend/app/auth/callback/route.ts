import { NextRequest, NextResponse } from "next/server";
import {
  DEFAULT_AUTHENTICATED_PATH,
  getSafeNextPath,
} from "../../lib/auth-redirect";
import { isSupabaseConfigured } from "../../lib/supabase/env";
import { createClient } from "../../lib/supabase/server";

export async function GET(request: NextRequest) {
  const { searchParams, origin } = request.nextUrl;
  const code = searchParams.get("code");
  const next = getSafeNextPath(
    searchParams.get("next"),
    DEFAULT_AUTHENTICATED_PATH
  );

  if (!isSupabaseConfigured()) {
    return NextResponse.redirect(
      `${origin}/login?error=auth_not_configured&next=${encodeURIComponent(next)}`
    );
  }

  if (!code) {
    return NextResponse.redirect(
      `${origin}/login?error=missing_auth_code&next=${encodeURIComponent(next)}`
    );
  }

  const supabase = await createClient();
  const { error } = await supabase.auth.exchangeCodeForSession(code);

  if (error) {
    return NextResponse.redirect(
      `${origin}/login?error=auth_callback_failed&next=${encodeURIComponent(next)}`
    );
  }

  const forwardedHost = request.headers.get("x-forwarded-host")?.trim();
  const isLocalEnv = process.env.NODE_ENV === "development";

  if (!isLocalEnv && forwardedHost) {
    const rawProto = request.headers
      .get("x-forwarded-proto")
      ?.split(",")[0]
      ?.trim();
    const proto =
      rawProto === "http" || rawProto === "https" ? rawProto : "https";
    return NextResponse.redirect(`${proto}://${forwardedHost}${next}`);
  }

  return NextResponse.redirect(`${origin}${next}`);
}
