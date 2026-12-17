import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react';
import { api } from '../../api/client';
import type { ChangeRequest, HistoryEntry } from '../../api/types';
import { renderWithQuery } from '../../test-utils';
import HistoryPanel from './HistoryPanel';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const entry = (over: Partial<HistoryEntry>): HistoryEntry => ({
  id: 'h1', user_id: 'u', session_id: null, timestamp: new Date().toISOString(), action_type: 'execute',
  datasource_id: 'ds', change_request_id: 'cr1', original_nl_request: null, generated_sql: null, affected_columns: null,
  final_sql_executed: 'UPDATE t SET a = 1', statement_class: 'WRITE', target_table: 't', rows_affected: 3,
  status: 'executed', error: null, before_snapshot_ref: null, after_version_ref: null, duration_ms: 4,
  model_used: null, undo_available: false, ...over,
});

describe('HistoryPanel', () => {
  it('lists entries for the datasource and offers undo only where the server allows it', async () => {
    const list = vi.spyOn(api.history, 'list').mockResolvedValue({
      total: 2, items: [entry({ id: 'h1', undo_available: true }), entry({ id: 'h2', final_sql_executed: 'DELETE FROM t' })],
    });
    const undo = vi.spyOn(api.sql, 'undo').mockResolvedValue({} as ChangeRequest);
    renderWithQuery(<HistoryPanel datasourceId="ds" />);

    expect(await screen.findByText('UPDATE t SET a = 1')).toBeTruthy();
    expect(list).toHaveBeenCalledWith(expect.objectContaining({ datasource_id: 'ds', limit: 50, offset: 0 }));

    fireEvent.click(screen.getByText('DELETE FROM t'));
    expect(screen.queryByRole('button', { name: /Undo this change/ })).toBeNull();

    fireEvent.click(screen.getByText('UPDATE t SET a = 1'));
    fireEvent.click(await screen.findByRole('button', { name: /Undo this change/ }));
    await waitFor(() => expect(undo).toHaveBeenCalledWith('cr1'));
  });

  it('filters by action and starts again from the first page', async () => {
    const list = vi.spyOn(api.history, 'list').mockResolvedValue({ total: 0, items: [] });
    renderWithQuery(<HistoryPanel datasourceId="ds" />);
    expect(await screen.findByText('Nothing here yet.')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Action'), { target: { value: 'undo' } });
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ action_type: 'undo', offset: 0 })));
  });

  it("downloads the user's change log as text or CSV", async () => {
    vi.spyOn(api.history, 'list').mockResolvedValue({ total: 0, items: [] });
    const exportLog = vi.spyOn(api.history, 'exportLog').mockResolvedValue(new Blob(['# log']));
    const created = vi.fn(() => 'blob:x');
    Object.assign(URL, { createObjectURL: created, revokeObjectURL: vi.fn() });
    renderWithQuery(<HistoryPanel datasourceId="ds" />);
    fireEvent.click(screen.getByRole('button', { name: 'Download change log as text' }));
    await waitFor(() => expect(exportLog).toHaveBeenCalledWith('log'));
    await waitFor(() => expect(created).toHaveBeenCalled());
    fireEvent.click(screen.getByRole('button', { name: 'Download change log as CSV' }));
    await waitFor(() => expect(exportLog).toHaveBeenCalledWith('csv'));
  });

  it('shows why the download failed', async () => {
    vi.spyOn(api.history, 'list').mockResolvedValue({ total: 0, items: [] });
    vi.spyOn(api.history, 'exportLog').mockRejectedValue(new Error('Session expired'));
    renderWithQuery(<HistoryPanel datasourceId="ds" />);
    fireEvent.click(screen.getByRole('button', { name: 'Download change log as CSV' }));
    expect((await screen.findByRole('alert')).textContent).toBe('Session expired');
  });
});
