import { create } from 'zustand';
import type { QuerySSEEvent } from '../api/types';

// We need a local Notebook type to hold the state of queries running in the UI
export interface NotebookCell {
  id: string; // unique cell id
  question: string;
  status: 'running' | 'done' | 'error' | 'cancelled';
  events: QuerySSEEvent[]; // The ledger
  finalSql?: string;
  results?: {
    columns: string[];
    rows: any[][];
    explanation: string;
    total_ms: number;
    tokens: Record<string, number>;
    cost_usd: number;
  };
}

interface WorkspaceState {
  activeDatasourceId: string | null;
  isSchemaDrawerOpen: boolean;
  notebooks: Record<string, NotebookCell[]>; // Map of datasourceId -> list of cells
  
  setActiveDatasource: (id: string) => void;
  toggleSchemaDrawer: () => void;
  
  // Notebook actions
  addCell: (datasourceId: string, cell: NotebookCell) => void;
  appendEventToCell: (datasourceId: string, cellId: string, event: QuerySSEEvent) => void;
  updateCellStatus: (datasourceId: string, cellId: string, status: NotebookCell['status']) => void;
  updateCellResults: (datasourceId: string, cellId: string, results: NotebookCell['results']) => void;
}

export const useWorkspaceStore = create<WorkspaceState>((set) => ({
  activeDatasourceId: null,
  isSchemaDrawerOpen: false,
  notebooks: {},

  setActiveDatasource: (id) => set({ activeDatasourceId: id }),
  toggleSchemaDrawer: () => set((state) => ({ isSchemaDrawerOpen: !state.isSchemaDrawerOpen })),

  addCell: (datasourceId, cell) => set((state) => {
    const currentCells = state.notebooks[datasourceId] || [];
    return {
      notebooks: {
        ...state.notebooks,
        [datasourceId]: [...currentCells, cell]
      }
    };
  }),

  appendEventToCell: (datasourceId, cellId, event) => set((state) => {
    const currentCells = state.notebooks[datasourceId] || [];
    const newCells = currentCells.map(c => {
      if (c.id === cellId) {
        return { ...c, events: [...c.events, event] };
      }
      return c;
    });
    return {
      notebooks: {
        ...state.notebooks,
        [datasourceId]: newCells
      }
    };
  }),

  updateCellStatus: (datasourceId, cellId, status) => set((state) => {
    const currentCells = state.notebooks[datasourceId] || [];
    const newCells = currentCells.map(c => {
      if (c.id === cellId) {
        return { ...c, status };
      }
      return c;
    });
    return {
      notebooks: {
        ...state.notebooks,
        [datasourceId]: newCells
      }
    };
  }),

  updateCellResults: (datasourceId, cellId, results) => set((state) => {
    const currentCells = state.notebooks[datasourceId] || [];
    const newCells = currentCells.map(c => {
      if (c.id === cellId) {
        // Also capture the final SQL from the last repair/generate step
        const sqlEvent = [...c.events].reverse().find(e => e.step === 'generate' || e.step === 'repair');
        let finalSql = c.finalSql;
        if (sqlEvent && (sqlEvent.step === 'generate' || sqlEvent.step === 'repair')) {
             if (sqlEvent.step === 'repair') {
                  finalSql = sqlEvent.payload.new_sql;
             } else {
                  finalSql = sqlEvent.payload.sql;
             }
        }
        
        return { ...c, results, finalSql };
      }
      return c;
    });
    return {
      notebooks: {
        ...state.notebooks,
        [datasourceId]: newCells
      }
    };
  }),
}));
