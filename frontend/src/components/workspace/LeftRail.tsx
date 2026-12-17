import { useWorkspaceStore } from '../../store/useWorkspaceStore';
import type { Datasource } from '../../api/types';
import { Database, FileText, Plus, GraduationCap, LogOut, RefreshCw, ScrollText, ShieldCheck, Users } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useAuthStore } from '../../store/useAuthStore';
import { useState } from 'react';
import UploadDialog from './UploadDialog';
import ReuploadDialog from './ReuploadDialog';
import Modal from '../Modal';
import { useOpenSession } from '../../lib/workSession';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';

interface Props {
  datasources: Datasource[];
}

export default function LeftRail({ datasources }: Props) {
  const activeDatasourceId = useWorkspaceStore(state => state.activeDatasourceId);
  const setActiveDatasource = useWorkspaceStore(state => state.setActiveDatasource);
  const logout = useAuthStore(state => state.logout);
  const openSession = useOpenSession(activeDatasourceId);
  const [askSignOut, setAskSignOut] = useState(false);
  const user = useAuthStore(state => state.user);
  const [showUpload, setShowUpload] = useState(false);
  const [reupload, setReupload] = useState<Datasource | null>(null);

  const { data: practiceProblems } = useQuery({
    queryKey: ['practice_problems'],
    queryFn: api.practice.list
  });

  return (
    <div className="flex flex-col h-full overflow-y-auto relative">
      <div className="p-4 border-b border-slate-hairline flex items-center justify-between">
        <h1 className="font-bold text-lg tracking-tight text-white flex items-center gap-2">
          <Database className="w-5 h-5 text-accent-cyan" />
          SQLSense
        </h1>
      </div>

      <div className="p-4 flex-1">
        <div className="flex items-center justify-between mb-3 text-xs font-semibold text-primary-muted uppercase tracking-wider">
          <span>My Datasources</span>
          <button 
            onClick={() => setShowUpload(true)}
            className="hover:text-white transition-colors" 
            title="Upload new datasource"
          >
            <Plus className="w-4 h-4" />
          </button>
        </div>

        <div className="space-y-1">
          {datasources.map(ds => (
            <div key={ds.id} className="relative group/ds">
              <button
                onClick={() => setActiveDatasource(ds.id)}
                className={`w-full text-left px-3 py-2 pr-9 rounded-lg text-sm transition-colors flex flex-col ${
                  activeDatasourceId === ds.id
                    ? 'bg-slate-hairline text-white'
                    : 'text-primary hover:bg-slate-hairline/50'
                }`}
              >
                <span className="font-medium truncate flex items-center gap-1.5">
                  {ds.source_kind === 'pdf' && <FileText className="w-3.5 h-3.5 shrink-0 text-primary-muted" aria-label="PDF" />}
                  {ds.name}
                </span>
                <span className="text-xs text-primary-muted mt-0.5 font-mono">
                  {ds.table_count} tables • {ds.row_count.toLocaleString()} rows
                </span>
              </button>
              {ds.table_count > 0 && <button
                onClick={() => setReupload(ds)}
                className="absolute right-2 top-1/2 -translate-y-1/2 p-1.5 rounded text-primary-muted hover:text-white opacity-0 group-hover/ds:opacity-100 focus:opacity-100 transition-opacity"
                title="Re-upload data…"
                aria-label={`Re-upload data for ${ds.name}`}
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </button>}
            </div>
          ))}
          {datasources.length === 0 && (
            <div className="text-sm text-primary-muted px-3 py-2">
              No datasources yet.
            </div>
          )}
        </div>

        <div className="mt-8 flex items-center justify-between mb-3 text-xs font-semibold text-primary-muted uppercase tracking-wider">
          <span>Practice Mode</span>
        </div>
        <div className="space-y-1">
          {practiceProblems?.map(prob => (
            <button 
              key={prob.id}
              onClick={() => {
                if (prob.datasource_id) setActiveDatasource(prob.datasource_id);
              }}
              className="w-full text-left px-3 py-2 rounded-lg text-sm text-primary hover:bg-slate-hairline/50 transition-colors flex items-center gap-2"
            >
              <GraduationCap className="w-4 h-4 text-primary-muted" />
              <span>{prob.title}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="p-4 border-t border-slate-hairline space-y-3">
        {(user?.role === 'approver' || user?.role === 'admin') && <ApprovalsLink />}
        {user?.role === 'admin' && (
          <Link to="/admin/users" className="flex items-center gap-2 text-sm text-primary-muted hover:text-white transition-colors">
            <Users className="w-4 h-4" />Users and access
          </Link>
        )}
        {user?.role === 'admin' && (
          <Link to="/admin/history" className="flex items-center gap-2 text-sm text-primary-muted hover:text-white transition-colors">
            <ScrollText className="w-4 h-4" />All history (admin)
          </Link>
        )}
        <div className="flex items-center justify-between">
          <span className="text-sm truncate text-primary-muted" title={user?.email}>
            {user?.email}{user?.role && <span className="block text-xs font-mono">{user.role}</span>}
          </span>
          <button onClick={() => (openSession ? setAskSignOut(true) : logout())} aria-label="Sign out" title="Sign out" className="text-primary-muted hover:text-white transition-colors">
            <LogOut className="w-4 h-4" />
          </button>
        </div>
      </div>
      
      {askSignOut && openSession && (
        <Modal title="You have an open edit session" onClose={() => setAskSignOut(false)}>
          <div className="space-y-4 text-sm">
            <p className="text-primary">
              Its {openSession.statements} change{openSession.statements === 1 ? '' : 's'} are only in the working copy.
              Keep it to commit later (it rolls back by itself after a long idle time), or roll it back now.
            </p>
            <div className="flex justify-end gap-3">
              <button onClick={() => setAskSignOut(false)} className="px-3 py-1.5 text-primary-muted hover:text-white">Cancel</button>
              <button onClick={async () => { await api.workSessions.rollback(openSession.id).catch(() => undefined); logout(); }}
                      className="px-3 py-1.5 rounded-lg border border-semantic-error/50 text-semantic-error">Roll back and sign out</button>
              <button onClick={() => logout()} className="px-3 py-1.5 rounded-lg bg-accent-cyan text-slate-ground font-medium">Keep it and sign out</button>
            </div>
          </div>
        </Modal>
      )}
      {showUpload && <UploadDialog onClose={() => setShowUpload(false)} />}
      {reupload && <ReuploadDialog datasource={reupload} onClose={() => setReupload(null)} />}
    </div>
  );
}

/** Approvals, with how many changes wait for a decision (checked every 30 s). */
function ApprovalsLink() {
  const { data } = useQuery({ queryKey: ['approvals', 'count'], queryFn: () => api.approvals.count(), refetchInterval: 30_000 });
  const n = data?.pending ?? 0;
  return (
    <Link to="/approvals" className="flex items-center gap-2 text-sm text-primary-muted hover:text-white transition-colors">
      <ShieldCheck className="w-4 h-4" />Approvals
      {n > 0 && <span aria-label={`${n} waiting`} className="ml-auto text-xs font-mono bg-semantic-amber text-slate-ground rounded-full px-2">{n}</span>}
    </Link>
  );
}
