import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';
import type { TableVersion } from '../../api/types';
import { when } from '../../lib/format';
import VersionReportModal from '../changes/VersionReportModal';
import { Table as TableIcon } from 'lucide-react';

/** Every version of every table in this datasource; a version opens its change report. */
export default function VersionsPanel({ datasourceId }: { datasourceId: string }) {
  const [open, setOpen] = useState<string | null>(null);
  const { data, isLoading, error } = useQuery({ queryKey: ['versions', datasourceId], queryFn: () => api.datasources.versions(datasourceId) });
  const byTable = useMemo(() => {
    const m = new Map<string, TableVersion[]>();
    for (const v of data ?? []) m.set(v.table, [...(m.get(v.table) ?? []), v]);
    return [...m.entries()];
  }, [data]);

  if (isLoading) return <div className="text-sm text-primary-muted animate-pulse">Loading versions…</div>;
  if (error) return <div className="text-sm text-semantic-error">Could not load versions.</div>;
  if (!byTable.length) return <div className="text-sm text-primary-muted">No versions recorded yet.</div>;

  return (
    <div className="space-y-6">
      {byTable.map(([table, versions]) => (
        <div key={table}>
          <div className="flex items-center gap-2 mb-2">
            <TableIcon className="w-4 h-4 text-primary-muted" />
            <span className="font-mono text-sm font-semibold text-white">{table}</span>
          </div>
          <ul className="bg-slate-ground rounded-lg border border-slate-hairline divide-y divide-slate-hairline/60">
            {versions.map((v) => (
              <li key={v.id}>
                <button onClick={() => setOpen(v.id)} className="w-full text-left px-3 py-2 hover:bg-slate-panel/60 transition-colors">
                  <div className="flex items-center gap-2 text-xs">
                    <span className="font-mono text-white">v{v.version}</span>
                    <span className="text-primary">{v.action}</span>
                    {v.is_dropped && <span className="text-semantic-error">dropped</span>}
                    <span className="ml-auto text-primary-muted">{when(v.created_at)}</span>
                  </div>
                  <div className="flex items-center gap-3 text-xs text-primary-muted font-mono mt-0.5">
                    {v.row_count !== null && <span>{v.row_count.toLocaleString()} rows</span>}
                    {v.quality_score !== null && <span>quality {v.quality_score}</span>}
                    {v.pruned && <span>snapshot pruned</span>}
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {open && <VersionReportModal versionId={open} datasourceId={datasourceId} onClose={() => setOpen(null)} />}
    </div>
  );
}
