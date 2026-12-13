import { useState } from 'react';
import { Bookmark, BookmarkCheck } from 'lucide-react';
import { api, errorMessage } from '../../api/client';
import { queryClient } from '../../lib/queryClient';

interface Props {
  sql: string;
  datasourceId: string;
  nlQuestion?: string;
}

/** Save a read query, so change reports re-check it when its tables change. */
export default function SaveQueryButton({ sql, datasourceId, nlQuestion }: Props) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(nlQuestion?.slice(0, 80) ?? '');
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (saved) {
    return <span className="flex items-center gap-1.5 text-sm text-accent-cyan"><BookmarkCheck className="w-4 h-4" />Saved</span>;
  }
  if (!editing) {
    return (
      <button onClick={() => setEditing(true)}
              className="flex items-center gap-1.5 text-sm font-medium text-primary-muted hover:text-white transition-colors">
        <Bookmark className="w-4 h-4" />Save query
      </button>
    );
  }
  const save = async () => {
    setError(null);
    try {
      await api.savedQueries.create({ name: name.trim(), sql, datasource_id: datasourceId, nl_question: nlQuestion ?? null });
      setSaved(true);
      void queryClient.invalidateQueries({ queryKey: ['saved'] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  return (
    <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Name"
             aria-label="Saved query name"
             className="bg-slate-ground border border-slate-hairline rounded-lg px-2 py-1 text-sm text-primary focus:outline-none focus:border-accent-cyan" />
      <button type="submit" disabled={!name.trim()} className="text-sm text-accent-cyan disabled:opacity-40">Save</button>
      <button type="button" onClick={() => setEditing(false)} className="text-sm text-primary-muted">Cancel</button>
      {error && <span className="text-sm text-semantic-error">{error}</span>}
    </form>
  );
}
