import { useWorkspaceStore, type DrawerTab } from '../../store/useWorkspaceStore';
import SchemaPanel from './SchemaPanel';
import HistoryPanel from './HistoryPanel';
import VersionsPanel from './VersionsPanel';
import SavedPanel from './SavedPanel';
import { X } from 'lucide-react';

const TABS: { id: DrawerTab; label: string }[] = [
  { id: 'schema', label: 'Schema' },
  { id: 'history', label: 'History' },
  { id: 'versions', label: 'Versions' },
  { id: 'saved', label: 'Saved' },
];

export default function RightDrawer() {
  const tab = useWorkspaceStore((s) => s.drawerTab);
  const openDrawer = useWorkspaceStore((s) => s.openDrawer);
  const datasourceId = useWorkspaceStore((s) => s.activeDatasourceId);

  return (
    <div className="flex flex-col h-full">
      <div className="px-2 border-b border-slate-hairline flex items-center">
        <div role="tablist" className="flex flex-1">
          {TABS.map((t) => (
            <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => openDrawer(t.id)}
                    className={`px-3 py-3.5 text-sm border-b-2 -mb-px transition-colors ${
                      tab === t.id ? 'border-accent-cyan text-white' : 'border-transparent text-primary-muted hover:text-white'}`}>
              {t.label}
            </button>
          ))}
        </div>
        <button onClick={() => openDrawer(null)} className="p-2 text-primary-muted hover:text-white" aria-label="Close panel">
          <X className="w-5 h-5" />
        </button>
      </div>
      <div className="p-4 flex-1 overflow-y-auto">
        {!datasourceId ? <div className="text-sm text-primary-muted">Select a datasource.</div>
          : tab === 'schema' ? <SchemaPanel datasourceId={datasourceId} />
          : tab === 'history' ? <HistoryPanel datasourceId={datasourceId} />
          : tab === 'versions' ? <VersionsPanel datasourceId={datasourceId} />
          : <SavedPanel datasourceId={datasourceId} />}
      </div>
    </div>
  );
}
