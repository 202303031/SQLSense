import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { CheckCircle2, Clock, RotateCcw, XCircle } from 'lucide-react';
import { api } from '../../api/client';
import type { ChangeRequest } from '../../api/types';
import { invalidateAfterChange } from '../../lib/queryClient';

interface Props {
  change: ChangeRequest;
  /** Returns an error message, or null on success. */
  onUndo?: () => Promise<string | null>;
  /** Withdraw a change that waits for an approver. Returns an error message, or null. */
  onWithdraw?: () => Promise<string | null>;
}

const POLL_MS = 5000;

/** The state of a change after it was confirmed, rejected or undone. A change that waits for an
 *  approver is followed until it is decided. */
export default function ChangeOutcome({ change, onUndo, onWithdraw }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const waiting = change.status === 'pending_approval';
  const { data: live } = useQuery({
    queryKey: ['change', change.id],
    queryFn: () => api.sql.change(change.id),
    enabled: waiting,
    initialData: change,
    refetchInterval: (q) => (q.state.data?.status === 'pending_approval' ? POLL_MS : false),
  });
  const c = (waiting ? live : change) ?? change;
  const decided = waiting && c.status !== 'pending_approval';
  useEffect(() => { if (decided) void invalidateAfterChange(); }, [decided]);

  const canUndo = c.status === 'executed' && !!c.preview?.undo_available && !!onUndo;
  const note = c.approval_note ? `: ${c.approval_note}` : '';
  const text: Record<string, string> = {
    executed: `Done: ${c.rows_affected ?? 0} row${c.rows_affected === 1 ? '' : 's'} affected.`
      + (c.approval_status === 'approved' ? ` Approved${note}` : ''),
    pending_approval: 'Waiting for an approver. Nothing has changed yet.',
    undone: 'Undone: the table is back to how it was before this change.',
    rejected: c.approval_status === 'rejected' ? `Rejected by an approver${note}`
      : c.approval_status === 'withdrawn' ? 'Withdrawn: nothing was changed.' : 'Rejected: nothing was changed.',
    expired: c.approval_status === 'expired' ? 'Not decided in time: nothing was changed.'
      : 'The preview expired before it was confirmed: nothing was changed.',
    stale: `Not run${note}. Preview it again.`,
    failed: `Failed and rolled back: ${c.error ?? 'unknown error'}`,
  };
  const ok = c.status === 'executed' || c.status === 'undone';
  const Icon = ok ? CheckCircle2 : c.status === 'pending_approval' ? Clock : XCircle;

  const run = async (fn: () => Promise<string | null>) => {
    setBusy(true);
    setError(await fn());
    setBusy(false);
  };

  return (
    <div className="space-y-2">
      <p role="status" className={`flex items-start gap-2 text-sm ${ok ? 'text-white'
        : c.status === 'failed' ? 'text-semantic-error' : c.status === 'pending_approval' ? 'text-semantic-amber' : 'text-primary-muted'}`}>
        <Icon className={`w-4 h-4 mt-0.5 shrink-0 ${ok ? 'text-accent-cyan' : ''}`} />
        {text[c.status] ?? `Status: ${c.status}`}
      </p>
      {c.status === 'pending_approval' && c.approval_reasons.length > 0 && (
        <p className="text-xs text-primary-muted pl-6">Why: {c.approval_reasons.join('; ')}</p>
      )}
      {c.status === 'pending_approval' && onWithdraw && (
        <button onClick={() => run(onWithdraw)} disabled={busy}
                className="text-sm font-medium text-primary-muted hover:text-white border border-slate-hairline rounded-lg px-3 py-1.5 disabled:opacity-40">
          {busy ? 'Withdrawing…' : 'Withdraw request'}
        </button>
      )}
      {canUndo && (
        <button
          onClick={() => run(onUndo!)}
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
