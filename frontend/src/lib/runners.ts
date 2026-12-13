import { api, errorMessage } from '../api/client';
import type { QuerySSEEvent } from '../api/types';
import { applyStreamEvent, finishStream, newCell } from '../store/cells';
import { useWorkspaceStore } from '../store/useWorkspaceStore';
import { queryClient } from './queryClient';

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
