import { Fragment, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ChevronDown, ChevronRight, Download, Lock, Unlock, Users } from 'lucide-react';
import { api, errorMessage, type LogFormat } from '../api/client';
import { download } from '../lib/download';
import { ROLES, type AdminUser, type Role } from '../api/types';
import { useAuthStore } from '../store/useAuthStore';

const ROLE_HELP: Record<Role, string> = {
  viewer: 'reads only',
  editor: 'changes own data; risky changes wait for approval',
  approver: 'also approves other users’ changes',
  admin: 'everything, never waits; manages users and protected columns',
};

/** One user's tables: toggle which columns are protected. */
function Tables({ user }: { user: AdminUser }) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const { data, isLoading } = useQuery({ queryKey: ['admin-tables', user.id], queryFn: () => api.admin.tables(user.id) });
  const toggle = async (table: string, column: string, protectedId: string | null) => {
    setError(null);
    try {
      if (protectedId) await api.admin.unprotect(protectedId); else await api.admin.protect(user.id, table, column);
    } catch (e) {
      setError(errorMessage(e));
    }
    await qc.invalidateQueries({ queryKey: ['admin-tables', user.id] });
  };
  if (isLoading) return <p className="text-xs text-primary-muted">Loading tables…</p>;
  if (!data?.length) return <p className="text-xs text-primary-muted">No tables.</p>;
  return (
    <div className="grid gap-3 md:grid-cols-2">
      {data.map((t) => (
        <div key={t.table} className="bg-slate-ground border border-slate-hairline rounded-lg">
          <div className="px-3 py-1.5 border-b border-slate-hairline font-mono text-sm text-white">{t.table}</div>
          <ul>
            {t.columns.map((c) => (
              <li key={c.name} className="flex items-center justify-between px-3 py-1 text-xs font-mono">
                <span className={c.protected_id ? 'text-semantic-amber' : 'text-primary'}>{c.name}
                  <span className="text-primary-muted"> {c.type}</span></span>
                <button onClick={() => toggle(t.table, c.name, c.protected_id)}
                        aria-label={`${c.protected_id ? 'Unprotect' : 'Protect'} ${t.table}.${c.name}`}
                        className="p-1 text-primary-muted hover:text-white">
                  {c.protected_id ? <Lock className="w-3.5 h-3.5 text-semantic-amber" /> : <Unlock className="w-3.5 h-3.5" />}
                </button>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {error && <p role="alert" className="text-xs text-semantic-error">{error}</p>}
    </div>
  );
}

function Row({ u, self }: { u: AdminUser; self: boolean }) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const qc = useQueryClient();
  const change = async (role: Role) => {
    setError(null);
    try {
      await api.admin.setRole(u.id, role);
    } catch (e) {
      setError(errorMessage(e));
    }
    await qc.invalidateQueries({ queryKey: ['admin-users'] });
  };
  return (
    <Fragment>
      <tr className="border-b border-slate-hairline/60 align-top">
        <td className="py-2 pl-2">
          <button onClick={() => setOpen(!open)} aria-label={`${open ? 'Hide' : 'Show'} tables of ${u.email}`} className="text-primary-muted">
            {open ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
          </button>
        </td>
        <td className="py-2 pr-3 text-white">{u.email}{self && <span className="text-primary-muted"> (you)</span>}</td>
        <td className="py-2 pr-3">
          <select aria-label={`Role of ${u.email}`} value={u.role} disabled={self}
                  onChange={(e) => change(e.target.value as Role)}
                  className="bg-slate-ground border border-slate-hairline rounded px-2 py-1 text-sm text-primary disabled:opacity-50">
            {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
          <div className="text-xs text-primary-muted mt-1">{ROLE_HELP[u.role]}</div>
          {error && <div role="alert" className="text-xs text-semantic-error">{error}</div>}
        </td>
        <td className="py-2 pr-3 text-right text-primary-muted">{u.datasource_count}</td>
        <td className="py-2 pr-2 text-right whitespace-nowrap">
          {(['log', 'csv'] as LogFormat[]).map((fmt) => (
            <button key={fmt} aria-label={`Download change log of ${u.email} as ${fmt === 'log' ? 'text' : 'CSV'}`}
                    onClick={async () => {
                      try { download(await api.admin.userLog(u.id, fmt), `sqlsense_log_${u.email.split('@')[0]}.${fmt}`); }
                      catch (e) { setError(errorMessage(e)); }
                    }}
                    className="ml-1 inline-flex items-center gap-1 text-xs text-primary-muted hover:text-white border border-slate-hairline rounded px-2 py-0.5">
              <Download className="w-3 h-3" />.{fmt}
            </button>
          ))}
        </td>
      </tr>
      {open && (
        <tr className="border-b border-slate-hairline/60">
          <td />
          <td colSpan={4} className="pb-4 pr-2">
            <p className="text-xs text-primary-muted mb-2">Changes to a protected column wait for an approver.</p>
            <Tables user={u} />
          </td>
        </tr>
      )}
    </Fragment>
  );
}

/** Admins: set each user's access level and protect columns of their tables. */
export default function AdminUsers() {
  const me = useAuthStore((s) => s.user);
  const { data, isLoading, error } = useQuery({ queryKey: ['admin-users'], queryFn: () => api.admin.users() });
  return (
    <div className="min-h-screen bg-slate-ground text-primary">
      <div className="max-w-5xl mx-auto px-6 py-8 space-y-6">
        <div className="flex items-center gap-3">
          <Link to="/" aria-label="Back to workspace" className="text-primary-muted hover:text-white"><ArrowLeft className="w-5 h-5" /></Link>
          <Users className="w-5 h-5 text-accent-cyan" />
          <h1 className="text-xl font-semibold text-white">Users and access</h1>
        </div>
        {isLoading && <p className="text-sm text-primary-muted">Loading…</p>}
        {error && <p role="alert" className="text-sm text-semantic-error">{errorMessage(error)}</p>}
        {data && (
          <table className="w-full text-sm" aria-label="Users">
            <thead className="text-xs text-primary-muted text-left border-b border-slate-hairline">
              <tr><th className="w-8" /><th className="py-2 font-medium">User</th><th className="py-2 font-medium">Access level</th>
                <th className="py-2 pr-3 font-medium text-right">Datasources</th><th className="py-2 pr-2 font-medium text-right">Change log</th></tr>
            </thead>
            <tbody>{data.map((u) => <Row key={u.id} u={u} self={u.id === me?.id} />)}</tbody>
          </table>
        )}
      </div>
    </div>
  );
}
