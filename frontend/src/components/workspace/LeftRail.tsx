import { useWorkspaceStore } from '../../store/useWorkspaceStore';
import type { Datasource } from '../../api/types';
import { Database, Plus, GraduationCap, LogOut } from 'lucide-react';
import { useAuthStore } from '../../store/useAuthStore';
import { useState } from 'react';
import UploadDialog from './UploadDialog';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';

interface Props {
  datasources: Datasource[];
}

export default function LeftRail({ datasources }: Props) {
  const activeDatasourceId = useWorkspaceStore(state => state.activeDatasourceId);
  const setActiveDatasource = useWorkspaceStore(state => state.setActiveDatasource);
  const logout = useAuthStore(state => state.logout);
  const user = useAuthStore(state => state.user);
  const [showUpload, setShowUpload] = useState(false);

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
            <button
              key={ds.id}
              onClick={() => setActiveDatasource(ds.id)}
              className={`w-full text-left px-3 py-2 rounded-lg text-sm transition-colors flex flex-col ${
                activeDatasourceId === ds.id
                  ? 'bg-slate-hairline text-white'
                  : 'text-primary hover:bg-slate-hairline/50'
              }`}
            >
              <span className="font-medium truncate">{ds.name}</span>
              <span className="text-xs text-primary-muted mt-0.5 font-mono">
                {ds.table_count} tables • {(ds.row_count / 1000).toFixed(0)}k rows
              </span>
            </button>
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

      <div className="p-4 border-t border-slate-hairline">
        <div className="flex items-center justify-between">
          <span className="text-sm truncate text-primary-muted">{user?.email}</span>
          <button onClick={logout} className="text-primary-muted hover:text-white transition-colors">
            <LogOut className="w-4 h-4" />
          </button>
        </div>
      </div>
      
      {showUpload && <UploadDialog onClose={() => setShowUpload(false)} />}
    </div>
  );
}
