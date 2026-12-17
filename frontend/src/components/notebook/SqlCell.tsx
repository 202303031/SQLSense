import type { NotebookCell } from '../../store/cells';
import { changeAction } from '../../lib/runners';
import { SqlBlock } from './QueryCell';
import ResultTable from './ResultTable';
import SaveQueryButton from './SaveQueryButton';
import ClassBadge from '../changes/ClassBadge';
import ChangePreviewCard from '../changes/ChangePreviewCard';
import ConfirmControls from '../changes/ConfirmControls';
import ChangeOutcome from '../changes/ChangeOutcome';

interface Props {
  cell: NotebookCell;
  datasourceId: string;
}

/** SQL typed by the user: a read with its results, or a write with preview → confirm → undo. */
export default function SqlCell({ cell, datasourceId }: Props) {
  const c = cell.classification;
  const pending = cell.preview && (!cell.change || cell.change.status === 'previewed');

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-xs font-mono font-semibold uppercase tracking-wider text-primary-muted">
        SQL {c && <ClassBadge value={c.statement_class} />}
      </div>
      <SqlBlock sql={cell.input} />

      {cell.status === 'running' && <div className="text-xs font-mono text-accent-cyan animate-pulse">running…</div>}

      {cell.status === 'error' && (
        <div className="bg-semantic-error/10 border border-semantic-error/20 rounded-lg p-4 text-sm text-semantic-error">
          {cell.error}
          {c && c.reasons.length > 0 && c.reasons.join('; ') !== cell.error && (
            <div className="mt-1 text-xs opacity-80">{c.reasons.join('; ')}</div>
          )}
        </div>
      )}

      {cell.read && (
        <div className="space-y-3 animate-fade-slide-in">
          <ResultTable columns={cell.read.columns} rows={cell.read.rows} durationMs={cell.read.duration_ms}
                       truncated={cell.read.truncated} truncatedReason={cell.read.truncated_reason} />
          <SaveQueryButton sql={cell.read.sql} datasourceId={datasourceId} />
        </div>
      )}

      {cell.preview && (
        <div className="bg-slate-panel/50 border border-slate-hairline rounded-lg p-4 space-y-4 animate-fade-slide-in">
          <ChangePreviewCard preview={cell.preview} />
          {pending ? (
            <ConfirmControls
              confirmation={cell.preview.confirmation}
              phrase={cell.preview.target_tables[0]}
              expiresAt={cell.preview.expires_at}
              onConfirm={(phrase) => changeAction(datasourceId, cell.id, 'confirm', phrase)}
              onReject={() => changeAction(datasourceId, cell.id, 'reject')}
            />
          ) : cell.change && (
            <ChangeOutcome change={cell.change} onUndo={() => changeAction(datasourceId, cell.id, 'undo')}
                           onWithdraw={() => changeAction(datasourceId, cell.id, 'reject')} />
          )}
        </div>
      )}
    </div>
  );
}
