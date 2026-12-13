import type {
  AnswerPayload, ChangeRequest, ClassifyResult, PreviewResponse, QuerySSEEvent, ReadResult,
} from '../api/types';

export type CellStatus = 'running' | 'done' | 'error' | 'cancelled';

/** A notebook cell: a natural-language question run by the agent, or SQL typed by the user. */
export interface NotebookCell {
  id: string;
  kind: 'nl' | 'sql';
  /** The question (nl) or the SQL as typed (sql). */
  input: string;
  status: CellStatus;
  error?: string;
  // nl cells
  events: QuerySSEEvent[];
  finalSql?: string;
  results?: AnswerPayload;
  // sql cells
  classification?: ClassifyResult;
  read?: ReadResult;
  preview?: PreviewResponse;
  /** The change request once it was confirmed, rejected or undone. */
  change?: ChangeRequest;
}

export function newCell(kind: NotebookCell['kind'], input: string): NotebookCell {
  return { id: `cell_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`, kind, input, status: 'running', events: [] };
}

function lastSql(events: QuerySSEEvent[]): string | undefined {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.status !== 'completed' || !e.payload) continue;
    if (e.step === 'repair' && e.payload.new_sql) return e.payload.new_sql;
    if (e.step === 'generate' && e.payload.sql) return e.payload.sql;
  }
  return undefined;
}

function busyMessage(code?: number): string | undefined {
  return code === 429 ? 'Too many queries are running for your account. Wait for one to finish and try again.' : undefined;
}

/**
 * Apply one stream event to an nl cell. Decisions are made on `step`: the server sends
 * `answer` and `error` with status "completed", never "done".
 */
export function applyStreamEvent(cell: NotebookCell, ev: QuerySSEEvent): NotebookCell {
  const events = [...cell.events, ev];
  if (ev.step === 'answer' && ev.payload) {
    return { ...cell, events, status: 'done', results: ev.payload, finalSql: ev.payload.sql || lastSql(events) };
  }
  if (ev.step === 'error') {
    const p = ev.payload;
    return {
      ...cell, events, status: 'error', finalSql: lastSql(events),
      error: busyMessage(p?.status_code) ?? p?.message ?? 'The query failed.',
    };
  }
  return { ...cell, events };
}

/** The stream ended. A cell still running got neither an answer nor an error: the stream was cut. */
export function finishStream(cell: NotebookCell): NotebookCell {
  if (cell.status !== 'running') return cell;
  return { ...cell, status: 'error', error: 'The connection closed before the query finished.' };
}
