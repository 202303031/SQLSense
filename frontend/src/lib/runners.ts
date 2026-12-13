import { api, errorMessage } from '../api/client';
import type { QuerySSEEvent } from '../api/types';
import { applyStreamEvent, finishStream, newCell, type NotebookCell } from '../store/cells';
import { useWorkspaceStore } from '../store/useWorkspaceStore';
import { invalidateAfterChange, queryClient } from './queryClient';

const controllers = new Map<string, AbortController>();

export function cancelCell(cellId: string): void {
  controllers.get(cellId)?.abort();
}

/** Feed a stream of events into a cell; exported for tests. */
export async function consumeStream(datasourceId: string, cellId: string, events: AsyncIterable<QuerySSEEvent>,
                                    signal?: AbortSignal): Promise<void> {
  const { updateCell } = useWorkspaceStore.getState();
  try {
    for await (const ev of events) {
      updateCell(datasourceId, cellId, (c) => applyStreamEvent(c, ev));
    }
    updateCell(datasourceId, cellId, finishStream);
  } catch (err) {
    if (signal?.aborted) {
      updateCell(datasourceId, cellId, (c) => (c.status === 'running' ? { ...c, status: 'cancelled' } : c));
    } else {
      updateCell(datasourceId, cellId, (c) => ({ ...c, status: 'error', error: errorMessage(err) }));
    }
  }
}

/** Ask the agent a question in a new cell. The cell is added before this returns. */
export function runQuestion(datasourceId: string, question: string): { cellId: string; done: Promise<void> } {
  const cell = newCell('nl', question);
  useWorkspaceStore.getState().addCell(datasourceId, cell);
  const ctrl = new AbortController();
  controllers.set(cell.id, ctrl);
  const done = consumeStream(datasourceId, cell.id,
                             api.query.runStream({ datasource_id: datasourceId, question }, ctrl.signal), ctrl.signal)
    .finally(() => {
      controllers.delete(cell.id);
      void queryClient.invalidateQueries({ queryKey: ['history'] });
    });
  return { cellId: cell.id, done };
}

// ------------------------------------------------------------------ SQL cells

/**
 * Run typed SQL in a new cell. Reads run directly on the read-only sandbox; anything else gets
 * a dry-run preview and waits for confirmation (D30). The cell is added before this returns.
 */
export function runSql(datasourceId: string, sql: string): { cellId: string; done: Promise<void> } {
  const cell = newCell('sql', sql);
  const { addCell, updateCell } = useWorkspaceStore.getState();
  addCell(datasourceId, cell);
  const set = (patch: Partial<NotebookCell>) => updateCell(datasourceId, cell.id, (c) => ({ ...c, ...patch }));

  const done = (async () => {
    try {
      const classification = await api.sql.classify(sql, datasourceId);
      set({ classification });
      if (!classification.allowed) {
        set({ status: 'error', error: classification.denied_reason ?? 'This statement is not allowed.' });
      } else if (classification.statement_class === 'READ') {
        set({ status: 'done', read: await api.sql.run(sql, datasourceId) });
      } else {
        set({ status: 'done', preview: await api.sql.preview(sql, datasourceId) });
      }
    } catch (err) {
      set({ status: 'error', error: errorMessage(err) });
    } finally {
      void queryClient.invalidateQueries({ queryKey: ['history'] });
    }
  })();
  return { cellId: cell.id, done };
}

type ChangeAction = 'confirm' | 'reject' | 'undo';

/**
 * Confirm, reject or undo the change request of a SQL cell. On failure the change is re-read,
 * since a failed or expired confirmation also changes its status on the server.
 * Returns the error message, or null on success.
 */
export async function changeAction(datasourceId: string, cellId: string, action: ChangeAction,
                                   confirmPhrase?: string): Promise<string | null> {
  const { getCell, updateCell } = useWorkspaceStore.getState();
  const cell = getCell(datasourceId, cellId);
  const id = cell?.change?.id ?? cell?.preview?.change_request_id;
  if (!id) return 'Nothing to act on';
  try {
    const change = action === 'confirm' ? await api.sql.confirm(id, confirmPhrase)
      : action === 'reject' ? await api.sql.reject(id) : await api.sql.undo(id);
    updateCell(datasourceId, cellId, (c) => ({ ...c, change }));
    return null;
  } catch (err) {
    const change = await api.sql.change(id).catch(() => undefined);
    if (change && change.status !== 'previewed') updateCell(datasourceId, cellId, (c) => ({ ...c, change }));
    return errorMessage(err);
  } finally {
    await invalidateAfterChange();
  }
}

/** Undo a change outside a notebook cell (history, re-upload). Returns the error message, or null. */
export async function undoChange(changeId: string): Promise<string | null> {
  try {
    await api.sql.undo(changeId);
    return null;
  } catch (err) {
    return errorMessage(err);
  } finally {
    await invalidateAfterChange();
  }
}
