import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import type { PreviewResponse } from '../../api/types';
import ChangePreviewCard from './ChangePreviewCard';

afterEach(cleanup);

const base: PreviewResponse = {
  change_request_id: 'cr1', statement_class: 'WRITE', kind: 'update', sql: '', target_tables: ['employees'],
  confirmation: 'confirm', affected_rows: 2, table_rows: { employees: 3 }, undo_available: true, warnings: [],
  expires_at: null, sample_before: null, sample_after: null, columns: [], approval_required: false, approval_reasons: [],
};

describe('ChangePreviewCard', () => {
  it('lists the affected columns and shows each changed value before and after', () => {
    render(<ChangePreviewCard preview={{
      ...base,
      columns: [
        { name: 'salary', action: 'update', expression: 'salary * 2', rows_changed: 2, nulls_added: 0 },
        { name: 'name', action: 'update', expression: 'NULL', rows_changed: 2, nulls_added: 2 },
      ],
      sample_before: { columns: ['id', 'name', 'salary'], rows: [[1, 'ann', 100], [2, 'bob', 200]] },
      sample_after: { salary: [200, 400], name: [null, null] },
    }} />);

    const cols = within(screen.getByRole('table', { name: 'Affected columns' })).getAllByRole('row').map((r) => r.textContent);
    expect(cols).toEqual(['ColumnChangeRows changedBecome NULL', 'salaryset to salary * 220', 'nameset to NULL22']);

    const diff = within(screen.getByRole('table', { name: 'Before and after' })).getAllByRole('row').map((r) => r.textContent);
    expect(diff).toEqual(['idnamesalary', '1ann → null100 → 200', '2bob → null200 → 400']);
  });

  it('shows whole-row changes with the plain sample', () => {
    render(<ChangePreviewCard preview={{
      ...base, kind: 'delete', statement_class: 'WRITE',
      columns: [{ name: 'id', action: 'delete', rows_changed: 1 }, { name: 'salary', action: 'delete', rows_changed: 1 }],
      sample_before: { columns: ['id', 'salary'], rows: [[3, 300]] },
    }} />);
    expect(screen.getAllByText('values deleted with their rows')).toHaveLength(2);
    expect(screen.queryByRole('table', { name: 'Before and after' })).toBeNull();
    expect(screen.getByText('Rows that would change (sample, before)')).toBeTruthy();
  });

  it('describes structure changes without row counts', () => {
    render(<ChangePreviewCard preview={{
      ...base, kind: 'alter_table', statement_class: 'DANGEROUS', affected_rows: 0,
      columns: [{ name: 'salary', action: 'drop' }, { name: 'name', action: 'rename', new_name: 'full_name' }],
    }} />);
    const rows = within(screen.getByRole('table', { name: 'Affected columns' })).getAllByRole('row').map((r) => r.textContent);
    expect(rows).toEqual(['ColumnChange', 'salarydropped', 'namerenamed to full_name']);
  });
});
