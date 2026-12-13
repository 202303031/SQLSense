import { beforeEach, describe, expect, it } from 'vitest';
import { ApiError } from '../api/client';
import type { QuerySSEEvent } from '../api/types';
import { newCell } from '../store/cells';
import { useWorkspaceStore } from '../store/useWorkspaceStore';
import { consumeStream } from './runners';

const ts = 't';

function setup() {
  const cell = newCell('nl', 'q');
  useWorkspaceStore.getState().addCell('ds', cell);
  return () => useWorkspaceStore.getState().getCell('ds', cell.id)!;
}

beforeEach(() => useWorkspaceStore.setState({ notebooks: {} }));

describe('consumeStream', () => {
  it('ends with the answer in the store', async () => {
    const get = setup();
    async function* events(): AsyncGenerator<QuerySSEEvent> {
      yield { step: 'understand', status: 'running', ts };
      yield { step: 'answer', status: 'completed', ts, payload: {
        columns: ['a'], rows: [[1]], sql: 'SELECT 1 AS a', truncated: false, truncated_reason: null,
        explanation: '', total_ms: 1, tokens: {}, model_used: null, kind: 'sql', sources: [] } };
    }
    await consumeStream('ds', get().id, events());
    expect(get().status).toBe('done');
    expect(get().results?.rows).toEqual([[1]]);
  });

  it('shows the HTTP error when the request fails', async () => {
    const get = setup();
    // eslint-disable-next-line require-yield
    async function* events(): AsyncGenerator<QuerySSEEvent> {
      throw new ApiError(404, 'Datasource not found');
    }
    await consumeStream('ds', get().id, events());
    expect(get().status).toBe('error');
    expect(get().error).toBe('Datasource not found');
  });

  it('marks the cell cancelled when aborted', async () => {
    const get = setup();
    const ctrl = new AbortController();
    async function* events(): AsyncGenerator<QuerySSEEvent> {
      yield { step: 'understand', status: 'running', ts };
      ctrl.abort();
      throw new DOMException('aborted', 'AbortError');
    }
    await consumeStream('ds', get().id, events(), ctrl.signal);
    expect(get().status).toBe('cancelled');
  });
});
