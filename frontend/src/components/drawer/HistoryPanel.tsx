import { useState } from 'react';
import { describeImpact } from '../../lib/columnImpact';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { api, errorMessage, type LogFormat } from '../../api/client';
import { download } from '../../lib/download';
import type { HistoryEntry } from '../../api/types';
import { undoChange } from '../../lib/runners';
import { when } from '../../lib/format';
import { ACTIONS, STATUSES, STATUS_CLS } from '../../lib/history';
import ClassBadge from '../changes/ClassBadge';
import ResultTable from '../notebook/ResultTable';
import { ChevronDown, ChevronRight, Download, RotateCcw } from 'lucide-react';

const PAGE = 50;

function Diff({ entryId }: { entryId: string }) {
  const { data, isLoading, error } = useQuery({ queryKey: ['history', 'diff', entryId], queryFn: () => api.history.diff(entryId) });
  if (isLoading) return <div className="text-xs text-primary-muted animate-pulse">Loading diff…</div>;
  if (error || !data) return <div className="text-xs text-semantic-error">Could not load the diff.</div>;
  return (
    <div className="space-y-2">
      {data.row_count && (
        <div className="text-xs text-primary-muted font-mono">rows {data.row_count.before ?? '—'} → {data.row_count.after ?? '—'}</div>
      )}
      {data.schema_changes.map((c) => (
        <div key={c.column} className="text-xs font-mono text-semantic-amber">
          {c.change} {c.column} {c.change === 'retyped' ? `${c.from} → ${c.to}` : c.type}
        </div>
      ))}
      {data.reason && <div className="text-xs text-primary-muted">{data.reason}</div>}
      {data.removed && data.removed.rows.length > 0 && (
        <ResultTable title="Removed / before" columns={data.removed.columns} rows={data.removed.rows} maxHeight="max-h-[200px]" />
      )}
      {data.added && data.added.rows.length > 0 && (
        <ResultTable title="Added / after" columns={data.added.columns} rows={data.added.rows} maxHeight="max-h-[200px]" />
      )}
      {data.available && !data.reason && !data.removed?.rows.length && !data.added?.rows.length && (
        <div className="text-xs text-primary-muted">No row differences.</div>
      )}
    </div>
  );
}

function Entry({ e }: { e: HistoryEntry }) {
  const [open, setOpen] = useState(false);
  const [undoError, setUndoError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const sql = e.final_sql_executed ?? e.generated_sql;
  const hasDiff = !!(e.before_snapshot_ref || e.after_version_ref);

  return (
    <li className="border-b border-slate-hairline/60 py-2.5">
      <button onClick={() => setOpen(!open)} className="w-full text-left flex items-start gap-2">
        {open ? <ChevronDown className="w-3.5 h-3.5 mt-1 text-primary-muted shrink-0" /> : <ChevronRight className="w-3.5 h-3.5 mt-1 text-primary-muted shrink-0" />}
        <div className="flex-1 min-w-0 space-y-1">
          <div className="flex items-center gap-2 text-xs">
            <span className="font-semibold text-white">{ACTIONS[e.action_type] ?? e.action_type}</span>
            <ClassBadge value={e.statement_class} />
            <span className={`font-mono ${STATUS_CLS[e.status] ?? 'text-primary-muted'}`}>{e.status.replace('_', ' ')}</span>
            <span className="ml-auto text-primary-muted whitespace-nowrap">{when(e.timestamp)}</span>
          </div>
          {e.original_nl_request && <div className="text-sm text-primary truncate">{e.original_nl_request}</div>}
          {sql && <div className="text-xs font-mono text-primary-muted truncate">{sql}</div>}
        </div>
      </button>
      {open && (
        <div className="pl-6 pt-2 space-y-2">
          {sql && <pre className="text-xs font-mono text-primary whitespace-pre-wrap bg-slate-ground border border-slate-hairline rounded p-2">{sql}</pre>}
          <div className="text-xs text-primary-muted space-x-3">
            {e.target_table && <span>table {e.target_table}</span>}
            {e.rows_affected !== null && <span>{e.rows_affected} rows</span>}
            {e.duration_ms !== null && <span>{e.duration_ms} ms</span>}
            {e.model_used && <span>{e.model_used}</span>}
          </div>
          {e.affected_columns && e.affected_columns.length > 0 && (
            <div className="text-xs text-primary-muted" aria-label="Columns changed">
              columns: {e.affected_columns.map((c) => (
                `${c.name} (${describeImpact(c)}${c.rows_changed !== undefined ? `, ${c.rows_changed} rows` : ''})`
              )).join(' · ')}
            </div>
          )}
          {e.error && <div className="text-xs text-semantic-error">{e.error}</div>}
          {hasDiff && <Diff entryId={e.id} />}
          {e.undo_available && e.change_request_id && (
            <button
              disabled={busy}
              onClick={async () => { setBusy(true); setUndoError(await undoChange(e.change_request_id!)); setBusy(false); }}
              className="flex items-center gap-1.5 text-xs font-medium text-primary-muted hover:text-white border border-slate-hairline rounded px-2 py-1 disabled:opacity-40"
            >
              <RotateCcw className="w-3.5 h-3.5" />{busy ? 'Undoing…' : 'Undo this change'}
            </button>
          )}
          {undoError && <div className="text-xs text-semantic-error">{undoError}</div>}
        </div>
      )}
    </li>
  );
}

/** Download the user's change log (all their datasources): time, action, table, columns, rows, approver, SQL. */
function LogDownload() {
  const [error, setError] = useState<string | null>(null);
  const get = async (fmt: LogFormat) => {
    setError(null);
    try {
      download(await api.history.exportLog(fmt), `sqlsense_change_log.${fmt}`);
    } catch (e) {
      setError(errorMessage(e));
    }
  };
  const btn = 'flex items-center gap-1 hover:text-white border border-slate-hairline rounded px-2 py-0.5';
  return (
    <div className="flex items-center gap-2 text-xs text-primary-muted">
      <span>Your change log:</span>
      <button onClick={() => get('log')} aria-label="Download change log as text" className={btn}><Download className="w-3 h-3" />.log</button>
      <button onClick={() => get('csv')} aria-label="Download change log as CSV" className={btn}><Download className="w-3 h-3" />.csv</button>
      {error && <span role="alert" className="text-semantic-error">{error}</span>}
    </div>
  );
}

/** The user's own audit history for this datasource (row-level security on the server). */
export default function HistoryPanel({ datasourceId }: { datasourceId: string }) {
  const [action, setAction] = useState('');
  const [status, setStatus] = useState('');
  const [offset, setOffset] = useState(0);
  const filters = { datasource_id: datasourceId, action_type: action, status, limit: PAGE, offset };
  const { data, isLoading, error } = useQuery({
    queryKey: ['history', datasourceId, filters], queryFn: () => api.history.list(filters), placeholderData: keepPreviousData,
  });
  const select = 'bg-slate-ground border border-slate-hairline rounded px-2 py-1 text-xs text-primary';

  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <select aria-label="Action" value={action} onChange={(e) => { setAction(e.target.value); setOffset(0); }} className={select}>
          <option value="">All actions</option>
          {Object.entries(ACTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select aria-label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }} className={select}>
          <option value="">All statuses</option>
          {STATUSES.map((s) => <option key={s} value={s}>{s.replace('_', ' ')}</option>)}
        </select>
      </div>
      <LogDownload />
      {isLoading && <div className="text-sm text-primary-muted animate-pulse">Loading history…</div>}
      {error && <div className="text-sm text-semantic-error">Could not load history.</div>}
      {data && data.items.length === 0 && <div className="text-sm text-primary-muted">Nothing here yet.</div>}
      {data && data.items.length > 0 && (
        <>
          <ul>{data.items.map((e) => <Entry key={e.id} e={e} />)}</ul>
          <div className="flex items-center justify-between text-xs text-primary-muted">
            <span>{offset + 1}–{offset + data.items.length} of {data.total}</span>
            <div className="flex gap-3">
              <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className="hover:text-white disabled:opacity-30">Newer</button>
              <button disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)} className="hover:text-white disabled:opacity-30">Older</button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
