import { create } from 'zustand';
import type { NotebookCell } from './cells';

export type { NotebookCell } from './cells';

export type DrawerTab = 'schema' | 'history' | 'versions' | 'saved';
export type ComposerMode = 'nl' | 'sql';

interface WorkspaceState {
  activeDatasourceId: string | null;
  drawerTab: DrawerTab | null; // null = closed
  notebooks: Record<string, NotebookCell[]>; // datasourceId -> cells
  composer: { mode: ComposerMode; text: string };

  setActiveDatasource: (id: string | null) => void;
  openDrawer: (tab: DrawerTab | null) => void;
  setComposer: (c: Partial<WorkspaceState['composer']>) => void;

  addCell: (datasourceId: string, cell: NotebookCell) => void;
  updateCell: (datasourceId: string, cellId: string, fn: (c: NotebookCell) => NotebookCell) => void;
  getCell: (datasourceId: string, cellId: string) => NotebookCell | undefined;
  /** Back to an empty workspace (sign-out). */
  reset: () => void;
}

const initial = () => ({
  activeDatasourceId: null,
  drawerTab: null,
  notebooks: {},
  composer: { mode: 'nl' as ComposerMode, text: '' },
});

export const useWorkspaceStore = create<WorkspaceState>((set, get) => ({
  ...initial(),
  reset: () => set(initial()),

  setActiveDatasource: (id) => set({ activeDatasourceId: id }),
  openDrawer: (tab) => set({ drawerTab: tab }),
  setComposer: (c) => set((s) => ({ composer: { ...s.composer, ...c } })),

  addCell: (datasourceId, cell) => set((s) => ({
    notebooks: { ...s.notebooks, [datasourceId]: [...(s.notebooks[datasourceId] ?? []), cell] },
  })),

  updateCell: (datasourceId, cellId, fn) => set((s) => ({
    notebooks: {
      ...s.notebooks,
      [datasourceId]: (s.notebooks[datasourceId] ?? []).map((c) => (c.id === cellId ? fn(c) : c)),
    },
  })),

  getCell: (datasourceId, cellId) => get().notebooks[datasourceId]?.find((c) => c.id === cellId),
}));
