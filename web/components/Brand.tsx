import Link from "next/link";

/** The Nexus mark: an N drawn as four linked nodes. `id` keeps gradient ids unique per copy on the page. */
export function NexusMark({ id = "nx", className }: { id?: string; className?: string }) {
  return <svg className={className} viewBox="0 0 40 40" aria-hidden="true">
    <defs>
      <linearGradient id={`${id}-bg`} x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#5a0063" /><stop offset=".55" stopColor="#37003c" /><stop offset="1" stopColor="#e90052" /></linearGradient>
      <linearGradient id={`${id}-line`} x1="0" y1="1" x2="1" y2="0"><stop offset="0" stopColor="#04f5ff" /><stop offset="1" stopColor="#00ff85" /></linearGradient>
    </defs>
    <rect width="40" height="40" rx="11" fill={`url(#${id}-bg)`} />
    <rect x=".5" y=".5" width="39" height="39" rx="10.5" fill="none" stroke="#ffffff" strokeOpacity=".14" />
    <path d="M12.5 27.5v-15l15 15v-15" fill="none" stroke={`url(#${id}-line)`} strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
    <circle cx="12.5" cy="27.5" r="2.9" fill="#04f5ff" />
    <circle cx="12.5" cy="12.5" r="2.9" fill="#ffffff" />
    <circle cx="27.5" cy="27.5" r="2.9" fill="#ffffff" />
    <circle cx="27.5" cy="12.5" r="2.9" fill="#00ff85" />
    <circle cx="20" cy="20" r="1.7" fill="#ff2882" />
  </svg>;
}

export function Brand({ compact = false, id = "brand" }: { compact?: boolean; id?: string }) {
  return <Link href="/" className="brand" aria-label="FPL Nexus home">
    <span className="brand-symbol"><NexusMark id={id} /></span>
    <div><div className="brand-name"><span className="brand-fpl">FPL</span>Nexus</div>{!compact && <div className="brand-caption">Predict · Plan · Win</div>}</div>
  </Link>;
}
