import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Loader2, ShieldCheck } from 'lucide-react';
import { api, errorMessage } from '../api/client';
import type { ApprovalItem } from '../api/types';
import { previewOf } from '../lib/approvals';
import ChangePreviewCard from '../components/changes/ChangePreviewCard';
import { SqlBlock } from '../components/notebook/QueryCell';
import { when } from '../lib/format';

function Request({ cr, onDecided }: { cr: ApprovalItem; onDecided: (outcome: string) => void }) {
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState<'approve' | 'reject' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const qc = useQueryClient();

  const decide = async (action: 'approve' | 'reject') => {
    setBusy(action);
    setError(null);
    try {
      const out = action === 'approve' ? await api.approvals.approve(cr.id, note) : await api.approvals.reject(cr.id, note);
      onDecided(out.status === 'executed' ? `Approved ${cr.requester_email}'s change: ${out.rows_affected ?? 0} rows affected.`
        : `Rejected ${cr.requester_email}'s change.`);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(null);
      await qc.invalidateQueries({ queryKey: ['approvals'] });
    }
  };

  return (
    <article aria-label={`Request from ${cr.requester_email}`}
             className="bg-slate-panel/50 border border-slate-hairline rounded-xl p-5 space-y-4">
      <header className="flex items-start justify-between gap-4 text-sm">
        <div>
          <div className="text-white font-medium">{cr.requester_email}</div>
          <div className="text-primary-muted text-xs">
            {cr.datasource_name ?? 'no datasource'} · asked {when(cr.created_at ?? '')}
            {cr.expires_at && <> · expires {when(cr.expires_at)}</>}
          </div>
        </div>
        <ul className="flex flex-wrap gap-1.5 justify-end">
          {cr.approval_reasons.map((r) => (
            <li key={r} className="text-xs text-semantic-amber border border-semantic-amber/30 rounded px-2 py-0.5">{r}</li>
          ))}
        </ul>
      </header>
      <SqlBlock sql={cr.sql} />
      <ChangePreviewCard preview={previewOf(cr)} />
      {(
        <div className="space-y-2">
          <label className="block text-sm text-primary-muted">
            Note to the requester (required to reject)
            <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2}
                      className="mt-1 block w-full bg-slate-ground border border-slate-hairline rounded-lg px-3 py-2 text-sm text-primary" />
          </label>
          <div className="flex gap-3">
            <button onClick={() => decide('approve')} disabled={!!busy}
                    className="flex items-center gap-2 px-4 py-1.5 rounded-lg text-sm font-medium bg-accent-cyan text-slate-ground hover:bg-white disabled:opacity-40">
              {busy === 'approve' && <Loader2 className="w-4 h-4 animate-spin" />}Approve and run
            </button>
            <button onClick={() => decide('reject')} disabled={!!busy || !note.trim()}
                    className="px-4 py-1.5 rounded-lg text-sm font-medium border border-slate-hairline text-primary-muted hover:text-white disabled:opacity-40">
              Reject
            </button>
          </div>
          {error && <p role="alert" className="text-sm text-semantic-error">{error}</p>}
        </div>
      )}
    </article>
  );
}

/** Other users' changes that wait for an approver (approvers and admins). */
export default function Approvals() {
  const [decided, setDecided] = useState<string[]>([]);
  const { data, isLoading, error } = useQuery({
    queryKey: ['approvals', 'pending'], queryFn: () => api.approvals.list('pending'), refetchInterval: 15_000,
  });
  return (
    <div className="min-h-screen bg-slate-ground text-primary">
      <div className="max-w-5xl mx-auto px-6 py-8 space-y-6">
        <div className="flex items-center gap-3">
          <Link to="/" aria-label="Back to workspace" className="text-primary-muted hover:text-white"><ArrowLeft className="w-5 h-5" /></Link>
          <ShieldCheck className="w-5 h-5 text-accent-cyan" />
          <h1 className="text-xl font-semibold text-white">Approvals</h1>
        </div>
        <p className="text-sm text-primary-muted">
          Changes that need a second person. Approving runs the change as its requester, after checking that the
          data has not moved since their preview. You cannot decide on your own requests.
        </p>
        {isLoading && <p className="text-sm text-primary-muted">Loading…</p>}
        {error && <p role="alert" className="text-sm text-semantic-error">{errorMessage(error)}</p>}
        {decided.length > 0 && (
          <section aria-label="Decided just now" className="space-y-1">
            {decided.map((d, i) => <p key={i} role="status" className="text-sm text-white">{d}</p>)}
          </section>
        )}
        {data && data.length === 0 && <p className="text-sm text-primary-muted">Nothing is waiting for approval.</p>}
        {data?.map((cr) => <Request key={cr.id} cr={cr} onDecided={(d) => setDecided((x) => [d, ...x])} />)}
      </div>
    </div>
  );
}
