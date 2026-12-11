import { createClient } from "@supabase/supabase-js";

/**
 * The website's Supabase client, used only on the server. It reads with the
 * public anon key; the site has no sign-in (removed 11 December 2026 at the
 * owner's request), so everything it shows is readable with that key.
 */
export async function getSupabase() {
  return createClient(process.env.NEXT_PUBLIC_SUPABASE_URL!, process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!, {
    auth: { persistSession: false, autoRefreshToken: false },
  });
}
