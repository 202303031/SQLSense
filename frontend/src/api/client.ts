import { useAuthStore } from '../store/useAuthStore';
import type { 
  AuthResponse, Datasource, LoginRequest, PreviewResponse, Problem, 
  QueryRequest, QueryRun, QuerySSEEvent, RegisterRequest, SchemaResponse 
} from './types';

function getHeaders(isFormData = false): HeadersInit {
  const token = useAuthStore.getState().token;
  const headers: Record<string, string> = {};
  if (token) headers['Authorization'] = `Bearer ${token}`;
  if (!isFormData) headers['Content-Type'] = 'application/json';
  return headers;
}

async function fetchApi(path: string, options: RequestInit = {}) {
  const res = await fetch(`/api${path}`, options);
  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    throw new Error(error.detail || `Request failed with status ${res.status}`);
  }
  if (res.status === 204) return null;
  return res.json();
}

export const api = {
  auth: {
    register: (req: RegisterRequest): Promise<AuthResponse> => 
      fetchApi('/auth/register', { method: 'POST', body: JSON.stringify(req), headers: getHeaders() }),
    login: (req: LoginRequest): Promise<AuthResponse> => 
      fetchApi('/auth/login', { method: 'POST', body: JSON.stringify(req), headers: getHeaders() }),
    me: (): Promise<{ user: { id: string, email: string } }> => 
      fetchApi('/auth/me', { headers: getHeaders() })
  },
  
  datasources: {
    list: (): Promise<Datasource[]> => fetchApi('/datasources', { headers: getHeaders() }),
    upload: async (file: File, name: string): Promise<Datasource> => {
      const formData = new FormData();
      formData.append('file', file);
      formData.append('name', name);
      return fetchApi('/datasources/upload', { method: 'POST', body: formData, headers: getHeaders(true) });
    },
    delete: (id: string): Promise<void> => fetchApi(`/datasources/${id}`, { method: 'DELETE', headers: getHeaders() }),
    schema: (id: string): Promise<SchemaResponse> => fetchApi(`/datasources/${id}/schema`, { headers: getHeaders() }),
    preview: (id: string, table: string, limit: number = 100): Promise<PreviewResponse> => 
      fetchApi(`/datasources/${id}/preview?table=${encodeURIComponent(table)}&limit=${limit}`, { headers: getHeaders() })
  },
  
  practice: {
    list: (): Promise<Problem[]> => fetchApi('/practice/problems', { headers: getHeaders() }),
    get: (id: string): Promise<Problem> => fetchApi(`/practice/problems/${id}`, { headers: getHeaders() }),
    attempt: (id: string, sql: string) => 
      fetchApi(`/practice/problems/${id}/attempt`, { method: 'POST', body: JSON.stringify({ sql }), headers: getHeaders() })
  },
  
  query: {
    history: (datasourceId: string): Promise<QueryRun[]> => 
      fetchApi(`/query/history?datasource_id=${datasourceId}`, { headers: getHeaders() }),
      
    runStream: async function* (req: QueryRequest): AsyncGenerator<QuerySSEEvent> {
      const res = await fetch('/api/query', {
        method: 'POST',
        headers: getHeaders(),
        body: JSON.stringify(req)
      });
      
      if (!res.ok) {
        const error = await res.json().catch(() => ({}));
        throw new Error(error.detail || `Query request failed with status ${res.status}`);
      }
      
      const reader = res.body?.getReader();
      if (!reader) throw new Error('No readable stream returned by the server');
      
      const decoder = new TextDecoder();
      let buffer = '';
      
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        
        // Keep the last incomplete line in the buffer
        buffer = lines.pop() || '';
        
        let currentEventData = '';
        for (const line of lines) {
          if (line.startsWith('data: ')) {
            currentEventData = line.substring(6);
          } else if (line === '') {
            if (currentEventData) {
              yield JSON.parse(currentEventData) as QuerySSEEvent;
              currentEventData = '';
            }
          }
        }
      }
      
      // Flush any remaining data in the buffer
      if (buffer && buffer.startsWith('data: ')) {
         yield JSON.parse(buffer.substring(6)) as QuerySSEEvent;
      }
    }
  }
};
