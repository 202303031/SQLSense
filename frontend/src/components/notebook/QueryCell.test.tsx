import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, screen, within } from '@testing-library/react';
import type { AnswerPayload, QuerySSEEvent } from '../../api/types';
import type { NotebookCell } from '../../store/cells';
import { renderWithQuery } from '../../test-utils';
import QueryCell from './QueryCell';

afterEach(cleanup);

const ts = '2026-12-14T00:00:00Z';
const answer: AnswerPayload = {
  columns: [], rows: [], sql: '', truncated: false, truncated_reason: null,
  explanation: 'Refunds are paid within five working days [p. 3].', total_ms: 12, tokens: {}, model_used: 'fake/test',
  kind: 'document',
  sources: [
    { page: 3, text: 'Refunds are paid to the original card within five working days.', ocr: false },
    { page: 7, text: 'Scanned appendix: refund form.', ocr: true },
  ],
};
const events: QuerySSEEvent[] = [
  { step: 'understand', status: 'completed', ts, payload: { relevant_tables: [], route: 'document', passages: 2 } },
  { step: 'answer_document', status: 'running', ts },
  { step: 'answer', status: 'completed', ts, payload: answer },
];

describe('QueryCell', () => {
  it('shows a document answer with its sources and no SQL or result table', () => {
    const cell: NotebookCell = { id: 'c1', kind: 'nl', input: 'How are refunds paid?', status: 'done', events, results: answer };
    renderWithQuery(<QueryCell cell={cell} datasourceId="ds" />);

    expect(screen.getByText(answer.explanation)).toBeTruthy();
    expect(screen.getByText('Found 2 matching passages in the document')).toBeTruthy();
    const items = within(screen.getByRole('region', { name: 'Sources' })).getAllByRole('listitem');
    expect(items.map((li) => li.textContent)).toEqual([
      'p. 3Refunds are paid to the original card within five working days.',
      'p. 7OCRScanned appendix: refund form.',
    ]);
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.queryByRole('button', { name: /Edit as SQL/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Save query/i })).toBeNull();
  });
});
