"use client";

import { useActionState } from "react";
import { signIn, type SignInState } from "./actions";

export function LoginForm({ next }: { next: string }) {
  const [state, action, pending] = useActionState<SignInState, FormData>(signIn, { error: null });
  return <form action={action} className="mt-6 space-y-4">
    <input type="hidden" name="next" value={next} />
    <label className="block text-[12px] text-fg-muted">Email<input className="field-input mt-1" type="email" name="email" autoComplete="username" required /></label>
    <label className="block text-[12px] text-fg-muted">Password<input className="field-input mt-1" type="password" name="password" autoComplete="current-password" required /></label>
    {state.error && <p role="alert" className="text-[12px] text-warning">{state.error}</p>}
    <button className="button-primary w-full" type="submit" disabled={pending}>{pending ? "Signing in…" : "Sign in"}</button>
  </form>;
}
