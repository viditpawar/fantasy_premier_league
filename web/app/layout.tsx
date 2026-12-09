import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import { DataFreshness } from "@/components/DataFreshness";
import { Nav } from "@/components/Nav";
import { Sidebar } from "@/components/Sidebar";
import { BottomNav } from "@/components/BottomNav";
import { CommandPalette, type CommandItem } from "@/components/ui/CommandPalette";
import { PageTransition } from "@/components/PageTransition";
import { getWorkspace } from "@/lib/workspace";
import { getGameweekMeta, getPlayers } from "@/lib/queries";
import Link from "next/link";
import { signOut } from "./login/actions";
import "./globals.css";

// Bundled variable fonts (SIL Open Font License, see app/fonts): builds never depend on a font download.
const inter = localFont({ src: "./fonts/inter-latin-wght-normal.woff2", variable: "--font-inter", weight: "100 900", display: "swap" });
const display = localFont({ src: "./fonts/outfit-latin-wght-normal.woff2", variable: "--font-display", weight: "100 900", display: "swap" });
export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: { default: "Overview · FPL Nexus", template: "%s · FPL Nexus" },
  description: "FPL Nexus: model projections, match odds and planning tools for Fantasy Premier League, built on real FPL data.",
  icons: { icon: "/icon.svg" },
};
export const viewport: Viewport = { themeColor: "#37003c" };
const NO_FLASH = `(function(){try{var t=localStorage.getItem('theme');document.documentElement.dataset.theme=t==='light'?'light':'dark';}catch(e){}})();`;

async function loadShell() {
  try {
    const { sb, season, manager, team } = await getWorkspace();
    const [meta, players] = await Promise.all([
      getGameweekMeta(sb, season).catch(() => null),
      getPlayers(sb, season, new Set()).catch(() => []),
    ]);
    const commandItems: CommandItem[] = players.map((p) => ({ id: `player:${p.playerCode}`, label: p.player, sub: `${p.team} · ${p.position}`, href: `/players/${p.playerCode}`, group: "Players" }));
    return { season, manager, team, live: !!meta?.current && !meta.current.finished, commandItems };
  } catch {
    return { season: "FPL", manager: "Your workspace", team: "Fantasy Premier League", live: false, commandItems: [] as CommandItem[] };
  }
}

export default async function RootLayout({ children }: LayoutProps<"/">) {
  const shell = await loadShell();
  return <html lang="en" className={`${inter.variable} ${display.variable} h-full`} suppressHydrationWarning>
    <head><script dangerouslySetInnerHTML={{ __html: NO_FLASH }} /></head>
    <body className="flex min-h-full">
      <a href="#main-content" className="skip-link">Skip to content</a>
      <Sidebar {...shell} />
      <div className="min-w-0 flex-1">
        <Nav season={shell.season} manager={shell.manager} />
        <div id="main-content" tabIndex={-1} className="pb-20 outline-none md:pb-0">
          <PageTransition>{children}</PageTransition>
          <footer className="page-container !pt-0"><div className="app-footer"><span><DataFreshness compact /><br />Made for the love of the game.<span className="mx-2 text-border-strong">·</span>FPL Nexus</span><span>An independent fan project, not affiliated with the Premier League or Fantasy Premier League.<span className="mx-2 text-border-strong">·</span><Link href="/settings" className="hover:text-fg">Data & information ↗</Link><span className="mx-2 text-border-strong">·</span><form action={signOut} className="inline"><button type="submit" className="hover:text-fg">Sign out</button></form></span></div></footer>
        </div>
      </div>
      <BottomNav /><CommandPalette items={shell.commandItems} />
    </body>
  </html>;
}
