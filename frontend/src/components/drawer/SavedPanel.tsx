import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api, errorMessage } from '../../api/client';
import type { SavedQuery } from '../../api/types';
import { queryClient } from '../../lib/queryClient';
import { runSql } from '../../lib/runners';
import { when } from '../../lib/format';
import { Pencil, Play, Trash2 } from 'lucide-react';

const BADGE: Record<string, string> = {
  ok: 'text-accent-cyan border-accent-cyan/30',
  changed: 'text-semantic-amber border-semantic-amber/30',
  broken: 'text-semantic-error border-semantic-error/40',
  unknown: 'text-primary-muted border-slate-hairline',
};

function Item({ q, datasourceId }: { q: SavedQuery; datasourceId: string }) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(q.name);
  const [sql, setSql] = useState(q.sql);
  const [error, setError] = useState<string | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['saved'] });

  const save = async () => {
    setError(null);
    try {
      await api.savedQueries.update(q.id, { name: name.trim(), ...(sql !== q.sql ? { sql } : {}) });
      setEditing(false);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  const remove = async () => {
    if (!window.confirm(`Delete saved query "${q.name}"?`)) return;
    try {
      await api.savedQueries.delete(q.id);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  const input = 'w-full bg-slate-ground border border-slate-hairline rounded px-2 py-1 text-sm text-primary focus:outline-none focus:border-accent-cyan';

  return (
    <li className="border-b border-slate-hairline/60 py-3 space-y-2">
      {editing ? (
        <div className="space-y-2">
          <input aria-label="Name" value={name} onChange={(e) => setName(e.target.value)} className={input} />
          <textarea aria-label="SQL" value={sql} onChange={(e) => setSql(e.target.value)} rows={4} className={`${input} font-mono text-xs`} />
          <div className="flex gap-3 text-xs">
            <button onClick={save} disabled={!name.trim() || !sql.trim()} className="text-accent-cyan disabled:opacity-40">Save</button>
            <button onClick={() => { setEditing(false); setName(q.name); setSql(q.sql); }} className="text-primary-muted">Cancel</button>
          </div>
        </div>
      ) : (
        <>
          <div className="flex items-center gap-2">
            <span className="text-sm text-white truncate flex-1">{q.name}</span>
            {q.last_status && (
              <span className={`text-[10px] font-mono uppercase border rounded px-1.5 ${BADGE[q.last_status] ?? BADGE.unknown}`}
                    title={q.last_checked_at ? `checked ${when(q.last_checked_at)}` : undefined}>
                {q.last_status}
              </span>
            )}
          </div>
          <pre className="text-xs font-mono text-primary-muted whitespace-pre-wrap line-clamp-3">{q.sql}</pre>
          {q.last_error && <p className="text-xs text-semantic-error">{q.last_error}</p>}
          <div className="flex gap-3 text-xs text-primary-muted">
            <button onClick={() => runSql(datasourceId, q.sql)} className="flex items-center gap-1 hover:text-white"><Play className="w-3.5 h-3.5" />Run</button>
            <button onClick={() => setEditing(true)} className="flex items-center gap-1 hover:text-white"><Pencil className="w-3.5 h-3.5" />Edit</button>
            <button onClick={remove} className="flex items-center gap-1 hover:text-semantic-error"><Trash2 className="w-3.5 h-3.5" />Delete</button>
          </div>
        </>
      )}
      {error && <p className="text-xs text-semantic-error">{error}</p>}
    </li>
  );
}

/** Saved read queries. Change reports re-check them and set their status. */
export default function SavedPanel({ datasourceId }: { datasourceId: string }) {
  const { data, isLoading, error } = useQuery({ queryKey: ['saved', datasourceId], queryFn: () => api.savedQueries.list(datasourceId) });
  if (isLoading) return <div className="text-sm text-primary-muted animate-pulse">Loading saved queries…</div>;
  if (error) return <div className="text-sm text-semantic-error">Could not load saved queries.</div>;
  if (!data?.length) {
    return <div className="text-sm text-primary-muted">No saved queries. Use "Save query" under a result to keep one.</div>;
  }
  return <ul>{data.map((q) => <Item key={q.id} q={q} datasourceId={datasourceId} />)}</ul>;
}
