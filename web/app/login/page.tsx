import type { Metadata } from "next";
import { safeNext } from "@/lib/auth-paths";
import { LoginForm } from "./LoginForm";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Sign in", robots: { index: false, follow: false } };

export default async function LoginPage({ searchParams }: { searchParams: Promise<{ next?: string | string[] }> }) {
  const { next } = await searchParams;
  return <main className="page-container animate-fade-in"><section className="card mx-auto mt-10 max-w-sm p-6">
    <h1 className="text-lg font-semibold">Private workspace</h1>
    <p className="panel-subtitle mt-2">Squad, recommendations and league strategy are for the owner only. Sign in to continue.</p>
    <LoginForm next={safeNext(typeof next === "string" ? next : null)} />
  </section></main>;
}
