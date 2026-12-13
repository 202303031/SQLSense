import { Fragment, useState } from 'react';
import { Link } from 'react-router-dom';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { ArrowLeft, ChevronDown, ChevronRight, Download, Loader2 } from 'lucide-react';
import { api, errorMessage } from '../api/client';
import type { AdminHistoryEntry, AdminHistoryFilters } from '../api/types';
import ClassBadge from '../components/changes/ClassBadge';
import { when } from '../lib/format';
import { ACTIONS, STATUSES, STATUS_CLS } from '../lib/history';

const PAGE = 50;
const CLASSES = ['READ', 'WRITE', 'DDL', 'DANGEROUS'];
const field = 'bg-slate-ground border border-slate-hairline rounded px-2 py-1 text-xs text-primary';

/** A date input (yyyy-mm-dd) as the start or the end of that day, in the browser's time zone. */
function dayBound(day: string, end: boolean): string | undefined {
  if (!day) return undefined;
  const d = new Date(`${day}T00:00:00`);
  if (end) d.setDate(d.getDate() + 1);
  return d.toISOString();
}

function download(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement('a'), { href: url, download: name });
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function Row({ e }: { e: AdminHistoryEntry }) {
  const [open, setOpen] = useState(false);
  const sql = e.final_sql_executed ?? e.generated_sql;
  return (
    <Fragment>
      <tr onClick={() => setOpen(!open)} className="border-b border-slate-hairline/60 hover:bg-slate-panel/60 cursor-pointer align-top">
        <td className="py-2 pl-2 pr-1">
          {open ? <ChevronDown className="w-3.5 h-3.5 text-primary-muted" /> : <ChevronRight className="w-3.5 h-3.5 text-primary-muted" />}
        </td>
        <td className="py-2 pr-3 whitespace-nowrap text-primary-muted" title={e.timestamp}>{when(e.timestamp)}</td>
        <td className="py-2 pr-3 max-w-[14rem] truncate text-primary" title={e.email}>{e.email}</td>
        <td className="py-2 pr-3 whitespace-nowrap font-semibold text-white">{ACTIONS[e.action_type] ?? e.action_type}</td>
        <td className="py-2 pr-3"><ClassBadge value={e.statement_class} /></td>
        <td className={`py-2 pr-3 font-mono whitespace-nowrap ${STATUS_CLS[e.status] ?? 'text-primary-muted'}`}>{e.status.replace('_', ' ')}</td>
        <td className="py-2 pr-3 font-mono text-primary-muted">{e.target_table ?? ''}</td>
        <td className="py-2 pr-3 text-right text-primary-muted">{e.rows_affected ?? ''}</td>
        <td className="py-2 pr-2 max-w-[24rem] truncate font-mono text-primary-muted">{e.original_nl_request ?? sql ?? ''}</td>
      </tr>
      {open && (
        <tr className="border-b border-slate-hairline/60">
          <td />
          <td colSpan={8} className="pb-3 pr-2 space-y-2">
            {e.original_nl_request && <div className="text-sm text-primary">{e.original_nl_request}</div>}
            {sql && <pre className="text-xs font-mono text-primary whitespace-pre-wrap bg-slate-ground border border-slate-hairline rounded p-2">{sql}</pre>}
            <div className="text-xs text-primary-muted space-x-3">
              <span>user {e.user_id}</span>
              {e.session_id && <span>session {e.session_id.slice(0, 8)}</span>}
              {e.datasource_id && <span>datasource {e.datasource_id.slice(0, 8)}</span>}
              {e.duration_ms !== null && <span>{e.duration_ms} ms</span>}
              {e.model_used && <span>{e.model_used}</span>}
              <span>{new Date(e.timestamp).toLocaleString()}</span>
            </div>
            {e.error && <div className="text-xs text-semantic-error">{e.error}</div>}
          </td>
        </tr>
      )}
    </Fragment>
  );
}

/** Everyone's audit history, for admins (the server refuses anyone else with 403). */
export default function AdminHistory() {
  const [email, setEmail] = useState('');
  const [action, setAction] = useState('');
  const [status, setStatus] = useState('');
  const [cls, setCls] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [offset, setOffset] = useState(0);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const filters: AdminHistoryFilters = {
    email: email.trim() || undefined, action_type: action || undefined, status: status || undefined,
    statement_class: cls || undefined, date_from: dayBound(from, false), date_to: dayBound(to, true),
  };
  const { data, isLoading, isFetching, error } = useQuery({
    queryKey: ['admin-history', filters, offset],
    queryFn: () => api.admin.history({ ...filters, limit: PAGE, offset }),
    placeholderData: keepPreviousData,
  });

  const change = (set: (v: string) => void) => (e: { target: { value: string } }) => { set(e.target.value); setOffset(0); };

  async function exportCsv() {
    setExporting(true);
    setExportError(null);
    try {
      download(await api.admin.exportCsv(filters), `sqlsense_audit_${new Date().toISOString().slice(0, 10)}.csv`);
    } catch (err) {
      setExportError(errorMessage(err));
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className="h-screen overflow-y-auto bg-slate-ground text-primary">
      <div className="max-w-7xl mx-auto px-6 py-6 space-y-4">
        <div className="flex items-center gap-3">
          <Link to="/" className="text-primary-muted hover:text-white" aria-label="Back to the workspace">
            <ArrowLeft className="w-5 h-5" />
          </Link>
          <h1 className="text-lg font-semibold text-white">All history</h1>
          <span className="text-sm text-primary-muted">every user's questions, reads and changes</span>
          <button onClick={exportCsv} disabled={exporting}
                  className="ml-auto flex items-center gap-1.5 text-sm font-medium border border-slate-hairline rounded-lg px-3 py-1.5 hover:text-white hover:border-accent-cyan disabled:opacity-50">
            {exporting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Download className="w-4 h-4" />}
            Export CSV
          </button>
        </div>
        {exportError && <p role="alert" className="text-sm text-semantic-error">{exportError}</p>}

        <div className="flex flex-wrap items-center gap-2">
          <input aria-label="User email" placeholder="User email contains…" value={email} onChange={change(setEmail)}
                 className={`${field} w-56`} />
          <select aria-label="Action" value={action} onChange={change(setAction)} className={field}>
            <option value="">All actions</option>
            {Object.entries(ACTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <select aria-label="Statement class" value={cls} onChange={change(setCls)} className={field}>
            <option value="">All classes</option>
            {CLASSES.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <select aria-label="Status" value={status} onChange={change(setStatus)} className={field}>
            <option value="">All statuses</option>
            {STATUSES.map((s) => <option key={s} value={s}>{s.replace('_', ' ')}</option>)}
          </select>
          <label className="text-xs text-primary-muted flex items-center gap-1">
            From <input type="date" aria-label="From" value={from} onChange={change(setFrom)} className={field} />
          </label>
          <label className="text-xs text-primary-muted flex items-center gap-1">
            To <input type="date" aria-label="To" value={to} onChange={change(setTo)} className={field} />
          </label>
          {isFetching && !isLoading && <Loader2 className="w-4 h-4 animate-spin text-primary-muted" />}
        </div>

        {isLoading && <div className="text-sm text-primary-muted animate-pulse">Loading history…</div>}
        {error && <div role="alert" className="text-sm text-semantic-error">{errorMessage(error)}</div>}
        {data && data.items.length === 0 && <div className="text-sm text-primary-muted">No entries match.</div>}
        {data && data.items.length > 0 && (
          <>
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left text-primary-muted border-b border-slate-hairline">
                  <th className="w-6" /><th className="py-2 pr-3 font-medium">When</th><th className="py-2 pr-3 font-medium">User</th>
                  <th className="py-2 pr-3 font-medium">Action</th><th className="py-2 pr-3 font-medium">Class</th>
                  <th className="py-2 pr-3 font-medium">Status</th><th className="py-2 pr-3 font-medium">Table</th>
                  <th className="py-2 pr-3 font-medium text-right">Rows</th><th className="py-2 pr-2 font-medium">Question / SQL</th>
                </tr>
              </thead>
              <tbody>{data.items.map((e) => <Row key={e.id} e={e} />)}</tbody>
            </table>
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
    </div>
  );
}
