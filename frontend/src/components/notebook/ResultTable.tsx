import type { TruncatedReason } from '../../api/types';

const TRUNCATION: Record<TruncatedReason, string> = {
  row_limit: 'row limit reached',
  max_result_bytes: 'result size limit reached',
  max_cell_chars: 'long values were cut',
};

interface Props {
  columns: string[];
  rows: unknown[][];
  title?: string;
  durationMs?: number;
  truncated?: boolean;
  truncatedReason?: TruncatedReason | null;
  maxHeight?: string;
}

function cell(v: unknown) {
  if (v === null || v === undefined) return <span className="text-primary-muted italic">null</span>;
  return typeof v === 'object' ? JSON.stringify(v) : String(v);
}

export default function ResultTable({ columns, rows, title = 'Results', durationMs, truncated, truncatedReason,
                                      maxHeight = 'max-h-[400px]' }: Props) {
  return (
    <div className="bg-slate-panel border border-slate-hairline rounded-lg overflow-hidden">
      <div className="px-4 py-2 border-b border-slate-hairline bg-slate-ground/50 flex items-center justify-between gap-4">
        <span className="text-xs font-mono text-primary-muted font-semibold uppercase tracking-wider">{title}</span>
        <span className="text-xs font-mono text-primary-muted">
          {rows.length} row{rows.length === 1 ? '' : 's'}
          {durationMs !== undefined && ` in ${durationMs}ms`}
        </span>
      </div>
      {truncated && (
        <div className="px-4 py-1.5 text-xs text-semantic-amber border-b border-slate-hairline bg-semantic-amber/5">
          Showing the first {rows.length} rows{truncatedReason ? ` (${TRUNCATION[truncatedReason] ?? truncatedReason})` : ''}.
        </div>
      )}
      <div className={`overflow-x-auto ${maxHeight}`}>
        {columns.length === 0 ? (
          <div className="px-4 py-3 text-sm text-primary-muted">No columns returned.</div>
        ) : (
          <table className="w-full text-sm text-left">
            <thead className="text-xs font-mono text-primary-muted uppercase bg-slate-panel sticky top-0 border-b border-slate-hairline">
              <tr>
                {columns.map((col, i) => (
                  <th key={i} className="px-4 py-2.5 font-medium whitespace-nowrap">{col}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-hairline">
              {rows.map((row, i) => (
                <tr key={i} className="hover:bg-slate-ground/50 transition-colors font-mono">
                  {row.map((v, j) => (
                    <td key={j} className="px-4 py-2 whitespace-nowrap text-primary">{cell(v)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
