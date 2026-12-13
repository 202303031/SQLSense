import { useState } from 'react';
import type { ChangeRequest } from '../../api/types';
import { CheckCircle2, RotateCcw, XCircle } from 'lucide-react';

interface Props {
  change: ChangeRequest;
  /** Returns an error message, or null on success. */
  onUndo?: () => Promise<string | null>;
}

/** The state of a change after it was confirmed, rejected or undone. */
export default function ChangeOutcome({ change, onUndo }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const canUndo = change.status === 'executed' && !!change.preview?.undo_available && !!onUndo;

  const text: Record<string, string> = {
    executed: `Done: ${change.rows_affected ?? 0} row${change.rows_affected === 1 ? '' : 's'} affected.`,
    undone: 'Undone: the table is back to how it was before this change.',
    rejected: 'Rejected: nothing was changed.',
    expired: 'The preview expired before it was confirmed: nothing was changed.',
    failed: `Failed and rolled back: ${change.error ?? 'unknown error'}`,
  };
  const ok = change.status === 'executed' || change.status === 'undone';

  return (
    <div className="space-y-2">
      <p className={`flex items-start gap-2 text-sm ${ok ? 'text-white' : change.status === 'failed' ? 'text-semantic-error' : 'text-primary-muted'}`}>
        {ok ? <CheckCircle2 className="w-4 h-4 mt-0.5 text-accent-cyan shrink-0" /> : <XCircle className="w-4 h-4 mt-0.5 shrink-0" />}
        {text[change.status] ?? `Status: ${change.status}`}
      </p>
      {canUndo && (
        <button
          onClick={async () => {
            setBusy(true);
            setError(await onUndo!());
            setBusy(false);
          }}
          disabled={busy}
          className="flex items-center gap-1.5 text-sm font-medium text-primary-muted hover:text-white border border-slate-hairline rounded-lg px-3 py-1.5 transition-colors disabled:opacity-40"
        >
          <RotateCcw className="w-4 h-4" />
          {busy ? 'Undoing…' : 'Undo'}
        </button>
      )}
      {error && <p role="alert" className="text-sm text-semantic-error">{error}</p>}
    </div>
  );
}
