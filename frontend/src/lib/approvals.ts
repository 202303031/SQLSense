import type { ChangeRequest, PreviewResponse } from '../api/types';

/** A stored change request as the preview card expects it. */
export function previewOf(cr: ChangeRequest): PreviewResponse {
  const p = cr.preview ?? {};
  return {
    change_request_id: cr.id, statement_class: cr.statement_class, kind: cr.kind, sql: cr.sql,
    target_tables: cr.target_tables, confirmation: cr.requires_phrase ? 'type_table_name' : 'confirm',
    affected_rows: p.affected_rows ?? 0, table_rows: p.table_rows ?? {}, sample_before: p.sample_before ?? null,
    sample_after: p.sample_after ?? null, columns: p.columns ?? [], undo_available: !!p.undo_available,
    warnings: p.warnings ?? [], expires_at: cr.expires_at, approval_required: false, approval_reasons: [],
  };
}
