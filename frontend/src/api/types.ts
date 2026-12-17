// Mirrors docs/api-contract.md. Change the contract first, then these types.

/** Access levels, lowest first: viewers only read; editors' risky changes wait for an approver. */
export type Role = 'viewer' | 'editor' | 'approver' | 'admin';
export const ROLES: Role[] = ['viewer', 'editor', 'approver', 'admin'];

export interface User {
  id: string;
  email: string;
  role: Role;
}

export interface AuthResponse {
  access_token: string;
  user: User;
}

/** `password`: at least 8 characters (422 otherwise); an email that is taken gets 400. */
export interface RegisterRequest {
  email: string;
  password: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface Datasource {
  id: string;
  name: string;
  table_count: number;
  row_count: number;
  source_kind: 'csv' | 'pdf';
}

/** One table created from a PDF. `source_table` is `p<page>_<n>`: the n-th table found on that page. */
export interface PdfUploadTable {
  name: string;
  source_table: string;
  pages: number[];
  row_count: number;
  columns: string[];
}

/** What a PDF upload read and what it skipped. `page` is null for skips that are not about one page. */
export interface PdfUploadReport {
  page_count: number;
  tables: PdfUploadTable[];
  text_chunks: number;
  text_pages: number[];
  ocr_pages: number[];
  ocr_available: boolean;
  skipped: { page: number | null; reason: string }[];
}

/** POST /api/datasources/upload. `report` is null for CSV uploads. */
export interface UploadResult extends Datasource {
  report: PdfUploadReport | null;
}

/** Where a table version's data came from. Null for versions made by SQL and for older rows. */
export interface TableSource {
  kind: 'csv' | 'pdf';
  file: string;
  table?: string;
  pages?: number[];
}

export interface TableColumn {
  name: string;
  type: string;
  /** An admin protected it: changes to it wait for an approver. */
  protected?: boolean;
}

export interface TableSchema {
  name: string;
  columns: TableColumn[];
}

export interface SchemaResponse {
  tables: TableSchema[];
}

/** GET /api/datasources/{id}/preview: the first rows of one table. */
export interface TablePreview {
  columns: string[];
  rows: unknown[][];
}

export interface Rows {
  columns: string[];
  rows: unknown[][];
}

export interface QueryRequest {
  datasource_id: string;
  question: string;
}

export interface QueryRun {
  id: string;
  datasource_id: string;
  question: string;
  sql: string;
  created_at: string;
}

// ------------------------------------------------------------------ SSE events (POST /api/query)
// Each step emits {status: "running"} when it starts and {status: "completed", payload} when it ends.
// `answer` and `error` are only ever sent as "completed".

export type StepStatus = 'running' | 'completed';

interface StepEvent<S extends string, P> {
  step: S;
  status: StepStatus;
  payload?: P;
  ts: string;
}

export type TruncatedReason = 'row_limit' | 'max_result_bytes' | 'max_cell_chars';

export interface AnswerPayload {
  columns: string[];
  rows: unknown[][];
  sql: string;
  truncated: boolean;
  truncated_reason: TruncatedReason | null;
  explanation: string;
  total_ms: number;
  tokens: Record<string, number>;
  model_used: string | null;
  /** `document`: answered from a PDF's text; `sources` are the passages, `sql`, `columns`, `rows` empty. */
  kind: 'sql' | 'document';
  sources: DocumentSource[];
}

/** A passage of a PDF a document answer drew on (text cut at 600 characters). */
export interface DocumentSource {
  page: number;
  text: string;
  ocr: boolean;
}

export interface ErrorPayload {
  message: string | null;
  stage: string | null;
  status_code?: number;
}

export type SSEEventUnderstand = StepEvent<'understand', {
  relevant_tables: string[];
  route: 'sql' | 'document';
  passages: number;
}>;
export type SSEEventGenerate = StepEvent<'generate', { sql: string }>;
export type SSEEventValidate = StepEvent<'validate', { ok: boolean; reason?: string | null }>;
export type SSEEventExecute = StepEvent<'execute', { row_count: number; duration_ms: number; db_error?: string | null }>;
export type SSEEventRepair = StepEvent<'repair', { attempt: number; db_error: string | null; new_sql: string }>;
export type SSEEventAnswerDocument = StepEvent<'answer_document', never>; // only sent as running
export type SSEEventAnswer = StepEvent<'answer', AnswerPayload>;
export type SSEEventError = StepEvent<'error', ErrorPayload>;

export type QuerySSEEvent =
  | SSEEventUnderstand
  | SSEEventGenerate
  | SSEEventValidate
  | SSEEventExecute
  | SSEEventRepair
  | SSEEventAnswerDocument
  | SSEEventAnswer
  | SSEEventError;

// ------------------------------------------------------------------ direct SQL (/api/sql)

export type StatementClass = 'READ' | 'WRITE' | 'DDL' | 'DANGEROUS' | 'REJECTED';
export type Confirmation = 'none' | 'confirm' | 'type_table_name';

export interface ClassifyResult {
  statement_class: StatementClass;
  kind: string;
  sql: string;
  target_tables: string[];
  reasons: string[];
  allowed: boolean;
  needs_preview: boolean;
  confirmation: Confirmation;
  denied_reason: string | null;
}

/** POST /api/sql/run */
export interface ReadResult {
  columns: string[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
  truncated_reason: TruncatedReason | null;
  duration_ms: number;
  sql: string;
}

/** POST /api/sql/preview */
/** How a write changes one column (from the dry run). Counts are missing when they could not be measured. */
export interface ColumnImpact {
  name: string;
  action: 'update' | 'insert' | 'delete' | 'drop' | 'add' | 'rename' | 'retype' | 'alter' | 'merge' | string;
  expression?: string;
  new_name?: string;
  new_type?: string;
  rows_changed?: number;
  nulls_added?: number;
}

export interface PreviewResponse {
  change_request_id: string;
  statement_class: StatementClass;
  kind: string;
  sql: string;
  target_tables: string[];
  confirmation: Confirmation;
  affected_rows: number;
  table_rows: Record<string, number>;
  sample_before: Rows | null;
  /** UPDATE: each updated column's new value for every row of `sample_before`, in the same order. */
  sample_after: Record<string, unknown[]> | null;
  columns: ColumnImpact[];
  undo_available: boolean;
  warnings: string[];
  expires_at: string | null;
  /** The change waits for an approver after it is confirmed, for these reasons. */
  approval_required: boolean;
  approval_reasons: string[];
}

export type ChangeStatus = 'previewed' | 'pending_approval' | 'executed' | 'failed' | 'rejected' | 'expired' | 'stale' | 'undone';
export type ApprovalStatus = 'not_required' | 'required' | 'pending' | 'approved' | 'rejected' | 'stale' | 'expired' | 'withdrawn';

/** A change request as /api/sql/changes/{id}[/confirm|/reject|/undo] return it. */
export interface ChangeRequest {
  id: string;
  status: ChangeStatus | string;
  sql: string;
  statement_class: StatementClass;
  kind: string;
  target_tables: string[];
  preview: {
    affected_rows?: number;
    table_rows?: Record<string, number>;
    sample_before?: Rows | null;
    sample_after?: Record<string, unknown[]> | null;
    columns?: ColumnImpact[];
    undo_available?: boolean;
    warnings?: string[];
  } | null;
  rows_affected: number | null;
  error: string | null;
  version_ids: string[] | null;
  requires_phrase: boolean;
  expires_at: string | null;
  executed_at: string | null;
  created_at: string | null;
  approval_status: ApprovalStatus;
  approval_reasons: string[];
  approved_by: string | null;
  approved_at: string | null;
  /** The approver's note (required when rejecting); for a stale request, what changed. */
  approval_note: string | null;
}

// ------------------------------------------------------------------ history (/api/history)

export interface HistoryEntry {
  id: string;
  user_id: string;
  session_id: string | null;
  timestamp: string;
  action_type: 'nl_query' | 'sql_read' | 'preview' | 'execute' | 'reject' | 'undo' | string;
  datasource_id: string | null;
  change_request_id: string | null;
  original_nl_request: string | null;
  generated_sql: string | null;
  final_sql_executed: string | null;
  statement_class: string | null;
  target_table: string | null;
  rows_affected: number | null;
  status: string;
  error: string | null;
  before_snapshot_ref: string | null;
  after_version_ref: string | null;
  duration_ms: number | null;
  model_used: string | null;
  /** Writes: which columns changed and how (no expressions or samples). */
  affected_columns: ColumnImpact[] | null;
  undo_available: boolean;
}

export interface HistoryPage {
  total: number;
  items: HistoryEntry[];
}

export interface HistoryFilters {
  datasource_id?: string;
  action_type?: string;
  status?: string;
  statement_class?: string;
  table?: string;
  /** ISO 8601 */
  date_from?: string;
  date_to?: string;
  limit?: number;
  offset?: number;
}

/** /api/admin/history: everyone's entries (admins only). `email` matches part of the address. */
export interface AdminHistoryFilters extends HistoryFilters {
  user_id?: string;
  email?: string;
}

export interface AdminHistoryEntry extends HistoryEntry {
  email: string;
}

export interface AdminHistoryPage {
  total: number;
  items: AdminHistoryEntry[];
}

export interface HistoryDiff {
  available: boolean;
  reason?: string;
  schema_changes: { column: string; change: 'added' | 'removed' | 'retyped'; type?: string; from?: string; to?: string }[];
  row_count?: { before: number | null; after: number | null };
  removed: Rows | null;
  added: Rows | null;
}

// ------------------------------------------------------------------ versions and change reports

export interface TableVersion {
  id: string;
  table: string;
  version: number;
  parent_id: string | null;
  action: 'upload' | 'reupload' | 'write' | 'ddl' | 'undo' | 'baseline' | 'delete' | string;
  change_request_id: string | null;
  row_count: number | null;
  columns: TableColumn[] | null;
  is_dropped: boolean;
  snapshot_stored: boolean;
  pruned: boolean;
  quality_score: number | null;
  source: TableSource | null;
  created_at: string;
}

export interface SchemaDiff {
  added: { column: string; type: string }[];
  removed: { column: string; type: string }[];
  retyped: { column: string; from: string; to: string }[];
  renamed: { from: string; to: string; type: string; confidence: 'high' | 'medium'; score: number }[];
}

export interface Finding {
  kind: 'row_count' | 'new_duplicates' | 'null_rate_jump' | 'lost_uniqueness' | 'out_of_range' | string;
  severity: 'info' | 'warning';
  column?: string;
  [key: string]: unknown;
}

export type QueryCheckStatus = 'ok' | 'unchanged' | 'changed' | 'broken' | 'unknown';

export interface QueryCheck {
  source: 'saved' | 'recent';
  id: string;
  name: string | null;
  sql: string;
  status: QueryCheckStatus;
  error: string | null;
  fix: { sql: string; reason: string } | null;
  before: { rows: number; checksum: string } | { error: string } | null;
  after: { rows: number; checksum: string } | { error: string } | null;
}

export interface Recommendation {
  title: string;
  reason: string;
  action:
    | { type: 'inspect'; sql: string }
    | { type: 'sql_preview'; sql: string }
    | { type: 'fix_saved_query'; saved_query_id: string; sql: string }
    | null;
}

/** The body of a change report, shared by re-upload previews and version reports. */
export interface ChangeReportBody {
  table: string;
  row_count: { before: number | null; after: number | null };
  schema: SchemaDiff;
  findings: Finding[];
  quality: { before: number | null; after: number | null };
  summary: string;
  queries: QueryCheck[];
  recommendations: Recommendation[];
}

/** GET /api/versions/{id}/report */
export interface VersionReport extends ChangeReportBody {
  version: { id: string; table: string; version: number; action: string; parent_id: string | null; created_at: string };
  profile: Record<string, unknown> | null;
}

/** POST /api/datasources/{id}/reupload */
export interface ReuploadResponse {
  change_request: ChangeRequest;
  report: ChangeReportBody;
  confirmation: Confirmation;
}

// ------------------------------------------------------------------ saved queries

export interface SavedQuery {
  id: string;
  datasource_id: string | null;
  name: string;
  nl_question: string | null;
  sql: string;
  is_template: boolean;
  parameters: Record<string, unknown>[] | null;
  last_status: 'ok' | 'broken' | 'changed' | 'unknown' | null;
  last_checked_at: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface SavedQueryIn {
  name: string;
  sql: string;
  datasource_id?: string | null;
  nl_question?: string | null;
}

export type SavedQueryPatch = Partial<Pick<SavedQuery, 'name' | 'sql' | 'nl_question'>>;

// ------------------------------------------------------------------ practice

export interface Problem {
  id: string;
  title: string;
  prompt: string;
  schema: SchemaResponse;
  datasource_id?: string;
}

export interface AttemptResponse {
  passed: boolean;
  expected_shape: Record<string, string>;
  diff?: string;
}

/** GET /api/approvals: a change request with who asked, who decided and on which datasource. */
export interface ApprovalItem extends ChangeRequest {
  requester_email: string | null;
  approver_email: string | null;
  datasource_name: string | null;
}

/** GET /api/admin/users */
export interface AdminUser {
  id: string;
  email: string;
  role: Role;
  created_at: string;
  datasource_count: number;
}

/** GET /api/admin/users/{id}/tables: `protected_id` is set for protected columns. */
export interface AdminUserTable {
  table: string;
  columns: { name: string; type: string; protected_id: string | null }[];
}

/** An edit session: the datasource's tables are copied and changed there until commit or rollback. */
export interface WorkSession {
  id: string;
  datasource_id: string;
  status: 'active' | 'committing' | 'committed' | 'rolled_back' | 'expired';
  tables: string[];
  statements: number;
  /** The session ran DANGEROUS or DDL statements: its commit needs an approver. */
  risky: boolean;
  /** {table: {column: action}}; `*` when a table changed but no column did (e.g. an index). */
  columns_touched: Record<string, Record<string, string>>;
  commit_change_request_ids: string[];
  started_at: string;
  last_activity_at: string;
  ended_at: string | null;
  /** An active session rolls back by itself after this (idle). */
  expires_at: string | null;
}

/** POST /api/work-sessions/{id}/commit: one change per changed table (like a re-upload). */
export interface CommitResponse {
  session: WorkSession;
  changes: ReuploadResponse[];
}
