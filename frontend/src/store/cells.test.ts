import { describe, expect, it } from 'vitest';
import type { AnswerPayload, QuerySSEEvent } from '../api/types';
import { applyStreamEvent, finishStream, newCell } from './cells';

const ts = '2026-12-13T00:00:00Z';
const answer: AnswerPayload = {
  columns: ['n'], rows: [[1]], sql: 'SELECT 1 AS n', truncated: false, truncated_reason: null,
  explanation: 'one', total_ms: 5, tokens: {}, model_used: 'fake/test', kind: 'sql', sources: [],
};

function run(events: QuerySSEEvent[]) {
  return finishStream(events.reduce(applyStreamEvent, newCell('nl', 'how many?')));
}

describe('stream events -> cell', () => {
  it('marks the cell done on answer/completed (the server never sends "done")', () => {
    const cell = run([
      { step: 'generate', status: 'running', ts },
      { step: 'generate', status: 'completed', payload: { sql: 'SELECT 1' }, ts },
      { step: 'answer', status: 'completed', payload: answer, ts },
    ]);
    expect(cell.status).toBe('done');
    expect(cell.results).toEqual(answer);
    expect(cell.finalSql).toBe('SELECT 1 AS n');
    expect(cell.events).toHaveLength(3);
  });

  it('keeps the error message and the last SQL tried', () => {
    const cell = run([
      { step: 'generate', status: 'completed', payload: { sql: 'SELECT bad' }, ts },
      { step: 'repair', status: 'completed', payload: { attempt: 1, db_error: 'x', new_sql: 'SELECT worse' }, ts },
      { step: 'error', status: 'completed', payload: { message: 'Could not answer', stage: 'execute' }, ts },
    ]);
    expect(cell.status).toBe('error');
    expect(cell.error).toBe('Could not answer');
    expect(cell.finalSql).toBe('SELECT worse');
  });

  it('explains a busy (429) error', () => {
    const cell = run([{ step: 'error', status: 'completed', payload: { message: 'busy', stage: 'busy', status_code: 429 }, ts }]);
    expect(cell.error).toMatch(/Too many queries/);
  });

  it('marks a stream that ends without answer or error as failed', () => {
    const cell = run([{ step: 'understand', status: 'running', ts }]);
    expect(cell.status).toBe('error');
    expect(cell.error).toMatch(/closed before/);
  });
});
