import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react';
import { api } from '../../api/client';
import type { ChangeRequest, ReuploadResponse } from '../../api/types';
import { renderWithQuery } from '../../test-utils';
import ReuploadDialog from './ReuploadDialog';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const ds = { id: 'ds', name: 'HR', table_count: 2, row_count: 10, source_kind: 'csv' as const };
const cr: ChangeRequest = {
  id: 'cr9', status: 'previewed', sql: '', statement_class: 'DANGEROUS', kind: 'replace_table', target_tables: ['employees'],
  preview: { undo_available: true }, rows_affected: null, error: null, version_ids: null, requires_phrase: true,
  expires_at: new Date(Date.now() + 600_000).toISOString(), executed_at: null, created_at: null, approval_status: 'not_required' as const, approval_reasons: [], approved_by: null, approved_at: null, approval_note: null,
};
const staged: ReuploadResponse = {
  change_request: cr, confirmation: 'type_table_name',
  report: { table: 'employees', row_count: { before: 10, after: 12 }, schema: { added: [], removed: [], retyped: [], renamed: [] },
            findings: [], quality: { before: 90, after: 90 }, summary: 'Rows went from 10 to 12 (+20.0%).',
            queries: [], recommendations: [] },
};

describe('ReuploadDialog', () => {
  it('stages the file for the chosen table, shows the report, and replaces only after the name is typed', async () => {
    vi.spyOn(api.datasources, 'schema').mockResolvedValue({ tables: [{ name: 'employees', columns: [] }, { name: 'depts', columns: [] }] });
    const reupload = vi.spyOn(api.datasources, 'reupload').mockResolvedValue(staged);
    const confirm = vi.spyOn(api.sql, 'confirm').mockResolvedValue({ ...cr, status: 'executed', rows_affected: 12 });
    renderWithQuery(<ReuploadDialog datasource={ds} onClose={() => {}} />);

    const file = new File(['a,b\n1,2\n'], 'employees.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByLabelText('Data file'), { target: { files: [file] } });
    const compare = screen.getByRole('button', { name: 'Compare' }) as HTMLButtonElement;
    await screen.findByLabelText('Table');
    expect(compare.disabled).toBe(true); // two tables: one must be chosen
    fireEvent.change(screen.getByLabelText('Table'), { target: { value: 'employees' } });
    fireEvent.click(compare);
    await waitFor(() => expect(reupload).toHaveBeenCalledWith('ds', file, 'employees', undefined));

    expect(await screen.findByText(staged.report.summary)).toBeTruthy();
    const replace = screen.getByRole('button', { name: 'Replace employees' }) as HTMLButtonElement;
    expect(replace.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText('Confirmation phrase'), { target: { value: 'employees' } });
    fireEvent.click(replace);
    await waitFor(() => expect(confirm).toHaveBeenCalledWith('cr9', 'employees'));
    expect(await screen.findByText(/Done: 12 rows affected/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Undo' })).toBeTruthy();
  });

  it('shows why staging failed', async () => {
    vi.spyOn(api.datasources, 'schema').mockResolvedValue({ tables: [{ name: 'employees', columns: [] }] });
    vi.spyOn(api.datasources, 'reupload').mockRejectedValue(new Error('CSV has no header row'));
    renderWithQuery(<ReuploadDialog datasource={ds} onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText('Data file'), { target: { files: [new File(['x'], 'x.csv')] } });
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }));
    expect((await screen.findByRole('alert')).textContent).toBe('CSV has no header row');
  });

  it('sends the PDF table to use when one is named', async () => {
    vi.spyOn(api.datasources, 'schema').mockResolvedValue({ tables: [{ name: 'report_p1_1', columns: [] }] });
    const reupload = vi.spyOn(api.datasources, 'reupload').mockResolvedValue(staged);
    renderWithQuery(<ReuploadDialog datasource={{ ...ds, source_kind: 'pdf' }} onClose={() => {}} />);
    expect(screen.queryByLabelText('Table in the PDF')).toBeNull(); // only for PDF files
    const file = new File(['%PDF-1.4'], 'report_v2.pdf', { type: 'application/pdf' });
    fireEvent.change(screen.getByLabelText('Data file'), { target: { files: [file] } });
    fireEvent.change(screen.getByLabelText('Table in the PDF'), { target: { value: ' p3_1 ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }));
    await waitFor(() => expect(reupload).toHaveBeenCalledWith('ds', file, undefined, 'p3_1'));
  });
});
