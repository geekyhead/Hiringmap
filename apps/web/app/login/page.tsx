import Link from "next/link";
import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Sign in",
  robots: { index: false },
};

/**
 * Deliberately thin.
 *
 * Browsing needs no account, so this page only exists for the things that do:
 * saved jobs and email alerts, both Phase 4. Wiring it up needs Supabase
 * credentials, which is why it says so rather than pretending.
 */
export default function LoginPage() {
  const configured = Boolean(process.env.NEXT_PUBLIC_SUPABASE_URL);

  return (
    <main className="mx-auto flex min-h-dvh max-w-md flex-col justify-center gap-6 px-6">
      <div className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Sign in</h1>
        <p className="text-muted-foreground text-sm">
          You don&rsquo;t need an account to browse the map. Signing in is for saving roles and
          getting alerts.
        </p>
      </div>

      {configured ? (
        <form className="space-y-3">
          <input
            type="email"
            name="email"
            required
            placeholder="you@example.com"
            className="border-border bg-card w-full rounded-lg border px-3 py-2 text-sm"
          />
          <button
            type="submit"
            className="bg-primary text-primary-foreground w-full rounded-lg px-4 py-2.5 text-sm font-medium"
          >
            Email me a magic link
          </button>
        </form>
      ) : (
        <div className="border-border rounded-lg border p-4">
          <p className="text-sm font-medium">Not configured yet</p>
          <p className="text-muted-foreground mt-1 text-sm">
            Set <code className="text-xs">NEXT_PUBLIC_SUPABASE_URL</code> and{" "}
            <code className="text-xs">NEXT_PUBLIC_SUPABASE_ANON_KEY</code> to enable magic-link
            and Google sign-in.
          </p>
        </div>
      )}

      <Link href="/map" className="text-muted-foreground text-center text-sm underline">
        Skip — take me to the map
      </Link>
    </main>
  );
}
