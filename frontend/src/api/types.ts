export interface User {
  id: string;
  email: string;
}

export interface AuthResponse {
  access_token: string;
  user: User;
}

export interface RegisterRequest {
  email: string;
  password?: string;
}

export interface LoginRequest {
  email: string;
  password?: string;
}

export interface Datasource {
  id: string;
  name: string;
  table_count: number;
  row_count: number;
}

export interface TableColumn {
  name: string;
  type: string;
}

export interface TableSchema {
  name: string;
  columns: TableColumn[];
}

export interface SchemaResponse {
  tables: TableSchema[];
}

export interface PreviewResponse {
  columns: string[];
  rows: any[][];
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

// SSE Events
export interface SSEEventUnderstand {
  step: 'understand';
  status: string;
  payload: { relevant_tables: string[] };
  ts: string;
}

export interface SSEEventGenerate {
  step: 'generate';
  status: string;
  payload: { sql: string };
  ts: string;
}

export interface SSEEventValidate {
  step: 'validate';
  status: string;
  payload: { ok: boolean; reason?: string };
  ts: string;
}

export interface SSEEventExecute {
  step: 'execute';
  status: string;
  payload: { row_count: number; duration_ms: number };
  ts: string;
}

export interface SSEEventRepair {
  step: 'repair';
  status: string;
  payload: { attempt: number; db_error: string; new_sql: string };
  ts: string;
}

export interface SSEEventAnswer {
  step: 'answer';
  status: string;
  payload: { 
    columns: string[];
    rows: any[][];
    sql: string;
    explanation: string;
    total_ms: number;
    tokens: Record<string, number>;
    cost_usd: number;
  };
  ts: string;
}

export interface SSEEventError {
  step: 'error';
  status: string;
  payload: { message: string; stage: string };
  ts: string;
}

export type QuerySSEEvent = 
  | SSEEventUnderstand 
  | SSEEventGenerate 
  | SSEEventValidate 
  | SSEEventExecute 
  | SSEEventRepair 
  | SSEEventAnswer 
  | SSEEventError;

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
