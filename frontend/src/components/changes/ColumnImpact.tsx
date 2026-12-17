import type { ColumnImpact, Rows } from '../../api/types';
import { describeImpact } from '../../lib/columnImpact';

/** The columns a change touches, how, and in how many rows. */
export function ColumnImpactList({ columns }: { columns: ColumnImpact[] }) {
  if (columns.length === 0) return null;
  const counted = columns.some((c) => c.rows_changed !== undefined);
  const nulls = columns.some((c) => (c.nulls_added ?? 0) > 0);
  return (
    <div className="bg-slate-panel border border-slate-hairline rounded-lg overflow-hidden">
      <div className="px-4 py-2 border-b border-slate-hairline bg-slate-ground/50 text-xs font-mono text-primary-muted font-semibold uppercase tracking-wider">
        Affected columns ({columns.length})
      </div>
      <table className="w-full text-sm" aria-label="Affected columns">
        <thead className="text-xs text-primary-muted text-left">
          <tr>
            <th className="px-4 py-1.5 font-medium">Column</th>
            <th className="px-4 py-1.5 font-medium">Change</th>
            {counted && <th className="px-4 py-1.5 font-medium text-right">Rows changed</th>}
            {nulls && <th className="px-4 py-1.5 font-medium text-right">Become NULL</th>}
          </tr>
        </thead>
        <tbody>
          {columns.map((c) => (
            <tr key={`${c.name}-${c.action}`} className="border-t border-slate-hairline/60">
              <td className="px-4 py-1.5 font-mono text-white">{c.name}</td>
              <td className={`px-4 py-1.5 ${c.action === 'drop' || c.action === 'delete' ? 'text-semantic-error' : 'text-primary'}`}>
                {describeImpact(c)}
              </td>
              {counted && <td className="px-4 py-1.5 text-right font-mono">{c.rows_changed ?? '—'}</td>}
              {nulls && (
                <td className={`px-4 py-1.5 text-right font-mono ${(c.nulls_added ?? 0) > 0 ? 'text-semantic-amber' : ''}`}>
                  {c.nulls_added ?? '—'}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function show(v: unknown): string {
  if (v === null || v === undefined) return 'null';
  return typeof v === 'object' ? JSON.stringify(v) : String(v);
}

/** Sampled rows with each updated column's new value next to the old one. */
export function SampleDiff({ before, after }: { before: Rows; after: Record<string, unknown[]> }) {
  return (
    <div className="bg-slate-panel border border-slate-hairline rounded-lg overflow-hidden">
      <div className="px-4 py-2 border-b border-slate-hairline bg-slate-ground/50 flex justify-between text-xs font-mono text-primary-muted">
        <span className="font-semibold uppercase tracking-wider">Rows that would change (sample, before → after)</span>
        <span>{before.rows.length} row{before.rows.length === 1 ? '' : 's'}</span>
      </div>
      <div className="overflow-x-auto max-h-[240px]">
        <table className="w-full text-xs font-mono" aria-label="Before and after">
          <thead className="sticky top-0 bg-slate-panel text-primary-muted text-left">
            <tr>{before.columns.map((c) => (
              <th key={c} className={`px-3 py-1.5 font-medium ${c in after ? 'text-accent-cyan' : ''}`}>{c}</th>
            ))}</tr>
          </thead>
          <tbody>
            {before.rows.map((row, i) => (
              <tr key={i} className="border-t border-slate-hairline/60">
                {before.columns.map((c, j) => {
                  const old = row[j];
                  if (!(c in after)) return <td key={c} className="px-3 py-1 text-primary">{show(old)}</td>;
                  const next = after[c][i];
                  const changed = show(old) !== show(next);
                  return (
                    <td key={c} className="px-3 py-1">
                      {changed ? (
                        <span className="bg-semantic-amber/10 rounded px-1 whitespace-nowrap">
                          <span className="line-through text-primary-muted">{show(old)}</span>
                          {' → '}<span className="text-white">{show(next)}</span>
                        </span>
                      ) : <span className="text-primary-muted">{show(old)}</span>}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
