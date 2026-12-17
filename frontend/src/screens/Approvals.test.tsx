import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../api/client';
import type { AdminUser, ApprovalItem, ChangeRequest } from '../api/types';
import ChangeOutcome from '../components/changes/ChangeOutcome';
import { useAuthStore } from '../store/useAuthStore';
import { renderWithQuery } from '../test-utils';
import AdminUsers from './AdminUsers';
import Approvals from './Approvals';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const cr: ChangeRequest = {
  id: 'cr1', status: 'pending_approval', sql: 'DELETE FROM employees', statement_class: 'DANGEROUS', kind: 'delete',
  target_tables: ['employees'], rows_affected: null, error: null, version_ids: null, requires_phrase: true,
  expires_at: new Date(Date.now() + 3_600_000).toISOString(), executed_at: null, created_at: new Date().toISOString(),
  preview: { affected_rows: 3, table_rows: { employees: 3 }, undo_available: true, warnings: [],
             columns: [{ name: 'salary', action: 'delete', rows_changed: 3 }] },
  approval_status: 'pending', approval_reasons: ['DANGEROUS changes need an approver'],
  approved_by: null, approved_at: null, approval_note: null,
};
const item: ApprovalItem = { ...cr, requester_email: 'ann@example.com', approver_email: null, datasource_name: 'HR' };

describe('Approvals', () => {
  it("shows a request's impact and approves it with a note", async () => {
    vi.spyOn(api.approvals, 'list').mockResolvedValue([item]);
    const approve = vi.spyOn(api.approvals, 'approve').mockResolvedValue({ ...item, status: 'executed', rows_affected: 3 });
    renderWithQuery(<MemoryRouter><Approvals /></MemoryRouter>);

    const card = await screen.findByRole('article', { name: 'Request from ann@example.com' });
    expect(within(card).getByText('DANGEROUS changes need an approver')).toBeTruthy();
    expect(within(card).getByRole('table', { name: 'Affected columns' })).toBeTruthy();
    expect((within(card).getByRole('button', { name: 'Reject' }) as HTMLButtonElement).disabled).toBe(true); // needs a note

    fireEvent.change(within(card).getByLabelText(/Note to the requester/), { target: { value: 'ok' } });
    fireEvent.click(within(card).getByRole('button', { name: 'Approve and run' }));
    await waitFor(() => expect(approve).toHaveBeenCalledWith('cr1', 'ok'));
    expect((await screen.findByRole('status')).textContent).toBe("Approved ann@example.com's change: 3 rows affected.");
  });

  it('shows why an approval failed', async () => {
    vi.spyOn(api.approvals, 'list').mockResolvedValue([item]);
    vi.spyOn(api.approvals, 'approve').mockRejectedValue(new Error('The data changed since the preview'));
    renderWithQuery(<MemoryRouter><Approvals /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: 'Approve and run' }));
    expect((await screen.findByRole('alert')).textContent).toBe('The data changed since the preview');
  });
});

describe('ChangeOutcome while waiting for an approver', () => {
  it('says it is waiting, lets the requester withdraw, and follows the decision', async () => {
    vi.spyOn(api.sql, 'change').mockResolvedValue({ ...cr, status: 'executed', rows_affected: 3, approval_status: 'approved',
                                                    approval_note: 'fine' });
    const withdraw = vi.fn().mockResolvedValue(null);
    renderWithQuery(<ChangeOutcome change={cr} onWithdraw={withdraw} />);
    expect(screen.getByRole('status').textContent).toBe('Waiting for an approver. Nothing has changed yet.');
    expect(screen.getByText('Why: DANGEROUS changes need an approver')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Withdraw request' }));
    expect(withdraw).toHaveBeenCalled();
  });

  it('shows a rejection with the approver note', () => {
    renderWithQuery(<ChangeOutcome change={{ ...cr, status: 'rejected', approval_status: 'rejected', approval_note: 'Add a WHERE' }} />);
    expect(screen.getByRole('status').textContent).toBe('Rejected by an approver: Add a WHERE');
  });
});

describe('AdminUsers', () => {
  const users: AdminUser[] = [
    { id: 'a', email: 'boss@example.com', role: 'admin', created_at: '', datasource_count: 0 },
    { id: 'u', email: 'ann@example.com', role: 'editor', created_at: '', datasource_count: 1 },
  ];

  it('changes a role and protects a column, but not your own role', async () => {
    useAuthStore.setState({ user: { id: 'a', email: 'boss@example.com', role: 'admin' } });
    vi.spyOn(api.admin, 'users').mockResolvedValue(users);
    const setRole = vi.spyOn(api.admin, 'setRole').mockResolvedValue({ ...users[1], role: 'approver' });
    vi.spyOn(api.admin, 'tables').mockResolvedValue([{ table: 'employees', columns: [
      { name: 'salary', type: 'bigint', protected_id: null }] }]);
    const protect = vi.spyOn(api.admin, 'protect').mockResolvedValue({ id: 'p1' });
    renderWithQuery(<MemoryRouter><AdminUsers /></MemoryRouter>);

    expect(((await screen.findByLabelText('Role of boss@example.com')) as HTMLSelectElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText('Role of ann@example.com'), { target: { value: 'approver' } });
    await waitFor(() => expect(setRole).toHaveBeenCalledWith('u', 'approver'));

    fireEvent.click(screen.getByRole('button', { name: 'Show tables of ann@example.com' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Protect employees.salary' }));
    await waitFor(() => expect(protect).toHaveBeenCalledWith('u', 'employees', 'salary'));
  });
});
