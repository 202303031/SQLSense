import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';
import { Lock, Table as TableIcon } from 'lucide-react';

export default function SchemaPanel({ datasourceId }: { datasourceId: string }) {
  const { data: schema, isLoading } = useQuery({
    queryKey: ['schema', datasourceId],
    queryFn: () => api.datasources.schema(datasourceId),
  });

  if (isLoading) return <div className="text-sm text-primary-muted animate-pulse">Loading schema...</div>;
  if (!schema?.tables?.length) return <div className="text-sm text-primary-muted">No schema available.</div>;
  return (
    <div className="space-y-6">
      {schema.tables.map((table) => (
        <div key={table.name}>
          <div className="flex items-center gap-2 mb-2">
            <TableIcon className="w-4 h-4 text-primary-muted" />
            <span className="font-mono text-sm font-semibold text-white">{table.name}</span>
          </div>
          <div className="bg-slate-ground rounded-lg border border-slate-hairline overflow-hidden">
            {table.columns.map((col, idx) => (
              <div key={col.name}
                   className={`flex justify-between px-3 py-1.5 text-xs font-mono ${idx !== table.columns.length - 1 ? 'border-b border-slate-hairline/50' : ''}`}>
                <span className="text-primary flex items-center gap-1.5">
                  {col.name}
                  {col.protected && (
                    <Lock className="w-3 h-3 text-semantic-amber" aria-label={`${col.name} is protected`}>
                      <title>Protected: changes to it wait for an approver</title>
                    </Lock>
                  )}
                </span>
                <span className="text-primary-muted">{col.type}</span>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
