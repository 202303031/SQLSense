import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { api } from '../../api/client';
import type { ChangeRequest, WorkSession } from '../../api/types';
import { useAuthStore } from '../../store/useAuthStore';
import { renderWithQuery } from '../../test-utils';
import EditSession from './EditSession';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const ds = { id: 'ds', name: 'HR', table_count: 1, row_count: 30, source_kind: 'csv' as const };
const ws: WorkSession = {
  id: 'ws1', datasource_id: 'ds', status: 'active', tables: ['employees'], statements: 2, risky: false,
  columns_touched: { employees: { salary: 'update', rating: 'update' } }, commit_change_request_ids: [],
  started_at: '', last_activity_at: '', ended_at: null, expires_at: null,
};
const cr: ChangeRequest = {
  id: 'cr1', status: 'previewed', sql: '-- commit', statement_class: 'WRITE', kind: 'replace_table',
  target_tables: ['employees'], preview: { undo_available: true }, rows_affected: null, error: null, version_ids: null,
  requires_phrase: false, expires_at: new Date(Date.now() + 600_000).toISOString(), executed_at: null, created_at: null,
  approval_status: 'not_required', approval_reasons: [], approved_by: null, approved_at: null, approval_note: null,
};
const report = { table: 'employees', row_count: { before: 30, after: 30 }, schema: { added: [], removed: [], retyped: [], renamed: [] },
                 findings: [], quality: { before: 90, after: 90 }, summary: 'Rows stay at 30.', queries: [], recommendations: [] };

describe('EditSession', () => {
  it('starts a session', async () => {
    useAuthStore.setState({ user: { id: 'u', email: 'a@b.c', role: 'editor' } });
    vi.spyOn(api.workSessions, 'current').mockResolvedValue(null);
    const start = vi.spyOn(api.workSessions, 'start').mockResolvedValue(ws);
    renderWithQuery(<EditSession datasource={ds} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Start edit session' }));
    await waitFor(() => expect(start).toHaveBeenCalledWith('ds'));
  });

  it('shows the open session, commits it table by table, and rolls back after asking', async () => {
    useAuthStore.setState({ user: { id: 'u', email: 'a@b.c', role: 'editor' } });
    vi.spyOn(api.workSessions, 'current').mockResolvedValue(ws);
    const commit = vi.spyOn(api.workSessions, 'commit').mockResolvedValue({
      session: { ...ws, status: 'committing' }, changes: [{ change_request: cr, report, confirmation: 'confirm' }],
    });
    const confirm = vi.spyOn(api.sql, 'confirm').mockResolvedValue({ ...cr, status: 'executed', rows_affected: 30 });
    const rollback = vi.spyOn(api.workSessions, 'rollback').mockResolvedValue({ ...ws, status: 'rolled_back' });
    renderWithQuery(<EditSession datasource={ds} />);

    const bar = await screen.findByRole('region', { name: 'Edit session' });
    expect(within(bar).getByText('Editing a working copy')).toBeTruthy();
    expect(within(bar).getByText(/2 changes · columns: employees.salary, employees.rating/)).toBeTruthy();

    fireEvent.click(within(bar).getByRole('button', { name: 'Commit…' }));
    await waitFor(() => expect(commit).toHaveBeenCalledWith('ws1'));
    const section = await screen.findByRole('region', { name: 'Commit employees' });
    expect(within(section).getByText('Rows stay at 30.')).toBeTruthy();
    fireEvent.click(within(section).getByRole('button', { name: 'Commit employees' }));
    await waitFor(() => expect(confirm).toHaveBeenCalledWith('cr1', undefined));
    expect((await within(section).findByRole('status')).textContent).toBe('Done: 30 rows affected.');
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));

    fireEvent.click(within(bar).getByRole('button', { name: 'Roll back' }));
    expect(rollback).not.toHaveBeenCalled();  // asks first
    fireEvent.click(screen.getByRole('button', { name: 'Yes, roll back' }));
    await waitFor(() => expect(rollback).toHaveBeenCalledWith('ws1'));
  });

  it('is not offered to viewers', async () => {
    useAuthStore.setState({ user: { id: 'u', email: 'a@b.c', role: 'viewer' } });
    vi.spyOn(api.workSessions, 'current').mockResolvedValue(null);
    renderWithQuery(<EditSession datasource={ds} />);
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByRole('button', { name: 'Start edit session' })).toBeNull();
  });
});
