# SQLSense API Contract

> **This is the single source of truth for the API surface.**
> The frontend is built against this contract. The backend implements exactly this
> contract. Neither side may change the contract unilaterally — if a change is needed,
> update this file first, then both sides.

_To be fully defined in Phase 1._

## Endpoint summary

| Method | Path | Request | Response |
|--------|------|---------|----------|
| POST | `/api/auth/register` | `{email, password}` | `{access_token, user}` |
| POST | `/api/auth/login` | `{email, password}` | `{access_token, user}` |
| GET | `/api/auth/me` | — | `{user}` |
| GET | `/api/datasources` | — | `Datasource[]` |
| POST | `/api/datasources/upload` | `multipart(file, name)` | `Datasource` |
| DELETE | `/api/datasources/{id}` | — | `204` |
| GET | `/api/datasources/{id}/schema` | — | `{tables: TableSchema[]}` |
| GET | `/api/datasources/{id}/preview` | `?table=&limit=` | `{columns, rows}` |
| POST | `/api/query` | `{datasource_id, question}` | SSE stream |
| GET | `/api/query/history` | `?datasource_id=` | `QueryRun[]` |
| GET | `/api/practice/problems` | — | `Problem[]` |
| GET | `/api/practice/problems/{id}` | — | `Problem` |
| POST | `/api/practice/problems/{id}/attempt` | `{sql}` | `{passed, expected_shape, diff}` |

## SSE stream steps

`POST /api/query` streams Server-Sent Events. Every event is
`{step, status, payload, ts}` where `step` is one of:

| Step | Payload |
|------|---------|
| `understand` | `{relevant_tables: string[]}` |
| `generate` | `{sql: string}` |
| `validate` | `{ok: boolean, reason?: string}` |
| `execute` | `{row_count: number, duration_ms: number}` |
| `repair` | `{attempt: number, db_error: string, new_sql: string}` |
| `answer` | `{columns, rows, sql, explanation, total_ms, tokens, cost_usd}` |
| `error` | `{message, stage}` |

## Type definitions

_Full TypeScript types to be defined in `frontend/src/api/types.ts` in Phase 1._
