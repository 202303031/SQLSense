import { useAuthStore } from '../store/useAuthStore';
import { parseSSE, textChunks } from './sse';
import type {
  AdminHistoryFilters, AdminHistoryPage, AdminUser, AdminUserTable, ApprovalItem, AuthResponse, CommitResponse, ChangeRequest, ClassifyResult, Datasource, HistoryDiff, HistoryFilters, HistoryPage,
  LoginRequest, PreviewResponse, Problem, QueryRequest, QueryRun, QuerySSEEvent, ReadResult,
  RegisterRequest, ReuploadResponse, SavedQuery, SavedQueryIn, SavedQueryPatch, SchemaResponse,
  Role, TablePreview, TableVersion, UploadResult, User, VersionReport, WorkSession,
} from './types';

/** An HTTP error from the API, with the status kept so callers can tell 403/409/410/429 apart. */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }

  /** A message for people: the server's own detail, with a hint for the statuses that need one. */
  get userMessage(): string {
    switch (this.status) {
      case 410: return `${this.message} (no longer available)`;
      case 429: return 'Too many queries are running for your account. Wait for one to finish and try again.';
      default: return this.message;
    }
  }
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.userMessage;
  if (err instanceof Error) return err.message;
  return String(err);
}

async function toApiError(res: Response): Promise<ApiError> {
  if (res.status === 401 && useAuthStore.getState().token) {
    // The token expired or the user is gone: back to the sign-in screen.
    useAuthStore.getState().logout();
    return new ApiError(401, 'Your session has ended. Sign in again.');
  }
  const body = await res.json().catch(() => ({}));
  const detail = body?.detail;
  const message = typeof detail === 'string' ? detail
    : Array.isArray(detail) ? detail.map((d: { msg?: string }) => d.msg ?? String(d)).join('; ')
    : `Request failed with status ${res.status}`;
  return new ApiError(res.status, message);
}

/** One id per browser tab: the audit log groups a tab's actions by it (X-Session-Id). */
export function sessionId(): string {
  const key = 'sqlsense-session-id';
  let id = sessionStorage.getItem(key);
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem(key, id);
  }
  return id;
}

function headers(json = true): Record<string, string> {
  const h: Record<string, string> = { 'X-Session-Id': sessionId() };
  const token = useAuthStore.getState().token;
  if (token) h['Authorization'] = `Bearer ${token}`;
  if (json) h['Content-Type'] = 'application/json';
  return h;
}

async function request<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = init;
  const isForm = rest.body instanceof FormData;
  const res = await fetch(`/api${path}`, {
    ...rest,
    headers: { ...headers(!isForm), ...(rest.headers as Record<string, string> | undefined) },
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  });
  if (!res.ok) throw await toApiError(res);
  if (res.status === 204) return null as T;
  return res.json() as Promise<T>;
}

const get = <T>(path: string) => request<T>(path);

export type LogFormat = 'log' | 'csv';

async function blobOf(url: string): Promise<Blob> {
  const res = await fetch(url, { headers: headers(false) });
  if (!res.ok) throw await toApiError(res);
  return res.blob();
}
const post = <T>(path: string, json?: unknown) => request<T>(path, { method: 'POST', json: json ?? {} });

function qs(params: Record<string, string | number | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : '';
}

export const api = {
  auth: {
    register: (req: RegisterRequest) => post<AuthResponse>('/auth/register', req),
    login: (req: LoginRequest) => post<AuthResponse>('/auth/login', req),
    me: () => get<{ user: User }>('/auth/me'),
  },

  datasources: {
    list: () => get<Datasource[]>('/datasources'),
    upload: (file: File, name: string) => {
      const form = new FormData();
      form.append('file', file);
      form.append('name', name);
      return request<UploadResult>('/datasources/upload', { method: 'POST', body: form });
    },
    /** Stage new data for one table. Nothing changes until the returned change request is confirmed. */
    /** A PDF gives one of its tables: `sourceTable` (e.g. p3_1), or the one at the table's last position. */
    reupload: (id: string, file: File, table?: string, sourceTable?: string) => {
      const form = new FormData();
      form.append('file', file);
      if (table) form.append('table', table);
      if (sourceTable) form.append('source_table', sourceTable);
      return request<ReuploadResponse>(`/datasources/${id}/reupload`, { method: 'POST', body: form });
    },
    delete: (id: string) => request<void>(`/datasources/${id}`, { method: 'DELETE' }),
    schema: (id: string) => get<SchemaResponse>(`/datasources/${id}/schema`),
    preview: (id: string, table: string, limit = 100) =>
      get<TablePreview>(`/datasources/${id}/preview${qs({ table, limit })}`),
    versions: (id: string) => get<TableVersion[]>(`/datasources/${id}/versions`),
  },

  sql: {
    classify: (sql: string, datasourceId?: string) =>
      post<ClassifyResult>('/sql/classify', { sql, datasource_id: datasourceId }),
    run: (sql: string, datasourceId?: string) =>
      post<ReadResult>('/sql/run', { sql, datasource_id: datasourceId }),
    preview: (sql: string, datasourceId?: string) =>
      post<PreviewResponse>('/sql/preview', { sql, datasource_id: datasourceId }),
    confirm: (changeId: string, confirmPhrase?: string) =>
      post<ChangeRequest>(`/sql/changes/${changeId}/confirm`, { confirm: true, confirm_phrase: confirmPhrase ?? null }),
    reject: (changeId: string) => post<ChangeRequest>(`/sql/changes/${changeId}/reject`),
    undo: (changeId: string) => post<ChangeRequest>(`/sql/changes/${changeId}/undo`),
    change: (changeId: string) => get<ChangeRequest>(`/sql/changes/${changeId}`),
  },

  history: {
    list: (f: HistoryFilters = {}) => get<HistoryPage>(`/history${qs({ ...f })}`),
    diff: (entryId: string) => get<HistoryDiff>(`/history/${entryId}/diff`),
    /** The caller's own change log, oldest first: `log` (text) or `csv`. `kind: 'all'` adds reads and questions. */
    exportLog: (fmt: LogFormat, f: { datasource_id?: string; kind?: 'changes' | 'all' } = {}) =>
      blobOf(`/api/history/export.${fmt}${qs({ ...f })}`),
  },

  admin: {
    history: (f: AdminHistoryFilters = {}) => get<AdminHistoryPage>(`/admin/history${qs({ ...f })}`),
    /** The same rows as `history` with the same filters, unpaged, as a CSV file. */
    exportCsv: async (f: AdminHistoryFilters = {}): Promise<Blob> => {
      const { limit: _l, offset: _o, ...filters } = f;
      const res = await fetch(`/api/admin/history/export.csv${qs({ ...filters })}`, { headers: headers(false) });
      if (!res.ok) throw await toApiError(res);
      return res.blob();
    },
    users: () => get<AdminUser[]>('/admin/users'),
    setRole: (userId: string, role: Role) =>
      request<AdminUser>(`/admin/users/${userId}`, { method: 'PATCH', json: { role } }),
    tables: (userId: string) => get<AdminUserTable[]>(`/admin/users/${userId}/tables`),
    protect: (ownerUserId: string, table: string, column: string) =>
      post<{ id: string }>('/admin/protected-columns', { owner_user_id: ownerUserId, table, column }),
    unprotect: (id: string) => request<void>(`/admin/protected-columns/${id}`, { method: 'DELETE' }),
    /** Any user's change log, as `history.exportLog` gives it to them. */
    userLog: (userId: string, fmt: LogFormat) => blobOf(`/api/admin/users/${userId}/log.${fmt}`),
  },

  /** Edit sessions (working copies): start, look up, commit, roll back. */
  workSessions: {
    start: (datasourceId: string) => post<WorkSession>('/work-sessions', { datasource_id: datasourceId }),
    current: (datasourceId: string) => get<WorkSession | null>(`/work-sessions/current${qs({ datasource_id: datasourceId })}`),
    commit: (id: string) => post<CommitResponse>(`/work-sessions/${id}/commit`),
    rollback: (id: string) => post<WorkSession>(`/work-sessions/${id}/rollback`),
  },

  /** Changes waiting for an approver (approvers and admins), or the caller's own (`mine`). */
  approvals: {
    list: (scope: 'pending' | 'mine' = 'pending') => get<ApprovalItem[]>(`/approvals${qs({ scope })}`),
    count: () => get<{ pending: number }>('/approvals/count'),
    approve: (id: string, note?: string) => post<ApprovalItem>(`/approvals/${id}/approve`, { note: note || null }),
    reject: (id: string, note: string) => post<ApprovalItem>(`/approvals/${id}/reject`, { note }),
  },

  versions: {
    report: (versionId: string) => get<VersionReport>(`/versions/${versionId}/report`),
  },

  savedQueries: {
    list: (datasourceId?: string) => get<SavedQuery[]>(`/saved-queries${qs({ datasource_id: datasourceId })}`),
    create: (q: SavedQueryIn) => post<SavedQuery>('/saved-queries', q),
    update: (id: string, patch: SavedQueryPatch) => request<SavedQuery>(`/saved-queries/${id}`, { method: 'PATCH', json: patch }),
    delete: (id: string) => request<{ status: string }>(`/saved-queries/${id}`, { method: 'DELETE' }),
  },

  practice: {
    list: () => get<Problem[]>('/practice/problems'),
    get: (id: string) => get<Problem>(`/practice/problems/${id}`),
    attempt: (id: string, sql: string) => post(`/practice/problems/${id}/attempt`, { sql }),
  },

  query: {
    history: (datasourceId: string) => get<QueryRun[]>(`/query/history${qs({ datasource_id: datasourceId })}`),

    /** POST /api/query as a stream of step events. Aborting `signal` cancels the request. */
    runStream: async function* (req: QueryRequest, signal?: AbortSignal): AsyncGenerator<QuerySSEEvent> {
      const res = await fetch('/api/query', { method: 'POST', headers: headers(), body: JSON.stringify(req), signal });
      if (!res.ok) throw await toApiError(res);
      if (!res.body) throw new Error('No readable stream returned by the server');
      for await (const ev of parseSSE(textChunks(res.body))) yield ev as QuerySSEEvent;
    },
  },
};
