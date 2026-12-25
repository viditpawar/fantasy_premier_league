"use client";

import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChartTooltip } from "./ChartFrame";

/** Points by gameweek for the captain and the vice-captain, side by side. */
export function CaptainFormChart({ first, second, data }: {
  first: string; second: string; data: Array<{ gameweek: number; first: number | null; second: number | null }>;
}) {
  return <div className="h-56 w-full" role="img" aria-label={`Points by gameweek for ${first} and ${second}`}>
    <ResponsiveContainer width="100%" height="100%" debounce={0}>
      <BarChart data={data} margin={{ top: 8, right: 4, bottom: 0, left: 0 }} barGap={2} barCategoryGap="22%">
        <CartesianGrid vertical={false} stroke="var(--grid)" />
        <XAxis dataKey="gameweek" axisLine={false} tickLine={false} minTickGap={4} />
        <YAxis width={28} axisLine={false} tickLine={false} allowDecimals={false} />
        <Tooltip cursor={{ fill: "var(--surface-2)" }} content={({ active, payload }) => {
          const row = payload?.[0]?.payload as { gameweek: number; first: number | null; second: number | null } | undefined;
          return <ChartTooltip active={active} label={row ? `Gameweek ${row.gameweek}` : ""} rows={[
            { key: "first", label: first, value: row?.first ?? "no match", color: "var(--series-home)" },
            { key: "second", label: second, value: row?.second ?? "no match", color: "var(--series-away)" },
          ]} />;
        }} />
        <Bar dataKey="first" fill="var(--series-home)" radius={[4, 4, 0, 0]} maxBarSize={18} isAnimationActive={false} />
        <Bar dataKey="second" fill="var(--series-away)" radius={[4, 4, 0, 0]} maxBarSize={18} isAnimationActive={false} />
      </BarChart>
    </ResponsiveContainer>
  </div>;
}
