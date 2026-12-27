"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { signOut } from "../actions/auth";
import { createClient } from "../lib/supabase/client";
import { isSupabaseConfigured } from "../lib/supabase/env";

export default function AuthNav({
  initialEmail,
}: {
  initialEmail: string | null;
}) {
  const router = useRouter();
  const [userEmail, setUserEmail] = useState<string | null>(initialEmail);

  useEffect(() => {
    if (!isSupabaseConfigured()) {
      return;
    }

    const supabase = createClient();
    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((event, session) => {
      const nextEmail = session?.user?.email ?? null;
      setUserEmail(nextEmail);
      if (event === "SIGNED_IN" || event === "SIGNED_OUT") {
        router.refresh();
      }
    });

    return () => {
      subscription.unsubscribe();
    };
  }, [router]);

  if (userEmail) {
    return (
      <div className="flex flex-wrap items-center gap-2 sm:gap-3">
        <span
          className="max-w-[200px] truncate rounded-full bg-gray-100 px-3 py-1 text-xs font-medium text-gray-700"
          title={userEmail}
        >
          {userEmail}
        </span>
        <form action={signOut}>
          <button
            type="submit"
            className="rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-xs font-semibold text-gray-700 transition-colors hover:bg-gray-50 hover:text-gray-900"
          >
            Sign out
          </button>
        </form>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-2">
      <Link
        href="/login"
        className="rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-xs font-semibold text-gray-700 transition-colors hover:bg-gray-50 hover:text-gray-900"
      >
        Sign in
      </Link>
      <Link
        href="/signup"
        className="rounded-lg bg-gray-900 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-gray-800"
      >
        Sign up
      </Link>
    </div>
  );
}
