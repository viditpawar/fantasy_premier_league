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
      <p className="nx-shadow-note"><span aria-hidden="true">◆</span><span><strong>Shadow mode.</strong> Nexus is being tested, not trusted: your saved advice still comes from the current model until Nexus beats it deadline by deadline.</span></p>
    </section>
    <nav className="nx-tabs" aria-label="Nexus views">{TABS.map((tab) => <Link key={tab.href} href={tab.href} aria-current={tab.href === active ? "page" : undefined}>{tab.label}</Link>)}</nav>
  </>;
}

export function formatWhen(iso: string | null | undefined): string {
  if (!iso) return "-";
  return new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" }).format(new Date(iso)) + " UTC";
}
