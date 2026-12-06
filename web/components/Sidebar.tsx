"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Brand } from "./Brand";
import { NAV_GROUPS, NAV_LINKS, isActive } from "./navLinks";
import { IconArrowRight, IconSettings } from "./icons";
export function Sidebar({ season, manager, team, live = false }: { season: string; manager: string; team: string; live?: boolean }) {
  const pathname = usePathname();
  const initials = manager.split(" ").map((s) => s[0]).slice(0, 2).join("");
  return <aside className="app-sidebar" aria-label="Main navigation">
    <div className="px-2"><Brand id="side-brand" /></div>
    <nav className="flex-1 overflow-y-auto pb-2">{NAV_GROUPS.map((group) => <div className="nav-group" key={group}><p>{group}</p>{NAV_LINKS.filter((link) => link.group === group).map(({ href, label, icon: Icon }) => <Link href={href} key={href} className="side-link" data-active={isActive(pathname, href)} aria-current={isActive(pathname, href) ? "page" : undefined}><Icon /><span>{label}</span>{href === "/live" && live && <span className="nav-live">LIVE</span>}</Link>)}</div>)}
      <Link href="/gameweek" className="nexus-side-card"><small><span className="status-dot" />{season} SEASON</small><strong>Ready for the next deadline?</strong><span>Open Gameweek HQ for the countdown, captaincy and team news.</span></Link>
    </nav>
    <Link href="/settings" className="side-link" data-active={isActive(pathname, "/settings")}><IconSettings />Settings & information</Link>
    <Link href="/settings" className="sidebar-profile"><span className="avatar">{initials || "FP"}</span><div className="min-w-0 flex-1"><strong className="block truncate text-[11px] font-medium">{manager}</strong><span className="mt-0.5 block truncate text-[9px] text-fg-muted">{team}</span></div><IconArrowRight className="h-3 w-3 text-fg-subtle" /></Link>
  </aside>;
}
