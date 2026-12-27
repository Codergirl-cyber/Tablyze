import { redirect } from "next/navigation";
import AuthForm from "../components/AuthForm";
import { getServerSession } from "../lib/auth";
import {
  DEFAULT_AUTHENTICATED_PATH,
  getSafeNextPath,
} from "../lib/auth-redirect";
import { isSupabaseConfigured } from "../lib/supabase/env";

export default async function SignupPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string }>;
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

  return (
    <AuthForm mode="signup" nextPath={nextPath} configured={configured} />
  );
}
