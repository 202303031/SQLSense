import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { GitCommitHorizontal, Loader2, PencilLine, Undo2 } from 'lucide-react';
import { api, errorMessage } from '../../api/client';
import type { ChangeRequest, Datasource, ReuploadResponse, WorkSession } from '../../api/types';
import { invalidateAfterChange } from '../../lib/queryClient';
import { useAuthStore } from '../../store/useAuthStore';
import { sessionKey } from '../../lib/workSession';
import Modal from '../Modal';
import ChangeOutcome from '../changes/ChangeOutcome';
import ChangeReportView from '../changes/ChangeReportView';
import ConfirmControls from '../changes/ConfirmControls';

function touchedText(ws: WorkSession): string {
  const parts = Object.entries(ws.columns_touched).flatMap(([t, cols]) =>
    Object.keys(cols).map((c) => (c === '*' ? t : `${t}.${c}`)));
  return parts.length ? parts.join(', ') : 'none yet';
}

/** One table of a commit: its change report, then confirm (or wait for an approver). */
function CommitChange({ item }: { item: ReuploadResponse }) {
  const cr = item.change_request;
  const [change, setChange] = useState<ChangeRequest | null>(cr.status === 'previewed' ? null : cr);
  const table = cr.target_tables[0];
  const act = async (fn: () => Promise<ChangeRequest>) => {
    try {
      setChange(await fn());
      return null;
    } catch (e) {
      return errorMessage(e);
    } finally {
      await invalidateAfterChange();
    }
  };
  return (
    <section aria-label={`Commit ${table}`} className="space-y-4 border-b border-slate-hairline pb-6 last:border-b-0">
      <h3 className="font-mono text-white">{table}</h3>
      {item.report && <ChangeReportView report={item.report} />}
      {cr.approval_reasons.length > 0 && !change && (
        <p role="note" className="text-sm text-semantic-amber">
          Needs an approver: {cr.approval_reasons.join('; ')}. After you confirm, it waits for an approver or admin.
        </p>
      )}
      {!change || change.status === 'previewed' ? (
        <ConfirmControls confirmation={item.confirmation} phrase={table} expiresAt={cr.expires_at}
                         confirmLabel={`Commit ${table}`}
                         onConfirm={(phrase) => act(() => api.sql.confirm(cr.id, phrase))}
                         onReject={() => act(() => api.sql.reject(cr.id))} />
      ) : <ChangeOutcome change={change} />}
    </section>
  );
}

/** Commit: the server stages each changed copy and reports what replacing the original does. */
function CommitDialog({ ws, onClose }: { ws: WorkSession; onClose: () => void }) {
  const [items, setItems] = useState<ReuploadResponse[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    (async () => {
      try {
        if (ws.status === 'active') {
          const out = await api.workSessions.commit(ws.id);
          if (live) setItems(out.changes);
        } else {  // already committing (the dialog was closed): show its change requests again
          const crs = await Promise.all(ws.commit_change_request_ids.map((id) => api.sql.change(id)));
          if (live) setItems(crs.map((cr) => ({
            change_request: cr, report: (cr.preview as { report?: ReuploadResponse['report'] } | null)?.report as ReuploadResponse['report'],
            confirmation: cr.requires_phrase ? 'type_table_name' : 'confirm',
          })));
        }
      } catch (e) {
        if (live) setError(errorMessage(e));
      } finally {
        await invalidateAfterChange();
      }
    })();
    return () => { live = false; };
  }, [ws.id, ws.status, ws.commit_change_request_ids]);

  return (
    <Modal wide onClose={onClose} title="Commit the edit session">
      {error && <p role="alert" className="text-sm text-semantic-error">{error}</p>}
      {!items && !error && <p className="text-sm text-primary-muted flex items-center gap-2"><Loader2 className="w-4 h-4 animate-spin" />Comparing the copies with the originals…</p>}
      {items && items.length === 0 && <p role="status" className="text-sm text-white">Nothing had changed: the session is closed.</p>}
      {items && items.length > 0 && (
        <div className="space-y-6">
          <p className="text-sm text-primary-muted">
            Committing replaces each original table with its working copy. It is versioned and can be undone afterwards.
          </p>
          {items.map((item) => <CommitChange key={item.change_request.id} item={item} />)}
        </div>
      )}
    </Modal>
  );
}

/** The edit-session bar above the notebook: start one, or see it and commit or roll it back. */
export default function EditSession({ datasource }: { datasource: Datasource }) {
  const role = useAuthStore((s) => s.user?.role);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The session being committed: kept here so the dialog stays open after the session closes.
  const [committing, setCommitting] = useState<WorkSession | null>(null);
  const [confirmRollback, setConfirmRollback] = useState(false);
  const { data: ws } = useQuery({ queryKey: sessionKey(datasource.id), queryFn: () => api.workSessions.current(datasource.id) });

  useEffect(() => {  // leaving the page with an open session: the browser asks first
    if (!ws) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [ws]);

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
      await invalidateAfterChange();
    }
  };

  const dialog = committing && (
    <CommitDialog ws={committing} onClose={() => { setCommitting(null); void invalidateAfterChange(); }} />
  );
  if (role === 'viewer' || datasource.table_count === 0) return null;
  // The dialog keeps one place in the tree whatever the session's state, so it is not remounted
  // (and does not commit again) when the commit ends the session.
  return <>{dialog}{bar()}</>;

  function bar() {
  const btn = 'flex items-center gap-1.5 text-sm font-medium rounded-lg px-3 py-1.5 border transition-colors disabled:opacity-40';

  if (!ws) {
    return (
      <div className="flex items-center justify-end gap-3 text-sm">
        {error && <span role="alert" className="text-semantic-error">{error}</span>}
        <button onClick={() => run(() => api.workSessions.start(datasource.id))} disabled={busy}
                title="Work on a copy of this datasource's tables; the originals change only when you commit"
                className={`${btn} border-slate-hairline text-primary-muted hover:text-white`}>
          {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <PencilLine className="w-4 h-4" />}Start edit session
        </button>
      </div>
    );
  }

  return (
    <div role="region" aria-label="Edit session"
         className="bg-semantic-amber/5 border border-semantic-amber/30 rounded-xl px-4 py-3 space-y-2">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div className="text-sm">
          <div className="text-semantic-amber font-medium flex items-center gap-2">
            <PencilLine className="w-4 h-4" />
            {ws.status === 'committing' ? 'Committing the edit session' : 'Editing a working copy'}
          </div>
          <div className="text-primary-muted mt-0.5">
            {ws.statements} change{ws.statements === 1 ? '' : 's'} · columns: {touchedText(ws)}
            {ws.risky && ' · needs an approver to commit'}
          </div>
          <div className="text-xs text-primary-muted mt-0.5">
            {ws.status === 'committing' ? 'Waiting for confirmation or approval of the commit.'
              : <>The originals are unchanged until you commit{ws.expires_at && <> · rolls back if unused until {new Date(ws.expires_at).toLocaleString()}</>}.</>}
          </div>
        </div>
        <div className="flex gap-2">
          <button onClick={() => setCommitting(ws)} disabled={busy}
                  className={`${btn} border-accent-cyan/50 text-accent-cyan hover:text-white`}>
            <GitCommitHorizontal className="w-4 h-4" />{ws.status === 'committing' ? 'Open commit' : 'Commit…'}
          </button>
          <button onClick={() => setConfirmRollback(true)} disabled={busy}
                  className={`${btn} border-slate-hairline text-primary-muted hover:text-white`}>
            <Undo2 className="w-4 h-4" />Roll back
          </button>
        </div>
      </div>
      {confirmRollback && (
        <div className="flex items-center gap-3 text-sm">
          <span className="text-white">Roll back {ws.statements} change{ws.statements === 1 ? '' : 's'}? The originals stay as they are.</span>
          <button onClick={() => { setConfirmRollback(false); void run(() => api.workSessions.rollback(ws.id)); }}
                  className={`${btn} border-semantic-error/50 text-semantic-error`}>Yes, roll back</button>
          <button onClick={() => setConfirmRollback(false)} className="text-primary-muted hover:text-white">Cancel</button>
        </div>
      )}
      {error && <p role="alert" className="text-sm text-semantic-error">{error}</p>}
    </div>
  );
  }
}
