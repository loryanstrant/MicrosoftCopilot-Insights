export interface LegendItem {
  name: string;
  fill: string;
  line?: boolean;
  dashed?: boolean;
}

/** SVG paint, not a CSS background: a band and its swatch are painted from the
 *  exact same value, so the legend cannot drift from the chart. Wide enough to
 *  recognise each mark. */
export function ChartSwatch({ fill, line = false, dashed = false }: Omit<LegendItem, "name">) {
  return (
    <svg width={28} height={18} viewBox="0 0 28 18" aria-hidden="true" className="shrink-0">
      {line ? <>
        <path style={{ filter: "drop-shadow(0 0 1px white)" }} d="M0 9H28" fill="none" stroke={fill} strokeWidth={2} strokeDasharray={dashed ? "5 3" : undefined} />
        <circle cx={14} cy={9} r={3} fill={fill} />
      </> : <rect x={0.5} y={0.5} width={27} height={17} rx={1} fill={fill} stroke="currentColor" strokeOpacity={0.35} />}
    </svg>
  );
}

export default function ChartLegend({ items }: { items: LegendItem[] }) {
  return (
    <ul className="flex flex-wrap justify-center gap-x-4 gap-y-2 pt-2 text-xs text-slate-600 dark:text-slate-300">
      {items.map(({ name, ...paint }) => <li key={name} className="flex min-w-0 items-center gap-1.5 [overflow-wrap:anywhere]">
        <ChartSwatch {...paint} /><span>{name}</span>
      </li>)}
    </ul>
  );
}
