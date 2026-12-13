import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ConfirmControls from './ConfirmControls';

afterEach(cleanup);

const later = () => new Date(Date.now() + 120_000).toISOString();

describe('ConfirmControls', () => {
  it('keeps Confirm disabled until the table name is typed exactly', async () => {
    const onConfirm = vi.fn(async () => null);
    render(<ConfirmControls confirmation="type_table_name" phrase="orders" expiresAt={later()}
                            onConfirm={onConfirm} onReject={vi.fn(async () => null)} />);
    const button = screen.getByRole('button', { name: 'Confirm change' }) as HTMLButtonElement;
    const input = screen.getByLabelText('Confirmation phrase');
    expect(button.disabled).toBe(true);
    fireEvent.change(input, { target: { value: 'order' } });
    expect(button.disabled).toBe(true);
    fireEvent.change(input, { target: { value: ' orders ' } });
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    await waitFor(() => expect(onConfirm).toHaveBeenCalledWith('orders'));
  });

  it('confirms a plain write without a phrase', async () => {
    const onConfirm = vi.fn(async () => null);
    render(<ConfirmControls confirmation="confirm" onConfirm={onConfirm} onReject={vi.fn(async () => null)} />);
    expect(screen.queryByLabelText('Confirmation phrase')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm change' }));
    await waitFor(() => expect(onConfirm).toHaveBeenCalledWith(undefined));
  });

  it('calls reject and shows a returned error', async () => {
    const onReject = vi.fn(async () => 'Change request is already executed');
    render(<ConfirmControls confirmation="confirm" onConfirm={vi.fn(async () => null)} onReject={onReject} />);
    fireEvent.click(screen.getByRole('button', { name: 'Reject' }));
    expect((await screen.findByRole('alert')).textContent).toBe('Change request is already executed');
    expect(onReject).toHaveBeenCalledOnce();
  });

  it('disables Confirm once the preview has expired', () => {
    render(<ConfirmControls confirmation="confirm" expiresAt={new Date(Date.now() - 1000).toISOString()}
                            onConfirm={vi.fn(async () => null)} onReject={vi.fn(async () => null)} />);
    expect((screen.getByRole('button', { name: 'Confirm change' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Preview expired/)).toBeTruthy();
  });
});
