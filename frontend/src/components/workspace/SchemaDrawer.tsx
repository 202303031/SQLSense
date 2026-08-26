import { useWorkspaceStore } from '../../store/useWorkspaceStore';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';
import { X, Table as TableIcon } from 'lucide-react';

export default function SchemaDrawer() {
  const toggleSchemaDrawer = useWorkspaceStore(state => state.toggleSchemaDrawer);
  const activeDatasourceId = useWorkspaceStore(state => state.activeDatasourceId);

  const { data: schema, isLoading } = useQuery({
    queryKey: ['schema', activeDatasourceId],
    queryFn: () => activeDatasourceId ? api.datasources.schema(activeDatasourceId) : Promise.reject('No ID'),
    enabled: !!activeDatasourceId
  });

  return (
    <div className="flex flex-col h-full">
      <div className="p-4 border-b border-slate-hairline flex items-center justify-between">
        <h2 className="font-semibold text-white">Schema Explorer</h2>
        <button onClick={toggleSchemaDrawer} className="text-primary-muted hover:text-white">
          <X className="w-5 h-5" />
        </button>
      </div>

      <div className="p-4 flex-1 overflow-y-auto">
        {isLoading ? (
          <div className="text-sm text-primary-muted animate-pulse">Loading schema...</div>
        ) : schema?.tables ? (
          <div className="space-y-6">
            {schema.tables.map(table => (
              <div key={table.name}>
                <div className="flex items-center gap-2 mb-2">
                  <TableIcon className="w-4 h-4 text-primary-muted" />
                  <span className="font-mono text-sm font-semibold text-white">{table.name}</span>
                </div>
                <div className="bg-slate-ground rounded-lg border border-slate-hairline overflow-hidden">
                  {table.columns.map((col, idx) => (
                    <div 
                      key={col.name} 
                      className={`flex justify-between px-3 py-1.5 text-xs font-mono ${
                        idx !== table.columns.length - 1 ? 'border-b border-slate-hairline/50' : ''
                      }`}
                    >
                      <span className="text-primary">{col.name}</span>
                      <span className="text-primary-muted">{col.type}</span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="text-sm text-primary-muted">No schema available.</div>
        )}
      </div>
    </div>
  );
}
