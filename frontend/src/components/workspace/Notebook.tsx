import { useState, useRef, useEffect } from 'react';
import { useWorkspaceStore } from '../../store/useWorkspaceStore';
import type { NotebookCell } from '../../store/useWorkspaceStore';
import { api } from '../../api/client';
import QueryCell from '../notebook/QueryCell';
import { PanelRightOpen } from 'lucide-react';

export default function Notebook() {
  const activeDatasourceId = useWorkspaceStore(state => state.activeDatasourceId);
  const notebooks = useWorkspaceStore(state => state.notebooks);
  const addCell = useWorkspaceStore(state => state.addCell);
  const appendEventToCell = useWorkspaceStore(state => state.appendEventToCell);
  const updateCellStatus = useWorkspaceStore(state => state.updateCellStatus);
  const updateCellResults = useWorkspaceStore(state => state.updateCellResults);
  const toggleSchemaDrawer = useWorkspaceStore(state => state.toggleSchemaDrawer);
  const isSchemaDrawerOpen = useWorkspaceStore(state => state.isSchemaDrawerOpen);

  const [question, setQuestion] = useState('');
  const [isRunning, setIsRunning] = useState(false);
  
  // Abort controller for cancelling streams
  const abortControllerRef = useRef<AbortController | null>(null);

  const activeCells = activeDatasourceId ? (notebooks[activeDatasourceId] || []) : [];
  
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // Scroll to bottom when a new cell is added
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [activeCells.length]);

  const handleSubmit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!question.trim() || !activeDatasourceId || isRunning) return;

    const cellId = `cell_${Date.now()}`;
    const newCell: NotebookCell = {
      id: cellId,
      question: question.trim(),
      status: 'running',
      events: [],
    };

    addCell(activeDatasourceId, newCell);
    setQuestion('');
    setIsRunning(true);

    abortControllerRef.current = new AbortController();

    try {
      const generator = api.query.runStream({ 
        datasource_id: activeDatasourceId, 
        question: newCell.question 
      });

      for await (const event of generator) {
        if (abortControllerRef.current?.signal.aborted) {
          updateCellStatus(activeDatasourceId, cellId, 'cancelled');
          break;
        }

        appendEventToCell(activeDatasourceId, cellId, event);

        if (event.step === 'answer' && event.status === 'done') {
          updateCellResults(activeDatasourceId, cellId, event.payload as any);
          updateCellStatus(activeDatasourceId, cellId, 'done');
        } else if (event.step === 'error') {
          updateCellStatus(activeDatasourceId, cellId, 'error');
        }
      }
    } catch (err) {
      console.error(err);
      updateCellStatus(activeDatasourceId, cellId, 'error');
    } finally {
      setIsRunning(false);
      abortControllerRef.current = null;
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      handleSubmit();
    }
  };

  const cancelQuery = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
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
      {/* Header for mobile/toggles */}
      <div className="h-14 border-b border-slate-hairline flex items-center justify-between px-4 md:hidden">
        <span className="font-semibold text-white">SQLSense</span>
      </div>
      {!isSchemaDrawerOpen && (
        <button 
          onClick={toggleSchemaDrawer}
          className="absolute top-4 right-4 z-10 p-2 bg-slate-panel border border-slate-hairline rounded-lg text-primary-muted hover:text-white hidden md:block shadow-sm"
          title="Open Schema Drawer"
        >
          <PanelRightOpen className="w-4 h-4" />
        </button>
      )}

      {/* Cells Area */}
      <div className="flex-1 overflow-y-auto px-4 py-6 md:px-12 lg:px-24 scroll-smooth">
        <div className="max-w-4xl mx-auto space-y-12">
          {activeCells.map(cell => (
            <QueryCell key={cell.id} cell={cell} onRerun={(q) => {
              setQuestion(q);
            }} />
          ))}
          <div ref={bottomRef} />
        </div>
      </div>

      {/* Composer Area */}
      <div className="border-t border-slate-hairline bg-slate-panel/50 backdrop-blur px-4 py-4 md:px-12 lg:px-24">
        <div className="max-w-4xl mx-auto relative">
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask a question about this data... (Cmd + Enter to run)"
            className="w-full bg-slate-ground border border-slate-hairline rounded-xl px-4 py-3 text-primary focus:outline-none focus:border-accent-cyan transition-colors resize-none shadow-sm"
            rows={3}
            disabled={isRunning}
          />
          <div className="absolute bottom-3 right-3 flex items-center gap-2">
            {isRunning ? (
              <button 
                onClick={cancelQuery}
                className="bg-semantic-error/10 text-semantic-error hover:bg-semantic-error/20 px-3 py-1.5 rounded-lg text-sm font-medium transition-colors"
              >
                Stop
              </button>
            ) : (
              <button 
                onClick={handleSubmit}
                disabled={!question.trim()}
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
