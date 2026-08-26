import type { NotebookCell } from '../../store/useWorkspaceStore';
import StepLedger from './StepLedger';
import { Copy, RotateCcw, ChevronDown, ChevronRight, Check } from 'lucide-react';
import { useState } from 'react';

interface Props {
  cell: NotebookCell;
  onRerun: (question: string) => void;
}

export default function QueryCell({ cell, onRerun }: Props) {
  const [ledgerOpen, setLedgerOpen] = useState(true);
  const [copied, setCopied] = useState(false);

  const copySql = () => {
    if (cell.finalSql) {
      navigator.clipboard.writeText(cell.finalSql);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <div className="bg-transparent group">
      {/* 1. Question */}
      <div className="mb-4 text-lg text-white font-medium">
        {cell.question}
      </div>

      {/* 2. Step Ledger */}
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

      {/* 3. Final Output (SQL + Table) */}
      {cell.status === 'done' && cell.results && (
        <div className="animate-fade-slide-in space-y-4">
          
          {/* Explanation */}
          {cell.results.explanation && (
            <div className="text-sm text-primary-muted bg-slate-panel/50 px-4 py-2.5 rounded-lg border border-slate-hairline">
              <span className="font-semibold text-accent-cyan mr-2">Agent:</span> 
              {cell.results.explanation}
            </div>
          )}

          {/* SQL Block */}
          {cell.finalSql && (
            <div className="relative bg-slate-ground border border-slate-hairline rounded-lg overflow-hidden group/sql">
              <div className="absolute top-2 right-2 flex items-center gap-2 opacity-0 group-hover/sql:opacity-100 transition-opacity">
                <button 
                  onClick={copySql}
                  className="p-1.5 bg-slate-panel border border-slate-hairline rounded text-primary-muted hover:text-white transition-colors"
                  title="Copy SQL"
                >
                  {copied ? <Check className="w-4 h-4 text-accent-cyan" /> : <Copy className="w-4 h-4" />}
                </button>
              </div>
              <pre className="p-4 text-sm font-mono text-primary overflow-x-auto">
                <code>{cell.finalSql}</code>
              </pre>
            </div>
          )}

          {/* Results Table */}
          <div className="bg-slate-panel border border-slate-hairline rounded-lg overflow-hidden">
            <div className="px-4 py-2 border-b border-slate-hairline bg-slate-ground/50 flex items-center justify-between">
              <span className="text-xs font-mono text-primary-muted font-semibold uppercase tracking-wider">
                Results
              </span>
              <span className="text-xs font-mono text-primary-muted">
                {cell.results.rows.length} rows in {cell.results.total_ms}ms
              </span>
            </div>
            <div className="overflow-x-auto max-h-[400px]">
              <table className="w-full text-sm text-left">
                <thead className="text-xs font-mono text-primary-muted uppercase bg-slate-panel sticky top-0 border-b border-slate-hairline">
                  <tr>
                    {cell.results.columns.map((col, i) => (
                      <th key={i} className="px-4 py-2.5 font-medium whitespace-nowrap">
                        {col}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-hairline">
                  {cell.results.rows.map((row, i) => (
                    <tr key={i} className="hover:bg-slate-ground/50 transition-colors font-mono">
                      {row.map((val, j) => (
                        <td key={j} className="px-4 py-2 whitespace-nowrap text-primary">
                          {val !== null ? String(val) : <span className="text-primary-muted italic">null</span>}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Actions */}
          <div className="flex items-center gap-3 pt-2">
            <button 
              onClick={() => onRerun(cell.question)}
              className="flex items-center gap-1.5 text-sm font-medium text-primary-muted hover:text-white transition-colors"
            >
              <RotateCcw className="w-4 h-4" />
              Edit & Rerun
            </button>
            <div className="text-xs font-mono text-slate-hairline">|</div>
            <div className="text-xs font-mono text-primary-muted">
              Cost: ${(cell.results.cost_usd || 0).toFixed(4)}
            </div>
          </div>

        </div>
      )}

      {cell.status === 'error' && (
        <div className="bg-semantic-error/10 border border-semantic-error/20 rounded-lg p-4 animate-fade-slide-in">
          <p className="text-sm text-semantic-error font-medium">An error occurred while executing this query.</p>
          <button 
              onClick={() => onRerun(cell.question)}
              className="mt-3 flex items-center gap-1.5 text-sm font-medium text-semantic-error hover:text-semantic-error/80 transition-colors"
            >
              <RotateCcw className="w-4 h-4" />
              Try Again
          </button>
        </div>
      )}

      {cell.status === 'cancelled' && (
        <div className="text-sm text-primary-muted italic py-2">
          Query cancelled.
        </div>
      )}
    </div>
  );
}
