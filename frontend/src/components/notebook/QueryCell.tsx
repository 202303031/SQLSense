import type { NotebookCell } from '../../store/cells';
import { useWorkspaceStore } from '../../store/useWorkspaceStore';
import StepLedger from './StepLedger';
import ResultTable from './ResultTable';
import DocumentSources from './DocumentSources';
import CopyButton from './CopyButton';
import SaveQueryButton from './SaveQueryButton';
import { RotateCcw, ChevronDown, ChevronRight, Code2 } from 'lucide-react';
import { useState } from 'react';

interface Props {
  cell: NotebookCell;
  datasourceId: string;
}

/** A natural-language question answered by the agent. */
export default function QueryCell({ cell, datasourceId }: Props) {
  const [ledgerOpen, setLedgerOpen] = useState(true);
  const setComposer = useWorkspaceStore((s) => s.setComposer);
  const r = cell.results;

  return (
    <div className="bg-transparent group">
      <div className="mb-4 text-lg text-white font-medium">{cell.input}</div>

      <div className="mb-4">
        <button
          onClick={() => setLedgerOpen(!ledgerOpen)}
          className="flex items-center gap-1.5 text-xs font-mono font-semibold uppercase tracking-wider text-primary-muted hover:text-white transition-colors mb-2"
        >
          {ledgerOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
          Agent Trace
        </button>
        {ledgerOpen && (
          <div className="pl-1.5">
            <StepLedger events={cell.events} status={cell.status} />
          </div>
        )}
      </div>

      {cell.status === 'done' && r && (
        <div className="animate-fade-slide-in space-y-4">
          {r.explanation && (
            <div className="text-sm text-primary-muted bg-slate-panel/50 px-4 py-2.5 rounded-lg border border-slate-hairline">
              <span className="font-semibold text-accent-cyan mr-2">Agent:</span>
              {r.explanation}
            </div>
          )}

          {cell.finalSql && <SqlBlock sql={cell.finalSql} />}

          {r.kind === 'document'
            ? <DocumentSources sources={r.sources ?? []} />
            : <ResultTable columns={r.columns} rows={r.rows} durationMs={r.total_ms}
                           truncated={r.truncated} truncatedReason={r.truncated_reason} />}

          <div className="flex items-center gap-4 pt-2 flex-wrap">
            <button
              onClick={() => setComposer({ mode: 'nl', text: cell.input })}
              className="flex items-center gap-1.5 text-sm font-medium text-primary-muted hover:text-white transition-colors"
            >
              <RotateCcw className="w-4 h-4" />
              Edit & Rerun
            </button>
            {cell.finalSql && (
              <button
                onClick={() => setComposer({ mode: 'sql', text: cell.finalSql! })}
                className="flex items-center gap-1.5 text-sm font-medium text-primary-muted hover:text-white transition-colors"
              >
                <Code2 className="w-4 h-4" />
                Edit as SQL
              </button>
            )}
            {cell.finalSql && <SaveQueryButton sql={cell.finalSql} datasourceId={datasourceId} nlQuestion={cell.input} />}
            {r.model_used && (
              <span className="text-xs font-mono text-primary-muted ml-auto">model: {r.model_used}</span>
            )}
          </div>
        </div>
      )}

      {cell.status === 'error' && (
        <div className="bg-semantic-error/10 border border-semantic-error/20 rounded-lg p-4 animate-fade-slide-in space-y-3">
          <p className="text-sm text-semantic-error font-medium">{cell.error ?? 'An error occurred while executing this query.'}</p>
          {cell.finalSql && <SqlBlock sql={cell.finalSql} />}
          <button
            onClick={() => setComposer({ mode: 'nl', text: cell.input })}
            className="flex items-center gap-1.5 text-sm font-medium text-semantic-error hover:text-semantic-error/80 transition-colors"
          >
            <RotateCcw className="w-4 h-4" />
            Try Again
          </button>
        </div>
      )}

      {cell.status === 'cancelled' && <div className="text-sm text-primary-muted italic py-2">Query cancelled.</div>}
    </div>
  );
}

export function SqlBlock({ sql }: { sql: string }) {
  return (
    <div className="relative bg-slate-ground border border-slate-hairline rounded-lg overflow-hidden group/sql">
      <div className="absolute top-2 right-2 opacity-0 group-hover/sql:opacity-100 transition-opacity">
        <CopyButton text={sql} />
      </div>
      <pre className="p-4 text-sm font-mono text-primary overflow-x-auto whitespace-pre-wrap"><code>{sql}</code></pre>
    </div>
  );
}
