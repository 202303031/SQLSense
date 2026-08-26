import { useEffect } from 'react';
import { useWorkspaceStore } from '../store/useWorkspaceStore';
import { api } from '../api/client';
import LeftRail from '../components/workspace/LeftRail';
import Notebook from '../components/workspace/Notebook';
import SchemaDrawer from '../components/workspace/SchemaDrawer';
import { useQuery } from '@tanstack/react-query';

export default function Workspace() {
  const isSchemaDrawerOpen = useWorkspaceStore(state => state.isSchemaDrawerOpen);
  const activeDatasourceId = useWorkspaceStore(state => state.activeDatasourceId);
  const setActiveDatasource = useWorkspaceStore(state => state.setActiveDatasource);
  
  // Load datasources
  const { data: datasources } = useQuery({
    queryKey: ['datasources'],
    queryFn: api.datasources.list
  });

  // Set initial active datasource if none selected
  useEffect(() => {
    if (!activeDatasourceId && datasources && datasources.length > 0) {
      setActiveDatasource(datasources[0].id);
    }
  }, [datasources, activeDatasourceId, setActiveDatasource]);

  return (
    <div className="flex h-screen overflow-hidden bg-slate-ground text-primary">
      {/* Left Rail (Fixed 260px) */}
      <div className="w-[260px] flex-shrink-0 border-r border-slate-hairline bg-slate-panel flex flex-col hidden md:flex">
        <LeftRail datasources={datasources || []} />
      </div>

      {/* Center Notebook */}
      <div className="flex-1 flex flex-col min-w-0 relative">
        <Notebook />
      </div>

      {/* Right Drawer (Toggleable) */}
      {isSchemaDrawerOpen && (
        <div className="w-80 flex-shrink-0 border-l border-slate-hairline bg-slate-panel flex flex-col animate-fade-slide-in">
          <SchemaDrawer />
        </div>
      )}
    </div>
  );
}
