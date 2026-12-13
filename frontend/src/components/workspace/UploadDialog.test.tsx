import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, screen, within } from '@testing-library/react';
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
});
