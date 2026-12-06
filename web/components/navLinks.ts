import type { ComponentType } from "react";
import { IconBolt, IconCalendar, IconChart, IconDice, IconGrid, IconNexus, IconPitch, IconUsers, IconTrophy, IconSparkles, IconSwap, IconStar, IconFlask, IconTarget, IconClock, IconAlertTriangle, IconWallet } from "./icons";
export type NavGroup = "Workspace" | "Nexus" | "Discover" | "Strategy";
export interface NavLink { href: string; label: string; icon: ComponentType<{ className?: string }>; group: NavGroup; }
export const NAV_GROUPS: NavGroup[] = ["Workspace", "Nexus", "Discover", "Strategy"];
export const NAV_LINKS: NavLink[] = [
  { href: "/", label: "Overview", icon: IconGrid, group: "Workspace" },
  { href: "/gameweek", label: "Gameweek HQ", icon: IconTarget, group: "Workspace" },
  { href: "/squad", label: "My squad", icon: IconPitch, group: "Workspace" },
  { href: "/lineup", label: "Lineup studio", icon: IconUsers, group: "Workspace" },
  { href: "/live", label: "Match centre", icon: IconBolt, group: "Workspace" },
  { href: "/nexus/decision", label: "Gameweek decision", icon: IconTarget, group: "Nexus" },
  { href: "/nexus", label: "Projections", icon: IconNexus, group: "Nexus" },
  { href: "/nexus/matches", label: "Match odds", icon: IconDice, group: "Nexus" },
  { href: "/nexus/minutes", label: "Minutes & rotation", icon: IconClock, group: "Nexus" },
  { href: "/nexus/prices", label: "Price changes", icon: IconWallet, group: "Nexus" },
  { href: "/nexus/news", label: "Team news", icon: IconAlertTriangle, group: "Nexus" },
  { href: "/nexus/accuracy", label: "Model accuracy", icon: IconChart, group: "Nexus" },
  { href: "/dashboard", label: "Analytics", icon: IconChart, group: "Discover" },
  { href: "/lab", label: "Research lab", icon: IconFlask, group: "Discover" },
  { href: "/players", label: "Player explorer", icon: IconUsers, group: "Discover" },
  { href: "/watchlist", label: "Watchlist", icon: IconStar, group: "Discover" },
  { href: "/fixtures", label: "Fixtures", icon: IconCalendar, group: "Discover" },
  { href: "/transfers", label: "AI advisor", icon: IconSparkles, group: "Strategy" },
  { href: "/planner", label: "Transfer planner", icon: IconSwap, group: "Strategy" },
  { href: "/leagues", label: "Leagues & cups", icon: IconTrophy, group: "Strategy" },
];
/** The most specific link that matches, so /nexus/matches does not also light up /nexus. */
export function isActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/";
  if (pathname !== href && !pathname.startsWith(`${href}/`)) return false;
  return !NAV_LINKS.some((link) => link.href !== href && link.href.startsWith(`${href}/`) && (pathname === link.href || pathname.startsWith(`${link.href}/`)));
}
