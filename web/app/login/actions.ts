"use server";

import { redirect } from "next/navigation";
import { getSupabase } from "@/lib/supabase";
import { safeNext } from "@/lib/auth-paths";

export type SignInState = { error: string | null };

/** Email and password sign-in with Supabase Auth; the session is kept in cookies. */
export async function signIn(_: SignInState, form: FormData): Promise<SignInState> {
  const email = String(form.get("email") ?? "").trim();
  const password = String(form.get("password") ?? "");
  if (!email || !password) return { error: "Enter your email and password." };
  const sb = await getSupabase();
  const { error } = await sb.auth.signInWithPassword({ email, password });
  if (error) return { error: "Those details did not match. Try again." };
  redirect(safeNext(String(form.get("next") ?? "")));
}

export async function signOut() {
  const sb = await getSupabase();
  await sb.auth.signOut();
  redirect("/login");
}
