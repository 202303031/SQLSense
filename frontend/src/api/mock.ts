import type { 
  AuthResponse, 
  Datasource, 
  LoginRequest, 
  PreviewResponse, 
  Problem, 
  QueryRequest, 
  QueryRun, 
  QuerySSEEvent, 
  RegisterRequest, 
  SchemaResponse 
} from './types';

// Mock delays
const delay = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

const MOCK_USER = {
  id: 'usr_123',
  email: 'test@sqlsense.local',
};

const MOCK_DATASOURCES: Datasource[] = [
  { id: 'ds_1', name: 'Employees Database', table_count: 6, row_count: 300042 },
  { id: 'ds_2', name: 'App Production Logs', table_count: 2, row_count: 1540300 },
];

const MOCK_SCHEMA: SchemaResponse = {
  tables: [
    {
      name: 'employees',
      columns: [
        { name: 'emp_no', type: 'integer' },
        { name: 'birth_date', type: 'date' },
        { name: 'first_name', type: 'varchar' },
        { name: 'last_name', type: 'varchar' },
        { name: 'gender', type: 'varchar' },
        { name: 'hire_date', type: 'date' },
      ],
    },
    {
      name: 'salaries',
      columns: [
        { name: 'emp_no', type: 'integer' },
        { name: 'salary', type: 'integer' },
        { name: 'from_date', type: 'date' },
        { name: 'to_date', type: 'date' },
      ],
    },
  ],
};

const MOCK_PROBLEMS: Problem[] = [
  {
    id: 'prob_1',
    title: 'Top Earners',
    prompt: 'Find the top 10 highest paid employees currently working at the company, including their first and last names.',
    schema: MOCK_SCHEMA,
    datasource_id: 'ds_1'
  }
];

export const mockApi = {
  auth: {
    register: async (_req: RegisterRequest): Promise<AuthResponse> => {
      await delay(800);
      return { access_token: 'mock_jwt_token', user: MOCK_USER };
    },
    login: async (_req: LoginRequest): Promise<AuthResponse> => {
      await delay(800);
      return { access_token: 'mock_jwt_token', user: MOCK_USER };
    },
    me: async (): Promise<{ user: typeof MOCK_USER }> => {
      await delay(300);
      return { user: MOCK_USER };
    }
  },

  datasources: {
    list: async (): Promise<Datasource[]> => {
      await delay(500);
      return MOCK_DATASOURCES;
    },
    upload: async (_file: File, name: string): Promise<Datasource> => {
      await delay(2000); // simulate upload
      return { id: `ds_${Date.now()}`, name, table_count: 1, row_count: 1234 };
    },
    delete: async (_id: string): Promise<void> => {
      await delay(500);
    },
    schema: async (_id: string): Promise<SchemaResponse> => {
      await delay(400);
      return MOCK_SCHEMA;
    },
    preview: async (_id: string, _table: string, _limit: number = 100): Promise<PreviewResponse> => {
      await delay(600);
      return {
        columns: ['emp_no', 'first_name', 'last_name'],
        rows: [
          [10001, 'Georgi', 'Facello'],
          [10002, 'Bezalel', 'Simmel'],
          [10003, 'Parto', 'Bamford'],
        ]
      };
    }
  },

  practice: {
    list: async (): Promise<Problem[]> => {
      await delay(400);
      return MOCK_PROBLEMS;
    },
    get: async (_id: string): Promise<Problem> => {
      await delay(300);
      return MOCK_PROBLEMS[0];
    },
    attempt: async (_id: string, sql: string) => {
      await delay(1200);
      if (sql.toLowerCase().includes('select')) {
        return { passed: true, expected_shape: { columns: ['first_name', 'last_name', 'salary'] } };
      }
      return { passed: false, expected_shape: { columns: ['first_name', 'last_name', 'salary'] }, diff: 'Result set has 1 column, expected 3' };
    }
  },

  query: {
    history: async (_datasourceId: string): Promise<QueryRun[]> => {
      await delay(600);
      return []; // start empty
    },

    // Mock SSE Stream as an Async Generator
    runStream: async function* (_req: QueryRequest): AsyncGenerator<QuerySSEEvent> {
      // 1. Understand
      await delay(800);
      yield { step: 'understand', status: 'done', payload: { relevant_tables: ['employees', 'salaries'] }, ts: new Date().toISOString() };

      // 2. Generate
      await delay(1200);
      const initialSql = `SELECT e.first_name, e.last_name, s.salary 
FROM employees e 
JOIN salaries s ON e.emp_no = s.emp_no 
ORDER BY s.salary DESC`;
      yield { step: 'generate', status: 'done', payload: { sql: initialSql }, ts: new Date().toISOString() };

      // 3. Validate
      await delay(500);
      
      // Let's force a repair step randomly, or always for demonstration?
      // The prompt requests "including one repair step" so we'll always simulate a repair.
      yield { step: 'validate', status: 'error', payload: { ok: false, reason: 'Missing LIMIT clause (injected automatically, but letting repair handle it for demo)' }, ts: new Date().toISOString() };

      // 4. Repair
      await delay(1500);
      const repairedSql = initialSql + '\nLIMIT 10;';
      yield { step: 'repair', status: 'done', payload: { attempt: 1, db_error: 'Missing LIMIT clause', new_sql: repairedSql }, ts: new Date().toISOString() };

      // 5. Validate (again, implied success before execute)
      // LangGraph routes back to generate technically if we look at the graph, but repair generates new sql directly in some cases.
      // We will skip yielding validate again to keep the mock simple, or yield it?
      // "R -->|attempts < 3| G" - so it actually generates then validates.
      yield { step: 'generate', status: 'done', payload: { sql: repairedSql }, ts: new Date().toISOString() };
      await delay(400);
      yield { step: 'validate', status: 'done', payload: { ok: true }, ts: new Date().toISOString() };

      // 6. Execute
      await delay(800);
      yield { step: 'execute', status: 'done', payload: { row_count: 10, duration_ms: 142 }, ts: new Date().toISOString() };

      // 7. Answer
      await delay(1000);
      yield { 
        step: 'answer', 
        status: 'done', 
        payload: {
          columns: ['first_name', 'last_name', 'salary'],
          rows: [
            ['Tokuyasu', 'Pesch', 158220],
            ['Honesty', 'Mukaidono', 156286],
            ['Xiahua', 'Rabuge', 155709]
          ],
          sql: repairedSql,
          explanation: 'Joined the employees and salaries tables, ordered by salary descending, and limited to the top 10 results.',
          total_ms: 5400,
          tokens: { prompt: 1420, completion: 45 },
          cost_usd: 0.002
        },
        ts: new Date().toISOString() 
      };
    }
  }
};
