# SQLSense API Contract

> **This is the single source of truth for the API surface.**
> The frontend is built against this contract. The backend implements exactly this
> contract. Neither side may change the contract unilaterally — if a change is needed,
> update this file first, then both sides.

Every request except register/login carries `Authorization: Bearer <token>`. The frontend also
sends `X-Session-Id` (one UUID per browser tab); the audit log groups a session's actions by it.
Errors are `{detail}` with the HTTP status: 400 rejected or invalid SQL, 403 not allowed for
this user, 404 not found (also for other users' objects), 409 conflict or expired preview,
410 undo no longer possible, 413 file or PDF over a limit, 415 unsupported file type, 422 invalid
body, 429 too many concurrent queries for this user.
A 401 on any request but login means the token expired or is invalid: the frontend signs out
and clears its cached data.

## Endpoint summary

### Auth, datasources, NL queries, practice

| Method | Path | Request | Response |
|--------|------|---------|----------|
| POST | `/api/auth/register` | `{email, password}` (password ≥ 8 chars; 422 otherwise, 400 if the email is taken) | `{access_token, user}` |
| POST | `/api/auth/login` | `{email, password}` | `{access_token, user}` |
| GET | `/api/auth/me` | — | `{user}`; `user` is `{id, email, role}`, role `admin` or `user` |
| GET | `/api/datasources` | — | `Datasource[]` |
| POST | `/api/datasources/upload` | `multipart(file, name)` (`.csv` or `.pdf`) | `UploadResult` |
| POST | `/api/datasources/{id}/reupload` | `multipart(file, table?, source_table?)` (`.csv` or `.pdf`) | `ReuploadResponse` |
| DELETE | `/api/datasources/{id}` | — | `{status}` (drops its tables; their version history is kept and gets a dropped `delete` version) |
| GET | `/api/datasources/{id}/schema` | — | `{tables: TableSchema[]}` |
| GET | `/api/datasources/{id}/preview` | `?table=&limit=` | `{columns, rows}` |
| GET | `/api/datasources/{id}/versions` | — | `TableVersion[]` (by table, newest first) |
| POST | `/api/query` | `{datasource_id, question}` | SSE stream |
| GET | `/api/query/history` | `?datasource_id=` | `QueryRun[]` |
| GET | `/api/practice/problems` | — | `Problem[]` |
| GET | `/api/practice/problems/{id}` | — | `Problem (+ datasource_id)` |
| POST | `/api/practice/problems/{id}/attempt` | `{sql}` | `{passed, expected_shape, diff}` |

`reupload`: `table` is required when the datasource has more than one table. Nothing changes until
the returned change request is confirmed through `/api/sql/changes/{id}/confirm`. With a `.pdf`,
one of its tables replaces `table`: `source_table` (e.g. `p3_1`), or by default the table at the
position `table` last came from (its latest version's `source.table`). If the table last came
from a CSV, a PDF with exactly one table needs no `source_table`. A missing or ambiguous table is
a 400 that lists the tables found. `source_table` with a CSV is a 400. The change request's
`preview.source` becomes the new version's `source`; an undo restores the earlier version's.

`upload` of a `.csv` (≤ `ingest.max_file_size_mb`) creates one table named after `name`;
`report` is `null`. A `.pdf` (≤ `ingest.pdf.max_file_size_mb`) creates one datasource with
`source_kind: "pdf"`, a table per detected table, named `<name>_<source_table>` (e.g.
`report_p3_1`: the first table found on page 3; a table continued on the next page under the
same header is one table), and stores the text outside the tables in chunks for document answers.
`report` (`PdfUploadReport`) lists the tables, which pages gave text and which were OCR'd, and
what was skipped and why. Errors: 400 for a file that is not a PDF, is damaged, needs a password,
or has neither tables nor text (scanned pages without OCR say so); 413 for more than
`ingest.pdf.max_pages` pages or a PDF that takes longer or more memory than allowed; 415 for
other file types. A failing table fails the whole upload and nothing is kept.

### Direct SQL with the safety layer

| Method | Path | Request | Response |
|--------|------|---------|----------|
| POST | `/api/sql/classify` | `{sql, datasource_id?}` | `ClassifyResult` |
| POST | `/api/sql/run` | `{sql, datasource_id?}` | `ReadResult` (READ statements only) |
| POST | `/api/sql/preview` | `{sql, datasource_id?}` | `PreviewResponse` (dry run, creates a change request) |
| POST | `/api/sql/changes/{id}/confirm` | `{confirm: true, confirm_phrase?}` | `ChangeRequest` |
| POST | `/api/sql/changes/{id}/reject` | — | `ChangeRequest` |
| POST | `/api/sql/changes/{id}/undo` | — | `ChangeRequest` (410 if the before-image is gone) |
| GET | `/api/sql/changes/{id}` | — | `ChangeRequest` |

`confirmation` is `none` (reads), `confirm`, or `type_table_name`: the request must then send
`confirm_phrase` equal to the target table's name. A preview expires at `expires_at`.

`PreviewResponse.columns` lists the columns the change touches (`ColumnImpact`):
- `action`:
  - `update`, with the SET `expression`
  - `insert`
  - `delete` (every column of the deleted rows; also TRUNCATE)
  - `drop` (DROP TABLE, or ALTER … DROP COLUMN)
  - `add` (`new_type`)
  - `rename` (`new_name`)
  - `retype` (`new_type`)
  - `alter`
  - `merge`
- `rows_changed`: for an UPDATE without FROM, the rows whose value really changes; for
  whole-row statements, the rows affected.
- `nulls_added`: for an UPDATE, the non-NULL values that would become NULL.

For such an UPDATE, `sample_before` holds up to 10 matching rows, and `sample_after` gives
each updated column's new value for those rows, in the same order (`null` otherwise). The same
fields are in a change request's `preview`. Audit entries (`HistoryEntry.affected_columns`)
keep the columns and counts, but not expressions or samples.

### History, versions, change reports, saved queries

| Method | Path | Request | Response |
|--------|------|---------|----------|
| GET | `/api/history` | `?datasource_id=&action_type=&status=&statement_class=&table=&date_from=&date_to=&limit=&offset=` | `{total, items: HistoryEntry[]}` (own entries only) |
| GET | `/api/history/{id}/diff` | — | `HistoryDiff` |
| GET | `/api/history/export.log` / `export.csv` | same filters as `/api/history` (no paging) + `kind=changes` (default) or `all` | The caller's own change log as a file, oldest first (D39) |
| GET | `/api/admin/users/{id}/log.log` / `log.csv` | same | That user's change log (admins) |
| GET | `/api/admin/history` | same filters + `user_id=&email=` | `{total, items}` (admins) |
| GET | `/api/admin/history/export.csv` | same filters + `user_id=&email=` (no paging; at most 100,000 rows) | CSV (admins). Text starting with `= + - @`, tab or CR gets a leading `'` so spreadsheets do not run it as a formula |
| GET | `/api/versions/{id}/report` | — | `VersionReport` |
| GET | `/api/saved-queries` | `?datasource_id=` | `SavedQuery[]` |
| POST | `/api/saved-queries` | `{name, sql, datasource_id?, nl_question?, is_template?, parameters?}` | `SavedQuery` (201; read queries only) |
| GET | `/api/saved-queries/{id}` | — | `SavedQuery` |
| PATCH | `/api/saved-queries/{id}` | any of `{name, sql, nl_question, is_template, parameters}` | `SavedQuery` |
| DELETE | `/api/saved-queries/{id}` | — | `{status}` |

`SavedQuery.last_status` is `ok`, `changed`, `broken` or `unknown`, set when a change report on one
of its tables re-checks it.

### Access levels and approvals (D38)

`User.role` is `viewer`, `editor` (new accounts), `approver` or `admin` (from `ADMIN_EMAILS`).
- Viewers only run reads: writes, uploads and re-uploads get 403.
- A write's preview has `approval_required` and `approval_reasons`. It needs an approver when:
  - its class is in `approval.required_for` (DANGEROUS and DDL by default), or
  - it touches a column an admin protected (`TableColumn.protected`; a re-upload replaces every
    column, so any protected column counts).
- Admins' own changes never wait.
- When the requester confirms such a change, it is not run: its change request becomes
  `status: "pending_approval"`, `approval_status: "pending"`, and expires after
  `approval.ttl_hours`.
- An approver or admin other than the requester approves it. It then runs as the requester,
  after a fresh dry run shows the same rows and table sizes as the preview. Otherwise it becomes
  `stale` (409) and the requester must preview it again.
- Or an approver rejects it with a note. The requester can withdraw it with
  `/api/sql/changes/{id}/reject` (`approval_status: "withdrawn"`).
- `ChangeRequest` carries `approval_status` (`not_required`, `required`, `pending`,
  `approved`, `rejected`, `stale`, `expired`, `withdrawn`), `approval_reasons`,
  `approved_by` (also for rejections), `approved_at` and `approval_note`.

| Method | Path | Request | Response |
|--------|------|---------|----------|
| GET | `/api/approvals` | `?scope=pending` (approvers/admins; others 403) or `scope=mine` | `ApprovalItem[]` (`ChangeRequest` + `requester_email`, `approver_email`, `datasource_name`) |
| GET | `/api/approvals/count` | — | `{pending}` (0 for non-approvers) |
| GET | `/api/approvals/{id}` | — | `ApprovalItem` (requester or approver) |
| POST | `/api/approvals/{id}/approve` | `{note?}` | `ApprovalItem` (executed). 403 own request or not an approver, 409 not pending or stale, 410 expired |
| POST | `/api/approvals/{id}/reject` | `{note}` (required) | `ApprovalItem` (rejected) |
| GET | `/api/admin/users` | — | `AdminUser[]` (admins) |
| PATCH | `/api/admin/users/{id}` | `{role}` | `{id, email, role}`. 422 unknown role, 400 removing your own admin role |
| GET | `/api/admin/users/{id}/tables` | — | `AdminUserTable[]` (columns with `protected_id`) |
| POST | `/api/admin/protected-columns` | `{owner_user_id, table, column}` | 201 `{id, …}`. 404 unknown column, 409 already protected |
| DELETE | `/api/admin/protected-columns/{id}` | — | `{status}` |

Audit actions:
- Requester's log: `request_approval`, then `approve` or `reject_approval`.
- Approver's log: their `approve` or `reject_approval`.
- `execute` records `plan_json.approved_by`.
- Admins: `set_role`, `protect_column`, `unprotect_column`.

### Edit sessions (D40)

An edit session works on a copy of a datasource's tables. The originals change only when it is
committed.
- **Start:** `POST /api/work-sessions {datasource_id}` copies every table of the datasource.
  It is 409 if a session is already open or the tables have more than
  `safety.snapshot_max_rows` rows together, 403 for viewers, 404 for someone else's datasource.
- **While it is `active`:** every request that names that `datasource_id` uses the copies:
  - `/api/sql/run`, `/api/sql/preview`, `/api/query` (the agent) and
    `/api/datasources/{id}/preview` and `/schema`.
  - Previews carry `preview.work_session_id`, `approval_required: false`,
    `undo_available: false`, and a warning that only the copy changes. Confirming runs the
    statement on the copy (no version).
  - SQL without a `datasource_id` still runs on the originals.
  - Re-uploads of the datasource get 409.
- **Commit:** `POST /api/work-sessions/{id}/commit` returns
  `{session, changes: ReuploadResponse[]}`, one `replace_table` change request per table the
  session changed (`preview.commit_of_work_session`). Confirm each like a re-upload:
  - It needs an approver if the session ran DANGEROUS or DDL statements (`risky`), touched a
    protected column, or the change is breaking.
  - The new version's `source` is `{kind: "edit_session", session}`.
  - The session is `committing` until all of them run (then `committed`, copies dropped). If
    one is rejected, expires or goes stale, it becomes `active` again; tables already committed
    keep their new version.
  - Commit is 409 if a table changed outside the session since it started.
- **Rollback:** `POST /api/work-sessions/{id}/rollback` drops the copies (status
  `rolled_back`).
- **Idle expiry:** an active session unused for `work_session.idle_hours` rolls back by
  itself (`expired`).
- **Current session:** `GET /api/work-sessions/current?datasource_id=` returns the open
  `WorkSession` or `null`.
- **Audit actions:** `session_start`, `session_commit`, `session_rollback`. Statements in a
  session record `plan_json.work_session`.

### Change log files (D39)

A change log has one entry per audited action, oldest first, with UTC times.
- `kind=changes` keeps uploads, previews, confirmations and executions, rejections, undos,
  approval steps and admin changes; `all` adds reads and questions.
- `.csv` columns: `time_utc, action, status, statement_class, table, columns, rows, user,
  approver, note, question, sql, error, change_request_id, datasource_id`. `columns` reads like
  `salary: update 4 rows; rating: drop`. Cells starting with `= + - @`, tab or CR get a
  leading `'`.
- `.log` is plain text: a header line with the user and export time, then one line per entry
  (time, ACTION, status, class, `table=`, `rows=`, `approver=`), followed by indented
  `columns:`, `request:`, `sql:`, `note:` and `error:` lines.

## SSE stream steps

`POST /api/query` streams Server-Sent Events. Every event is `{step, status, payload?, ts}`.
Each step sends `status: "running"` (no payload) when it starts and `status: "completed"` with
its payload when it ends. `answer` and `error` are only sent as `completed`, and exactly one of
them ends the stream; a stream that ends with neither was cut off.

| Step | Payload |
|------|---------|
| `understand` | `{relevant_tables: string[], route: "sql" \| "document", passages: number}` |
| `generate` | `{sql: string}` |
| `validate` | `{ok: boolean, reason?: string}` |
| `execute` | `{row_count: number, duration_ms: number, db_error?: string}` |
| `repair` | `{attempt: number, db_error: string, new_sql: string}` |
| `answer_document` | (only `running`; its result is the `answer` event) |
| `answer` | `{columns, rows, sql, truncated, truncated_reason, explanation, total_ms, tokens, model_used, kind, sources}` |
| `error` | `{message, stage, status_code?}` (`stage: "busy"`, `status_code: 429` when too many queries run) |

`truncated_reason` is `row_limit`, `max_result_bytes` or `max_cell_chars`.

A datasource made from a PDF also has text. `understand` compares the question's nearest table
with its nearest text passage (`agent.document_route_margin`); `route: "document"` (or a
datasource without tables) skips `generate`…`execute` and runs `answer_document`. Its `answer`
has `kind: "document"`, empty `sql`, `columns` and `rows`, an `explanation` that cites pages as
`[p. N]`, and `sources: [{page, text, ocr}]`, the passages it drew on. Without an LLM the
explanation says so and the sources are the answer. SQL answers have `kind: "sql"`, `sources: []`.

## Type definitions

Full TypeScript types are defined in `frontend/src/api/types.ts`.
