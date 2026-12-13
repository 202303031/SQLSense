/**
 * Read the start of a CSV in the browser to show the columns an upload will create.
 *
 * Mirrors the server (backend/ingest/csv_loader.py): pandas reads the file and to_sql picks the
 * column types, so integers become bigint (or double precision when a value is missing), other
 * numbers double precision, True/False columns boolean, and everything else, dates included,
 * text. Names are cleaned the same way (lowercase, [a-z0-9_], duplicates numbered). The server
 * looks at more rows than this preview, so a type can still differ; the upload decides.
 */

export type ColumnType = 'bigint' | 'double precision' | 'boolean' | 'text';

export interface PreviewColumn {
  name: string;      // as the table will have it
  header: string;    // as in the file
  type: ColumnType;
}

export interface CsvPreview {
  columns: PreviewColumn[];
  rowsRead: number;
  /** Only part of the file was read. */
  partial: boolean;
}

/** RFC 4180 records: quoted fields, doubled quotes, commas and newlines inside quotes, CRLF. */
export function parseCsv(text: string, maxRecords = Infinity): string[][] {
  const records: string[][] = [];
  let field = '';
  let record: string[] = [];
  let quoted = false;
  let i = 0;
  if (text.charCodeAt(0) === 0xfeff) i = 1; // BOM
  for (; i < text.length && records.length < maxRecords; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { field += '"'; i++; }
      else if (c === '"') quoted = false;
      else field += c;
    } else if (c === '"' && field === '') quoted = true;
    else if (c === ',') { record.push(field); field = ''; }
    else if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i++;
      record.push(field);
      records.push(record);
      record = [];
      field = '';
    } else field += c;
  }
  if ((field !== '' || record.length > 0) && records.length < maxRecords) {
    record.push(field);
    records.push(record);
  }
  return records.filter((r) => !(r.length === 1 && r[0] === '')); // pandas skips blank lines
}

/** backend/ingest/csv_loader.py clean_identifier */
export function cleanIdentifier(raw: string, fallback = 'col'): string {
  let name = raw.trim().toLowerCase().replace(/[^a-z0-9_]/g, '_').replace(/_+/g, '_').replace(/^_+|_+$/g, '');
  if (!name) name = fallback;
  if (/^[0-9]/.test(name)) name = `${fallback}_${name}`;
  return name.slice(0, 63);
}

/** pandas names blank headers "Unnamed: i" and repeats "a", "a.1", ...; then the server's dedupe_columns. */
export function columnNames(headers: string[]): string[] {
  const pandasSeen = new Map<string, number>();
  const pandasNames = headers.map((h, i) => {
    const base = h.trim() === '' ? `Unnamed: ${i}` : h;
    const n = pandasSeen.get(base) ?? 0;
    pandasSeen.set(base, n + 1);
    return n === 0 ? base : `${base}.${n}`;
  });
  const seen = new Map<string, number>();
  return pandasNames.map((h) => {
    const base = cleanIdentifier(h);
    const n = seen.get(base) ?? 0;
    seen.set(base, n + 1);
    return n === 0 ? base : `${base}_${n + 1}`.slice(0, 63);
  });
}

const INT = /^[+-]?\d+$/;
const FLOAT = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$|^[+-]?(inf|infinity)$/i;
const BOOL = new Set(['True', 'TRUE', 'true', 'False', 'FALSE', 'false']);
const NA = new Set(['', 'NA', 'N/A', 'NaN', 'nan', 'null', 'NULL', 'None', '#N/A', 'n/a', '<NA>', '-NaN', '-nan']);

export function inferType(values: string[]): ColumnType {
  const present = values.filter((v) => !NA.has(v.trim()));
  const missing = present.length < values.length;
  if (present.length === 0) return 'double precision'; // pandas: an all-empty column is float
  if (present.every((v) => INT.test(v.trim()))) return missing ? 'double precision' : 'bigint';
  if (present.every((v) => FLOAT.test(v.trim()))) return 'double precision';
  if (!missing && present.every((v) => BOOL.has(v.trim()))) return 'boolean';
  return 'text';
}

export function previewCsv(text: string, partial: boolean, maxRows = 200): CsvPreview {
  // A cut-off read may end mid-record: drop the last one.
  const records = parseCsv(text, maxRows + 2);
  if (partial && records.length > 1) records.pop();
  const [header, ...rows] = records.slice(0, maxRows + 1);
  if (!header) return { columns: [], rowsRead: 0, partial };
  const names = columnNames(header);
  return {
    columns: header.map((h, i) => ({ name: names[i], header: h, type: inferType(rows.map((r) => r[i] ?? '')) })),
    rowsRead: rows.length,
    partial,
  };
}

/** Read up to `bytes` of the file and preview it. */
export async function previewFile(file: Blob, bytes = 256 * 1024, maxRows = 200): Promise<CsvPreview> {
  const partial = file.size > bytes;
  return previewCsv(await file.slice(0, bytes).text(), partial, maxRows);
}
