/** Paths open without signing in; everything else on the website needs the owner's session. */
const PUBLIC = ["/login"];

export function isPublicPath(pathname: string): boolean {
  return PUBLIC.some((path) => pathname === path || pathname.startsWith(`${path}/`));
}

/** Where to go after signing in: only a same-site path, never another origin. */
export function safeNext(next: string | null | undefined): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\") || isPublicPath(next)) return "/";
  return next;
}
