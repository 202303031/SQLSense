import type { QuerySSEEvent } from '../../api/types';
import type { CellStatus } from '../../store/cells';

interface Props {
  events: QuerySSEEvent[];
  status: CellStatus;
}

function summary(ev: QuerySSEEvent): string {
  switch (ev.step) {
    case 'understand': return ev.payload?.route === 'document'
      ? `Found ${ev.payload.passages} matching passages in the document`
      : `Found ${ev.payload?.relevant_tables?.length ?? 0} relevant tables`;
    case 'generate': return 'Generated SQL';
    case 'validate': return ev.payload?.ok ? 'Validated' : `Validation failed: ${ev.payload?.reason ?? ''}`;
    case 'execute': return ev.payload?.db_error
      ? `Database error: ${ev.payload.db_error}`
      : `${ev.payload?.row_count ?? 0} rows in ${ev.payload?.duration_ms ?? 0}ms`;
    case 'repair': return `Attempt ${ev.payload?.attempt ?? '?'}: ${ev.payload?.db_error ?? ''}`;
    case 'answer_document': return 'Reading the document';
    case 'answer': return 'Answer ready';
    case 'error': return ev.payload?.message ?? 'Failed';
  }
}

/** The agent's steps. Each step sends "running" then "completed"; only completed steps are listed,
 *  plus the step in progress while the cell runs. */
export default function StepLedger({ events, status }: Props) {
  const done = events.filter((e) => e.status === 'completed');
  const last = events[events.length - 1];
  const current = status === 'running' && last?.status === 'running' ? last.step : null;

  if (events.length === 0 && status === 'running') {
    return (
      <div className="relative pl-4 py-1">
        <div className="absolute left-0 top-0 w-0.5 bg-accent-cyan origin-top animate-draw-down" />
        <div className="text-xs font-mono text-primary-muted animate-pulse">agent connecting...</div>
      </div>
    );
  }

  return (
    <div className="relative pl-4 space-y-1.5 py-1">
      <div className="absolute left-0 top-0 bottom-0 w-0.5 bg-slate-hairline rounded-full" />
      {status === 'running' && (
        <div className="absolute left-0 top-0 w-0.5 bg-accent-cyan origin-top animate-draw-down rounded-full" />
      )}
      {status === 'done' && <div className="absolute left-0 top-0 bottom-0 w-0.5 bg-primary-muted opacity-50 rounded-full" />}
      {status === 'error' && <div className="absolute left-0 top-0 bottom-0 w-0.5 bg-semantic-error rounded-full" />}

      {done.map((ev, i) => {
        const failed = ev.step === 'error' || (ev.step === 'validate' && !ev.payload?.ok)
          || (ev.step === 'execute' && !!ev.payload?.db_error);
        return (
          <div
            key={`${ev.step}-${i}`}
            className={`text-xs font-mono flex items-start gap-2 animate-fade-slide-in ${
              ev.step === 'repair' ? 'pl-4 text-semantic-amber' : failed ? 'text-semantic-error' : 'text-primary-muted'
            }`}
          >
            <span className="w-[80px] shrink-0 font-semibold">{ev.step}</span>
            <span className="truncate flex-1 opacity-80" title={summary(ev)}>{summary(ev)}</span>
          </div>
        );
      })}

      {status === 'running' && (
        <div className="text-xs font-mono text-accent-cyan animate-pulse flex items-start gap-2 pt-1">
          <span className="w-[80px] shrink-0">{current ?? '...'}</span>
        </div>
      )}
    </div>
  );
}
