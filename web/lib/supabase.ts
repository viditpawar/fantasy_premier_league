import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";

/**
 * A per-request Supabase client that carries the signed-in session from cookies.
 *
 * Signed in as the owner, row-level security also returns the private tables
 * (squad, briefs, leagues); anonymously, only public football data. The key is
 * the public anon key: the service-role key is never used by the website.
 */
export async function getSupabase() {
  const cookieStore = await cookies();
  return createServerClient(process.env.NEXT_PUBLIC_SUPABASE_URL!, process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!, {
    cookies: {
      getAll: () => cookieStore.getAll(),
      setAll: (items) => {
        try {
          for (const { name, value, options } of items) cookieStore.set(name, value, options);
        } catch {
          // Server components cannot set cookies; proxy.ts refreshes the session instead.
        }
      },
    },
  });
}
