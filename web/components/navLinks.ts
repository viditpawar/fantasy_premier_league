import type { ComponentType } from "react";
import { IconBolt, IconCalendar, IconGrid, IconPitch, IconTarget, IconTrophy, IconUsers } from "./icons";
export type NavGroup = "Workspace" | "Nexus" | "Discover" | "Strategy";
export interface NavLink { href: string; label: string; icon: ComponentType<{ className?: string }>; group: NavGroup; }
export const NAV_GROUPS: NavGroup[] = ["Workspace", "Nexus", "Discover", "Strategy"];
// Seven tabs (11 December 2026, at the owner's request). The other pages still
// exist at their addresses but are not in the menu.
export const NAV_LINKS: NavLink[] = [
  { href: "/", label: "Overview", icon: IconGrid, group: "Workspace" },
  { href: "/nexus/decision", label: "This week's advice", icon: IconTarget, group: "Workspace" },
  { href: "/squad", label: "My squad", icon: IconPitch, group: "Workspace" },
  { href: "/live", label: "Match centre", icon: IconBolt, group: "Workspace" },
  { href: "/players", label: "Players", icon: IconUsers, group: "Discover" },
  { href: "/fixtures", label: "Fixtures", icon: IconCalendar, group: "Discover" },
  { href: "/leagues", label: "Leagues", icon: IconTrophy, group: "Discover" },
];
/** The most specific link that matches, so /nexus/matches does not also light up /nexus. */
export function isActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/";
  if (pathname !== href && !pathname.startsWith(`${href}/`)) return false;
  return !NAV_LINKS.some((link) => link.href !== href && link.href.startsWith(`${href}/`) && (pathname === link.href || pathname.startsWith(`${link.href}/`)));
}
