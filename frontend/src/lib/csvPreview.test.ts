import { describe, expect, it } from 'vitest';
import { cleanIdentifier, inferType, parseCsv, previewCsv, previewFile } from './csvPreview';

// Expected names and types come from the server's own reading of this file
// (pandas.read_csv + dedupe_columns + to_sql's type mapping).
const CSV = '﻿ID,Full Name,salary,bonus,active,joined,,ID,notes,flag2\r\n'
  + '1,"Ann, A.",100,1.5,True,2024-01-02,x,9,"line1\nline2",true\r\n'
  + '2,Bob,200,,False,2024-02-03,y,8,"say ""hi""",false\r\n'
  + '3,Cy,300,2,True,2024-03-04,z,7,,\r\n';

describe('csvPreview', () => {
  it('matches the names and types the server gives the same file', () => {
    const p = previewCsv(CSV, false);
    expect(p.columns.map((c) => [c.name, c.type])).toEqual([
      ['id', 'bigint'], ['full_name', 'text'], ['salary', 'bigint'], ['bonus', 'double precision'],
      ['active', 'boolean'], ['joined', 'text'], ['unnamed_6', 'text'], ['id_1', 'bigint'], ['notes', 'text'],
      ['flag2', 'text'],
    ]);
    expect(p.columns[1].header).toBe('Full Name');
    expect(p.rowsRead).toBe(3);
  });

  it('parses quotes, doubled quotes and newlines inside fields', () => {
    const rows = parseCsv(CSV);
    expect(rows[1][1]).toBe('Ann, A.');
    expect(rows[1][8]).toBe('line1\nline2');
    expect(rows[2][8]).toBe('say "hi"');
    expect(rows).toHaveLength(4);
  });

  it('infers like pandas: a missing value turns integers into floats and booleans into text', () => {
    expect(inferType(['1', '2'])).toBe('bigint');
    expect(inferType(['1', ''])).toBe('double precision');
    expect(inferType(['1', '2.5e3', '-.5'])).toBe('double precision');
    expect(inferType(['true', 'False'])).toBe('boolean');
    expect(inferType(['true', ''])).toBe('text');
    expect(inferType(['yes', 'no'])).toBe('text');
    expect(inferType(['', ''])).toBe('double precision');
  });

  it('cleans names like the server', () => {
    expect(cleanIdentifier('  Total ($) ')).toBe('total');
    expect(cleanIdentifier('2024 sales')).toBe('col_2024_sales');
    expect(cleanIdentifier('***')).toBe('col');
  });

  it('drops the record a partial read cut in half', async () => {
    const body = 'a,b\n' + Array.from({ length: 50 }, (_, i) => `${i},${'x'.repeat(10)}`).join('\n');
    const p = await previewFile(new Blob([body]), 100);
    expect(p.partial).toBe(true);
    expect(p.columns.map((c) => c.type)).toEqual(['bigint', 'text']);
    expect(p.rowsRead).toBeGreaterThan(0);
    expect(p.rowsRead).toBeLessThan(50);
  });
});
