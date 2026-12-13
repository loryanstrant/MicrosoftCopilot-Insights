import { comparisonRows, type ComparisonRow } from "./rankedBarData";

/** The list is the data alternative. Only the proportional tracks are decorative. */
export default function ComparisonBars({ rows, scale, caption, format, ranked = true, missing = "No data" }: {
  rows: ComparisonRow[];
  scale: number;
  caption: string;
  format: (value: number) => string;
  ranked?: boolean;
  missing?: string;
}) {
  return (
    <figure className="comparison-bars min-w-0 text-xs text-slate-700 dark:text-slate-200">
      <figcaption className="mb-2 text-slate-600 dark:text-slate-300">{caption}</figcaption>
      <ol role="list" className="space-y-2">
        {comparisonRows(rows, scale, ranked).map(({ id, name, value, width, members, fill }) => (
          <li key={id}>
            <div className="comparison-row">
              <span className="[overflow-wrap:anywhere]">{name}</span>
              <span aria-hidden="true" className="comparison-track">
                {width != null && <span style={{ width: `${width}%`, backgroundColor: fill }} />}
              </span>
              <span className="text-right font-medium tabular-nums">{value == null ? missing : format(value)}</span>
            </div>
            {!!members?.length && <p className="mt-1 [overflow-wrap:anywhere]">{name} includes: {members.join(", ")}</p>}
          </li>
        ))}
      </ol>
    </figure>
  );
}
