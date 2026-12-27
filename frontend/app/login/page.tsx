import { redirect } from "next/navigation";
import AuthForm from "../components/AuthForm";
import { getServerSession } from "../lib/auth";
import {
  DEFAULT_AUTHENTICATED_PATH,
  getSafeNextPath,
} from "../lib/auth-redirect";
import { isSupabaseConfigured } from "../lib/supabase/env";

const ERROR_MESSAGES: Record<string, string> = {
  auth_not_configured:
    "Supabase authentication is not configured in this environment.",
  missing_auth_code:
    "The authentication link is missing a verification code. Please try again.",
  auth_callback_failed:
    "We could not complete sign-in from that link. Please try signing in again.",
};

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string; error?: string }>;
}) {
  const params = await searchParams;
  const nextPath = getSafeNextPath(params.next, DEFAULT_AUTHENTICATED_PATH);
  const configured = isSupabaseConfigured();

  if (configured) {
    const auth = await getServerSession();
    if (auth) {
      redirect(nextPath);
    }
  }

  const initialError = params.error
    ? ERROR_MESSAGES[params.error] ?? "Unable to sign in. Please try again."
    : null;

  return (
    <AuthForm
      mode="login"
      nextPath={nextPath}
      configured={configured}
      initialError={initialError}
    />
  );
}
