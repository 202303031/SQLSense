import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { api } from '../../api/client';
import type { UploadResult } from '../../api/types';
import { renderWithQuery } from '../../test-utils';
import UploadDialog from './UploadDialog';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe('UploadDialog', () => {
  it("shows the chosen file's columns and their types", async () => {
    const { container } = renderWithQuery(<UploadDialog onClose={() => {}} />);
    const file = new File(['Order ID,Amount,Note\n1,9.5,ok\n2,3,\n'], 'Orders.csv', { type: 'text/csv' });
    fireEvent.change(container.querySelector('input[type=file]')!, { target: { files: [file] } });

    const list = await screen.findByRole('list', { name: 'Detected columns' });
    const items = within(list).getAllByRole('listitem').map((li) => li.textContent);
    expect(items).toEqual(['order_id ← Order IDbigint', 'amountdouble precision', 'notetext']);
    expect(screen.getByText(/first 2 rows/)).toBeTruthy();
    expect((screen.getByDisplayValue('orders') as HTMLInputElement).value).toBe('orders');
  });

  it('uploads a PDF without a column preview and shows what was read', async () => {
    const result: UploadResult = {
      id: 'ds9', name: 'report', table_count: 1, row_count: 4, source_kind: 'pdf',
      report: {
        page_count: 3, text_chunks: 2, text_pages: [1, 3], ocr_pages: [3], ocr_available: true,
        tables: [{ name: 'report_p1_1', source_table: 'p1_1', pages: [1, 2], row_count: 4, columns: ['region', 'revenue'] }],
        skipped: [{ page: 2, reason: 'table 2 has no data rows' }],
      },
    };
    const upload = vi.spyOn(api.datasources, 'upload').mockResolvedValue(result);
    const onClose = vi.fn();
    const { container } = renderWithQuery(<UploadDialog onClose={onClose} />);
    const file = new File(['%PDF-1.4'], 'Report.pdf', { type: 'application/pdf' });
    fireEvent.change(container.querySelector('input[type=file]')!, { target: { files: [file] } });

    expect(screen.queryByRole('list', { name: 'Detected columns' })).toBeNull();
    expect(screen.getByRole('note').textContent).toContain('report_p1_1');
    fireEvent.click(screen.getByRole('button', { name: 'Upload & Process' }));
    await waitFor(() => expect(upload).toHaveBeenCalledWith(file, 'report'));

    const tables = await screen.findByRole('list', { name: 'Tables created' });
    expect(within(tables).getByText('report_p1_1')).toBeTruthy();
    expect(within(tables).getByText('pages 1, 2 · 4 rows · 2 cols')).toBeTruthy();
    expect(screen.getByText(/Text from pages 1, 3/).textContent).toContain('(OCR: page 3)');
    expect(within(screen.getByRole('list', { name: 'Skipped' })).getByText('Page 2: table 2 has no data rows')).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    expect(onClose).toHaveBeenCalled();
  });
});
