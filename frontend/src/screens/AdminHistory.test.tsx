import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../api/client';
import type { AdminHistoryEntry } from '../api/types';
import { queryClient } from '../lib/queryClient';
import { useAuthStore } from '../store/useAuthStore';
import { renderWithQuery } from '../test-utils';
import App from '../App';
import AdminHistory from './AdminHistory';

afterEach(() => { cleanup(); vi.restoreAllMocks(); queryClient.clear(); window.history.pushState({}, '', '/'); });

const entry = (over: Partial<AdminHistoryEntry>): AdminHistoryEntry => ({
  id: 'h1', user_id: 'u1', email: 'ann@example.com', session_id: null, timestamp: new Date().toISOString(), affected_columns: null,
  action_type: 'sql_read', datasource_id: 'ds', change_request_id: null, original_nl_request: null,
  generated_sql: null, final_sql_executed: 'SELECT 1', statement_class: 'READ', target_table: 't', rows_affected: 1,
  status: 'executed', error: null, before_snapshot_ref: null, after_version_ref: null, duration_ms: 3,
  model_used: null, undo_available: false, ...over,
});

const renderPage = () => renderWithQuery(<MemoryRouter><AdminHistory /></MemoryRouter>);

describe('AdminHistory', () => {
  it("lists everyone's entries and filters by user email from the first page", async () => {
    const list = vi.spyOn(api.admin, 'history').mockResolvedValue({
      total: 2, items: [entry({}), entry({ id: 'h2', email: 'bob@example.com', original_nl_request: 'how many?' })],
    });
    renderPage();
    expect(await screen.findByText('ann@example.com')).toBeTruthy();
    expect(screen.getByText('bob@example.com')).toBeTruthy();
    expect(screen.getByText('how many?')).toBeTruthy();
    expect(list).toHaveBeenCalledWith(expect.objectContaining({ limit: 50, offset: 0 }));

    fireEvent.change(screen.getByLabelText('User email'), { target: { value: ' bob ' } });
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ email: 'bob', offset: 0 })));
    fireEvent.change(screen.getByLabelText('Statement class'), { target: { value: 'WRITE' } });
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ email: 'bob', statement_class: 'WRITE' })));
  });

  it('exports the filtered rows as a CSV download', async () => {
    vi.spyOn(api.admin, 'history').mockResolvedValue({ total: 0, items: [] });
    const exportCsv = vi.spyOn(api.admin, 'exportCsv').mockResolvedValue(new Blob(['id\n']));
    const createUrl = vi.fn(() => 'blob:x');
    Object.assign(URL, { createObjectURL: createUrl, revokeObjectURL: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    renderPage();
    expect(await screen.findByText('No entries match.')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Action'), { target: { value: 'execute' } });
    fireEvent.click(screen.getByRole('button', { name: /Export CSV/ }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(exportCsv).toHaveBeenCalledWith(expect.objectContaining({ action_type: 'execute' }));
    expect(exportCsv.mock.calls[0][0]).not.toHaveProperty('offset');
  });

  it('shows the error when the export fails', async () => {
    vi.spyOn(api.admin, 'history').mockResolvedValue({ total: 0, items: [] });
    vi.spyOn(api.admin, 'exportCsv').mockRejectedValue(new Error('Admin only'));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Export CSV/ }));
    expect((await screen.findByRole('alert')).textContent).toBe('Admin only');
  });
});

describe('the /admin/history route', () => {
  const visit = (role: 'admin' | 'editor') => {
    useAuthStore.setState({ user: { id: 'u', email: 'a@b.c', role }, token: 't', isAuthenticated: true });
    vi.spyOn(api.auth, 'me').mockResolvedValue({ user: { id: 'u', email: 'a@b.c', role } });
    vi.spyOn(api.datasources, 'list').mockResolvedValue([]);
    vi.spyOn(api.practice, 'list').mockResolvedValue([]);
    const history = vi.spyOn(api.admin, 'history').mockResolvedValue({ total: 0, items: [] });
    window.history.pushState({}, '', '/admin/history');
    render(<QueryClientProvider client={queryClient}><App /></QueryClientProvider>);
    return history;
  };

  it('is open to admins, with a link from the workspace', async () => {
    visit('admin');
    expect(await screen.findByRole('heading', { name: 'All history' })).toBeTruthy();
    fireEvent.click(screen.getByRole('link', { name: 'Back to the workspace' }));
    expect(await screen.findByRole('link', { name: /All history \(admin\)/ })).toBeTruthy();
  });

  it('sends everyone else back to the workspace, without the link', async () => {
    const history = visit('editor');
    await waitFor(() => expect(window.location.pathname).toBe('/'));
    expect(screen.queryByRole('heading', { name: 'All history' })).toBeNull();
    expect(screen.queryByRole('link', { name: /All history/ })).toBeNull();
    expect(history).not.toHaveBeenCalled();
  });
});
