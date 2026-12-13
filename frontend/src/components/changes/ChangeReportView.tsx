import { useState } from 'react';
import type { ChangeReportBody, Finding, QueryCheck, Recommendation } from '../../api/types';
import { api, errorMessage } from '../../api/client';
import { queryClient } from '../../lib/queryClient';
import { num, pct } from '../../lib/format';
import { AlertTriangle, ArrowRight, CheckCircle2, Info } from 'lucide-react';

interface Props {
  report: ChangeReportBody;
  /** Run SQL from a recommendation as a new SQL cell (reads run, writes are previewed). */
  onRunSql?: (sql: string) => void;
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-mono font-semibold uppercase tracking-wider text-primary-muted">{title}</h3>
      {children}
    </section>
  );
}

function findingText(f: Finding): string {
  const a = f as Record<string, unknown>;
  switch (f.kind) {
    case 'row_count': return `Rows: ${num(a.before)} → ${num(a.after)}${a.pct !== null && a.pct !== undefined ? ` (${(a.pct as number) > 0 ? '+' : ''}${a.pct}%)` : ''}`;
    case 'new_duplicates': return `Duplicate rows: ${num(a.before)} → ${num(a.after)}`;
    case 'null_rate_jump': return `Missing values in '${f.column}': ${pct(a.before as number)} → ${pct(a.after as number)}`;
    case 'lost_uniqueness': return `'${f.column}' is no longer unique (${num(a.distinct)} distinct in ${num(a.rows)} rows)`;
    case 'out_of_range': {
      const b = a.before as { min: unknown; max: unknown }, n = a.after as { min: unknown; max: unknown };
      return `'${f.column}' range ${num(b.min)}–${num(b.max)} → ${num(n.min)}–${num(n.max)}`;
    }
    default: return f.kind;
  }
}

const QUERY_STATUS: Record<string, { label: string; cls: string }> = {
  ok: { label: 'still runs', cls: 'text-accent-cyan' },
  unchanged: { label: 'same results', cls: 'text-accent-cyan' },
  changed: { label: 'results changed', cls: 'text-semantic-amber' },
  broken: { label: 'broken', cls: 'text-semantic-error' },
  unknown: { label: 'not checked', cls: 'text-primary-muted' },
};

function QueryRow({ q }: { q: QueryCheck }) {
  const [applied, setApplied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const s = QUERY_STATUS[q.status] ?? QUERY_STATUS.unknown;
  const before = q.before && 'rows' in q.before ? q.before.rows : null;
  const after = q.after && 'rows' in q.after ? q.after.rows : null;

  const applyFix = async () => {
    setError(null);
    try {
      await api.savedQueries.update(q.id, { sql: q.fix!.sql });
      setApplied(true);
      void queryClient.invalidateQueries({ queryKey: ['saved'] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <li className="bg-slate-ground border border-slate-hairline rounded-lg p-3 space-y-2">
      <div className="flex items-center gap-2 text-sm">
        <span className="text-[10px] font-mono uppercase text-primary-muted border border-slate-hairline rounded px-1">{q.source}</span>
        <span className="text-white truncate flex-1">{q.name ?? 'Untitled query'}</span>
        <span className={`text-xs font-mono ${s.cls}`}>{s.label}</span>
      </div>
      <pre className="text-xs font-mono text-primary-muted whitespace-pre-wrap">{q.sql}</pre>
      {before !== null && after !== null && before !== after && (
        <p className="text-xs text-primary-muted">Rows returned: {before} → {after}</p>
      )}
      {q.error && <p className="text-xs text-semantic-error">{q.error}</p>}
      {q.fix && (
        <div className="space-y-1">
          <p className="text-xs text-primary">Suggested fix ({q.fix.reason}):</p>
          <pre className="text-xs font-mono text-accent-cyan whitespace-pre-wrap">{q.fix.sql}</pre>
          {q.source === 'saved' && (applied
            ? <span className="text-xs text-accent-cyan">Fix applied to the saved query.</span>
            : <button onClick={applyFix} className="text-xs font-medium text-accent-cyan hover:text-white">Apply fix</button>)}
          {error && <p className="text-xs text-semantic-error">{error}</p>}
        </div>
      )}
    </li>
  );
}

function RecommendationRow({ r, onRunSql }: { r: Recommendation; onRunSql?: (sql: string) => void }) {
  const a = r.action;
  return (
    <li className="flex items-start gap-3 text-sm">
      <ArrowRight className="w-4 h-4 mt-0.5 text-primary-muted shrink-0" />
      <div className="flex-1 space-y-1">
        <div className="text-white">{r.title}</div>
        <div className="text-xs text-primary-muted">{r.reason}</div>
        {a && 'sql' in a && <pre className="text-xs font-mono text-primary-muted whitespace-pre-wrap">{a.sql}</pre>}
      </div>
      {a && onRunSql && a.type !== 'fix_saved_query' && (
        <button onClick={() => onRunSql(a.sql)} className="text-xs font-medium text-accent-cyan hover:text-white shrink-0">
          {a.type === 'sql_preview' ? 'Preview' : 'Run'}
        </button>
      )}
    </li>
  );
}

/** What changed between two versions of a table, and what it means for the user's queries. */
export default function ChangeReportView({ report, onRunSql }: Props) {
  const sd = report.schema;
  const schemaChanged = sd.added.length + sd.removed.length + sd.retyped.length + sd.renamed.length > 0;
  const q = report.quality;
  const affected = report.queries.filter((x) => x.status !== 'unchanged' && x.status !== 'ok');

  return (
    <div className="space-y-6">
      <p className="text-sm text-white leading-relaxed">{report.summary}</p>

      <div className="grid grid-cols-2 gap-3">
        <div className="bg-slate-ground border border-slate-hairline rounded-lg p-3">
          <div className="text-xs text-primary-muted">Rows</div>
          <div className="font-mono text-white">{num(report.row_count.before)} → {num(report.row_count.after)}</div>
        </div>
        <div className="bg-slate-ground border border-slate-hairline rounded-lg p-3">
          <div className="text-xs text-primary-muted">Data quality score</div>
          <div className="font-mono text-white">{num(q.before)} → {num(q.after)}</div>
        </div>
      </div>

      {schemaChanged && (
        <Section title="Columns">
          <ul className="text-sm space-y-1 font-mono">
            {sd.renamed.map((r) => (
              <li key={`r-${r.from}`} className="text-semantic-amber">
                ~ {r.from} → {r.to} <span className="text-primary-muted">(probably renamed, {r.confidence} confidence)</span>
              </li>
            ))}
            {sd.added.map((c) => <li key={`a-${c.column}`} className="text-accent-cyan">+ {c.column} <span className="text-primary-muted">{c.type}</span></li>)}
            {sd.removed.map((c) => <li key={`d-${c.column}`} className="text-semantic-error">− {c.column} <span className="text-primary-muted">{c.type}</span></li>)}
            {sd.retyped.map((c) => <li key={`t-${c.column}`} className="text-semantic-amber">± {c.column} <span className="text-primary-muted">{c.from} → {c.to}</span></li>)}
          </ul>
        </Section>
      )}

      {report.findings.length > 0 && (
        <Section title="Data">
          <ul className="space-y-1">
            {report.findings.map((f, i) => (
              <li key={i} className={`flex items-start gap-2 text-sm ${f.severity === 'warning' ? 'text-semantic-amber' : 'text-primary'}`}>
                {f.severity === 'warning' ? <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" /> : <Info className="w-4 h-4 mt-0.5 shrink-0" />}
                {findingText(f)}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {report.queries.length > 0 && (
        <Section title={`Your queries on ${report.table}`}>
          {affected.length === 0 && (
            <p className="flex items-center gap-2 text-sm text-primary">
              <CheckCircle2 className="w-4 h-4 text-accent-cyan" />
              All {report.queries.length} still run with the same results.
            </p>
          )}
          <ul className="space-y-2">{affected.map((x) => <QueryRow key={`${x.source}-${x.id}`} q={x} />)}</ul>
        </Section>
      )}

      {report.recommendations.length > 0 && (
        <Section title="Recommendations">
          <ul className="space-y-3">{report.recommendations.map((r, i) => <RecommendationRow key={i} r={r} onRunSql={onRunSql} />)}</ul>
        </Section>
      )}

      {!schemaChanged && report.findings.length === 0 && report.queries.length === 0 && (
        <p className="flex items-center gap-2 text-sm text-primary-muted"><Info className="w-4 h-4" />Nothing else to report.</p>
      )}
    </div>
  );
}
