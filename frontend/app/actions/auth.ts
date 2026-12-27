"use server";

import { headers } from "next/headers";
import { redirect } from "next/navigation";
import {
  DEFAULT_AUTHENTICATED_PATH,
  getSafeNextPath,
} from "../lib/auth-redirect";
import { isSupabaseConfigured } from "../lib/supabase/env";
import { createClient } from "../lib/supabase/server";

export type AuthFormState = {
  error?: string;
  message?: string;
};

async function getRequestOrigin(): Promise<string | null> {
  const headerList = await headers();
  const origin = headerList.get("origin")?.trim();
  if (origin) {
    try {
      const parsed = new URL(origin);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.origin;
      }
    } catch {
      // Fall through to forwarded/host headers.
    }
  }

  const host = (
    headerList.get("x-forwarded-host") || headerList.get("host")
  )?.trim();
  if (!host) {
    return null;
  }

  const rawProto = headerList.get("x-forwarded-proto")?.split(",")[0]?.trim();
  const proto = rawProto === "https" || rawProto === "http" ? rawProto : "http";
  return `${proto}://${host}`;
}

function readCredentials(formData: FormData): {
  email: string;
  password: string;
  next: string;
} {
  const rawEmail = formData.get("email");
  const rawPassword = formData.get("password");
  const rawNext = formData.get("next");

  return {
    email: typeof rawEmail === "string" ? rawEmail.trim() : "",
    password: typeof rawPassword === "string" ? rawPassword : "",
    next: getSafeNextPath(
      typeof rawNext === "string" ? rawNext : null,
      DEFAULT_AUTHENTICATED_PATH
    ),
  };
}

export async function login(
  _prevState: AuthFormState,
  formData: FormData
): Promise<AuthFormState> {
  const { email, password, next } = readCredentials(formData);

  if (!email || !password) {
    return { error: "Enter both your email address and password." };
  }

  if (!isSupabaseConfigured()) {
    return {
      error:
        "Supabase authentication is not configured yet. Set NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY.",
    };
  }

  const supabase = await createClient();
  const { error } = await supabase.auth.signInWithPassword({
    email,
    password,
  });

  if (error) {
    return { error: error.message || "Could not sign in. Please try again." };
  }

  redirect(next);
}

export async function signup(
  _prevState: AuthFormState,
  formData: FormData
): Promise<AuthFormState> {
  const { email, password, next } = readCredentials(formData);

  if (!email || !password) {
    return { error: "Enter both your email address and password." };
  }

  if (password.length < 6) {
    return { error: "Password must be at least 6 characters long." };
  }

  if (!isSupabaseConfigured()) {
    return {
      error:
        "Supabase authentication is not configured yet. Set NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY.",
    };
  }

  const origin = await getRequestOrigin();
  const emailRedirectTo = origin
    ? `${origin}/auth/callback?next=${encodeURIComponent(next)}`
    : undefined;

  const supabase = await createClient();
  const { data, error } = await supabase.auth.signUp({
    email,
    password,
    options: emailRedirectTo ? { emailRedirectTo } : undefined,
  });

  if (error) {
    return {
      error: error.message || "Could not create your account. Please try again.",
    };
  }

  if (data.session) {
    redirect(next);
  }

  return {
    message:
      "Account created. Check your email for a confirmation link before signing in.",
  };
}

export async function signOut(): Promise<void> {
  if (isSupabaseConfigured()) {
    const supabase = await createClient();
    await supabase.auth.signOut();
  }

  redirect("/");
}
