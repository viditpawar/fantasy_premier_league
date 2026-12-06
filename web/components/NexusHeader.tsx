import Link from "next/link";
import type { ReactNode } from "react";

const TABS = [
  { href: "/nexus/decision", label: "Decision" },
  { href: "/nexus", label: "Projections" },
  { href: "/nexus/matches", label: "Match odds" },
  { href: "/nexus/minutes", label: "Minutes" },
  { href: "/nexus/profiles", label: "Profiles" },
  { href: "/nexus/prices", label: "Prices" },
  { href: "/nexus/news", label: "News" },
  { href: "/nexus/accuracy", label: "Model accuracy" },
] as const;

/** What each page's output is for: production, shadow, flags only, information only or evaluation (audit R13). */
const ROLES: Record<(typeof TABS)[number]["href"], { label: string; text: string }> = {
  "/nexus/decision": { label: "Production.", text: "The current model makes this call with the advisor's rules. The challengers and checks only raise flags; a failed legality check or a confirmed absence blocks the brief." },
  "/nexus": { label: "Shadow mode.", text: "Nexus is being tested, not trusted: your saved advice still comes from the current model until Nexus beats it deadline by deadline." },
  "/nexus/matches": { label: "Shadow mode.", text: "The match model feeds Nexus and the brief's market check. The current model's advice does not use it." },
  "/nexus/minutes": { label: "Flags only.", text: "Start chances raise rotation flags in the gameweek brief. The advice's forecasts do not use them." },
  "/nexus/profiles": { label: "Information only.", text: "These reports feed no model and no advice." },
  "/nexus/prices": { label: "Information only.", text: "The price model passed its test, but transfer advice does not use it: timing moves around price changes needs a test of its own." },
  "/nexus/news": { label: "Flags and safety.", text: "News raises flags in the brief, and a confirmed absence blocks it. It changes no forecast until the news ablation shows that it helps." },
  "/nexus/accuracy": { label: "Evaluation.", text: "Every source scored against what happened. A source reaches the advice only by passing the promotion rule fixed before its test." },
};

export function NexusHeader({ active, kicker, title, description, stats }: {
  active: (typeof TABS)[number]["href"];
  kicker: string;
  title: ReactNode;
  description: ReactNode;
  stats: Array<{ value: ReactNode; label: string }>;
}) {
  return <>
    <section className="nx-hero" aria-labelledby="nexus-title">
      <span className="nx-orbit" aria-hidden="true" />
      <div className="nx-hero-grid">
        <div>
          <span className="nx-kicker"><span className="status-dot" />{kicker}</span>
          <h1 id="nexus-title">{title}</h1>
          <p>{description}</p>
        </div>
        <div className="nx-hero-stats">{stats.map((stat) => <div className="nx-hero-stat" key={stat.label}><strong>{stat.value}</strong><span>{stat.label}</span></div>)}</div>
      </div>
      <p className="nx-shadow-note"><span aria-hidden="true">◆</span><span><strong>{ROLES[active].label}</strong> {ROLES[active].text}</span></p>
    </section>
    <nav className="nx-tabs" aria-label="Nexus views">{TABS.map((tab) => <Link key={tab.href} href={tab.href} aria-current={tab.href === active ? "page" : undefined}>{tab.label}</Link>)}</nav>
  </>;
}

export function formatWhen(iso: string | null | undefined): string {
  if (!iso) return "-";
  return new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" }).format(new Date(iso)) + " UTC";
}
