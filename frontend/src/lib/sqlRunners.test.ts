import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../api/client';
import type { ChangeRequest, ClassifyResult, PreviewResponse, ReadResult } from '../api/types';
import { useWorkspaceStore } from '../store/useWorkspaceStore';
import { changeAction, runSql } from './runners';

const cls = (over: Partial<ClassifyResult>): ClassifyResult => ({
  statement_class: 'READ', kind: 'select', sql: 'x', target_tables: [], reasons: [], allowed: true,
  needs_preview: false, confirmation: 'none', denied_reason: null, ...over,
});
const read: ReadResult = { columns: ['a'], rows: [[1]], row_count: 1, truncated: false, truncated_reason: null,
                           duration_ms: 2, sql: 'SELECT 1 AS a' };
const preview: PreviewResponse = {
  change_request_id: 'cr1', statement_class: 'WRITE', kind: 'update', sql: 'UPDATE t SET a = 1', target_tables: ['t'],
  confirmation: 'confirm', affected_rows: 3, table_rows: { t: 10 }, sample_before: null, sample_after: null, columns: [], undo_available: true,
  warnings: [], expires_at: null, approval_required: false, approval_reasons: [],
};
const change = (status: string): ChangeRequest => ({
  id: 'cr1', status, sql: preview.sql, statement_class: 'WRITE', kind: 'update', target_tables: ['t'],
  preview: { undo_available: true }, rows_affected: 3, error: null, version_ids: [], requires_phrase: false,
  expires_at: null, executed_at: null, created_at: null, approval_status: 'not_required' as const, approval_reasons: [], approved_by: null, approved_at: null, approval_note: null,
});

beforeEach(() => useWorkspaceStore.setState({ notebooks: {} }));
afterEach(() => vi.restoreAllMocks());

const cell = (id: string) => useWorkspaceStore.getState().getCell('ds', id)!;

describe('runSql', () => {
  it('runs reads directly', async () => {
    vi.spyOn(api.sql, 'classify').mockResolvedValue(cls({}));
    const run = vi.spyOn(api.sql, 'run').mockResolvedValue(read);
    const prev = vi.spyOn(api.sql, 'preview');
    const { cellId, done } = runSql('ds', 'SELECT 1 AS a');
    await done;
    expect(run).toHaveBeenCalledWith('SELECT 1 AS a', 'ds');
    expect(prev).not.toHaveBeenCalled();
    expect(cell(cellId)).toMatchObject({ kind: 'sql', status: 'done', read });
  });

  it('previews writes and never runs them', async () => {
    vi.spyOn(api.sql, 'classify').mockResolvedValue(cls({ statement_class: 'WRITE', needs_preview: true }));
    const run = vi.spyOn(api.sql, 'run');
    vi.spyOn(api.sql, 'preview').mockResolvedValue(preview);
    const { cellId, done } = runSql('ds', 'UPDATE t SET a = 1');
    await done;
    expect(run).not.toHaveBeenCalled();
    expect(cell(cellId)).toMatchObject({ status: 'done', preview });
  });

  it('shows why a statement is not allowed', async () => {
    vi.spyOn(api.sql, 'classify').mockResolvedValue(cls({ statement_class: 'DDL', allowed: false, denied_reason: 'DDL is admin-only' }));
    const { cellId, done } = runSql('ds', 'DROP TABLE t');
    await done;
    expect(cell(cellId)).toMatchObject({ status: 'error', error: 'DDL is admin-only' });
  });
});

describe('changeAction', () => {
  async function previewed() {
    vi.spyOn(api.sql, 'classify').mockResolvedValue(cls({ statement_class: 'WRITE', needs_preview: true }));
    vi.spyOn(api.sql, 'preview').mockResolvedValue(preview);
    const { cellId, done } = runSql('ds', 'UPDATE t SET a = 1');
    await done;
    return cellId;
  }

  it('confirms, then undoes the same change request', async () => {
    const id = await previewed();
    const confirm = vi.spyOn(api.sql, 'confirm').mockResolvedValue(change('executed'));
    const undo = vi.spyOn(api.sql, 'undo').mockResolvedValue(change('undone'));
    expect(await changeAction('ds', id, 'confirm')).toBeNull();
    expect(confirm).toHaveBeenCalledWith('cr1', undefined);
    expect(cell(id).change?.status).toBe('executed');
    expect(await changeAction('ds', id, 'undo')).toBeNull();
    expect(undo).toHaveBeenCalledWith('cr1');
    expect(cell(id).change?.status).toBe('undone');
  });

  it('re-reads the change after a failed confirm', async () => {
    const id = await previewed();
    vi.spyOn(api.sql, 'confirm').mockRejectedValue(new ApiError(410, 'Preview expired; preview the statement again'));
    vi.spyOn(api.sql, 'change').mockResolvedValue(change('expired'));
    expect(await changeAction('ds', id, 'confirm')).toMatch(/Preview expired/);
    expect(cell(id).change?.status).toBe('expired');
  });

  it('keeps the preview when a wrong phrase is rejected', async () => {
    const id = await previewed();
    vi.spyOn(api.sql, 'confirm').mockRejectedValue(new ApiError(400, "Type the table name 't' to confirm this change"));
    vi.spyOn(api.sql, 'change').mockResolvedValue(change('previewed'));
    expect(await changeAction('ds', id, 'confirm', 'x')).toMatch(/Type the table name/);
    expect(cell(id).change).toBeUndefined();
  });
});
