import { useEffect, useRef, useState } from 'react';
import { useWorkspaceStore } from '../../store/useWorkspaceStore';
import QueryCell from '../notebook/QueryCell';
import SqlCell from '../notebook/SqlCell';
import { cancelCell, runQuestion, runSql } from '../../lib/runners';
import { PanelRightOpen } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';
import EditSession from './EditSession';

const EMPTY: never[] = [];

export default function Notebook() {
  const activeDatasourceId = useWorkspaceStore((s) => s.activeDatasourceId);
  const cells = useWorkspaceStore((s) => (s.activeDatasourceId ? s.notebooks[s.activeDatasourceId] ?? EMPTY : EMPTY));
  const composer = useWorkspaceStore((s) => s.composer);
  const setComposer = useWorkspaceStore((s) => s.setComposer);
  const drawerTab = useWorkspaceStore((s) => s.drawerTab);
  const openDrawer = useWorkspaceStore((s) => s.openDrawer);

  const [runningCell, setRunningCell] = useState<string | null>(null);
  const { data: datasources } = useQuery({ queryKey: ['datasources'], queryFn: () => api.datasources.list() });
  const datasource = datasources?.find((d) => d.id === activeDatasourceId);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [cells.length]);

  const submit = async () => {
    const text = composer.text.trim();
    if (!text || !activeDatasourceId || runningCell) return;
    setComposer({ text: '' });
    const { cellId, done } = composer.mode === 'sql' ? runSql(activeDatasourceId, text) : runQuestion(activeDatasourceId, text);
    setRunningCell(cellId);
    try {
      await done;
    } finally {
      setRunningCell(null);
    }
  };

  if (!activeDatasourceId) {
    return (
      <div className="flex-1 flex items-center justify-center text-primary-muted">
        Select or upload a datasource to begin.
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full bg-slate-ground relative">
      <div className="h-14 border-b border-slate-hairline flex items-center justify-between px-4 md:hidden">
        <span className="font-semibold text-white">SQLSense</span>
      </div>
      {!drawerTab && (
        <button
          onClick={() => openDrawer('schema')}
          className="absolute top-4 right-4 z-10 p-2 bg-slate-panel border border-slate-hairline rounded-lg text-primary-muted hover:text-white hidden md:block shadow-sm"
          title="Open side panel"
        >
          <PanelRightOpen className="w-4 h-4" />
        </button>
      )}

      <div className="flex-1 overflow-y-auto px-4 py-6 md:px-12 lg:px-24 scroll-smooth">
        <div className="max-w-4xl mx-auto space-y-12">
          {datasource && <EditSession datasource={datasource} />}
          {cells.map((cell) => (cell.kind === 'sql'
            ? <SqlCell key={cell.id} cell={cell} datasourceId={activeDatasourceId} />
            : <QueryCell key={cell.id} cell={cell} datasourceId={activeDatasourceId} />))}
          <div ref={bottomRef} />
        </div>
      </div>

      <div className="border-t border-slate-hairline bg-slate-panel/50 backdrop-blur px-4 py-4 md:px-12 lg:px-24">
        <div className="max-w-4xl mx-auto relative">
          <div className="flex items-center gap-1 mb-2" role="tablist" aria-label="Composer mode">
            {(['nl', 'sql'] as const).map((m) => (
              <button
                key={m}
                role="tab"
                aria-selected={composer.mode === m}
                onClick={() => setComposer({ mode: m })}
                className={`px-3 py-1 rounded-md text-xs font-mono font-semibold uppercase tracking-wider transition-colors ${
                  composer.mode === m ? 'bg-slate-hairline text-white' : 'text-primary-muted hover:text-white'
                }`}
              >
                {m === 'nl' ? 'Ask' : 'SQL'}
              </button>
            ))}
          </div>
          <textarea
            value={composer.text}
            onChange={(e) => setComposer({ text: e.target.value })}
            onKeyDown={(e) => {
              if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') void submit();
            }}
            placeholder={composer.mode === 'sql'
              ? 'SELECT … / UPDATE … (writes are previewed first; Cmd + Enter to run)'
              : 'Ask a question about this data... (Cmd + Enter to run)'}
            className={`w-full bg-slate-ground border border-slate-hairline rounded-xl px-4 py-3 text-primary ${composer.mode === 'sql' ? 'font-mono text-sm' : ''} focus:outline-none focus:border-accent-cyan transition-colors resize-none shadow-sm`}
            rows={3}
            disabled={!!runningCell}
          />
          <div className="absolute bottom-3 right-3 flex items-center gap-2">
            {runningCell ? (
              <button
                onClick={() => cancelCell(runningCell)}
                className="bg-semantic-error/10 text-semantic-error hover:bg-semantic-error/20 px-3 py-1.5 rounded-lg text-sm font-medium transition-colors"
              >
                Stop
              </button>
            ) : (
              <button
                onClick={() => void submit()}
                disabled={!composer.text.trim()}
                className="bg-accent-cyan text-slate-ground hover:bg-white disabled:opacity-50 px-4 py-1.5 rounded-lg text-sm font-medium transition-colors"
              >
                Run
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
