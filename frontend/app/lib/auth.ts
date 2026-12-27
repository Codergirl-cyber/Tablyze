import type { Session, User } from "@supabase/supabase-js";
import { redirect } from "next/navigation";
import { isSupabaseConfigured } from "./supabase/env";
import { createClient } from "./supabase/server";

export type ServerAuthSession = {
  user: User;
  session: Session;
  accessToken: string;
};

/**
 * Retrieve and verify the current server-side Supabase session and access token.
 * Returns null when unauthenticated or when Supabase Auth env vars are not configured.
 */
export async function getServerSession(): Promise<ServerAuthSession | null> {
  if (!isSupabaseConfigured()) {
    return null;
  }

  const supabase = await createClient();
  const {
    data: { user },
    error: userError,
  } = await supabase.auth.getUser();

  if (userError || !user) {
    return null;
  }

  const {
    data: { session },
    error: sessionError,
  } = await supabase.auth.getSession();

  if (sessionError || !session?.access_token) {
    return null;
  }

  return {
    user,
    session,
    accessToken: session.access_token,
  };
}

/**
 * Return the current verified user's JWT access token, or null if signed out.
 */
export async function getServerAccessToken(): Promise<string | null> {
  const auth = await getServerSession();
  return auth?.accessToken ?? null;
}

/**
 * Require a verified server-side session or redirect to /login.
 */
export async function requireServerSession(
  nextPath: string = "/dashboard"
): Promise<ServerAuthSession> {
  const auth = await getServerSession();
  if (!auth) {
    redirect(`/login?next=${encodeURIComponent(nextPath)}`);
  }
  return auth;
}
