import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { api } from '../../api/client';
import type { ChangeReportBody, SavedQuery } from '../../api/types';
import ChangeReportView from './ChangeReportView';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const report: ChangeReportBody = {
  table: 'employees',
  row_count: { before: 100, after: 80 },
  schema: { added: [], removed: [], retyped: [],
            renamed: [{ from: 'salary', to: 'pay', type: 'bigint', confidence: 'high', score: 0.9 }] },
  findings: [{ kind: 'row_count', severity: 'warning', before: 100, after: 80, delta: -20, pct: -20 }],
  quality: { before: 90, after: 85 },
  summary: "Column 'salary' looks renamed to 'pay'.",
  queries: [
    { source: 'saved', id: 'sq1', name: 'Payroll', sql: 'SELECT sum(salary) FROM employees', status: 'broken',
      error: 'column "salary" does not exist', fix: { sql: 'SELECT sum(pay) AS salary FROM employees', reason: 'Renamed column(s): salary → pay' },
      before: null, after: null },
    { source: 'recent', id: 'a1', name: 'count', sql: 'SELECT count(*) FROM employees', status: 'unchanged',
      error: null, fix: null, before: null, after: null },
  ],
  recommendations: [{ title: 'Look at rows', reason: 'why', action: { type: 'inspect', sql: 'SELECT 1' } }],
};

describe('ChangeReportView', () => {
  it('shows the summary, the rename and only the affected queries', () => {
    render(<ChangeReportView report={report} />);
    expect(screen.getByText(report.summary)).toBeTruthy();
    expect(screen.getByText(/salary → pay/, { selector: 'li' })).toBeTruthy();
    expect(screen.getByText('Rows: 100 → 80 (-20%)')).toBeTruthy();
    expect(screen.getByText('Payroll')).toBeTruthy();
    expect(screen.queryByText('SELECT count(*) FROM employees')).toBeNull();
  });

  it('applies a suggested fix to the saved query', async () => {
    const update = vi.spyOn(api.savedQueries, 'update').mockResolvedValue({} as SavedQuery);
    render(<ChangeReportView report={report} />);
    fireEvent.click(screen.getByRole('button', { name: 'Apply fix' }));
    await waitFor(() => expect(update).toHaveBeenCalledWith('sq1', { sql: 'SELECT sum(pay) AS salary FROM employees' }));
    expect(await screen.findByText('Fix applied to the saved query.')).toBeTruthy();
  });

  it('runs a recommendation through onRunSql', () => {
    const onRunSql = vi.fn();
    render(<ChangeReportView report={report} onRunSql={onRunSql} />);
    fireEvent.click(screen.getByRole('button', { name: 'Run' }));
    expect(onRunSql).toHaveBeenCalledWith('SELECT 1');
  });
});
