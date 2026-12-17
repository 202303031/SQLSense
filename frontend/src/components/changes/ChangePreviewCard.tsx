import type { PreviewResponse } from '../../api/types';
import ResultTable from '../notebook/ResultTable';
import ClassBadge from './ClassBadge';
import { ColumnImpactList, SampleDiff } from './ColumnImpact';
import { AlertTriangle, RotateCcw, ShieldCheck } from 'lucide-react';

/** What a previewed change would do, from its dry run. */
export default function ChangePreviewCard({ preview }: { preview: PreviewResponse }) {
  const table = preview.target_tables[0];
  const total = table !== undefined ? preview.table_rows[table] : undefined;
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2 flex-wrap text-sm text-primary">
        <ClassBadge value={preview.statement_class} />
        <span className="font-mono text-primary-muted">{preview.kind.replace(/_/g, ' ')}</span>
        {preview.target_tables.length > 0 && (
          <span>on <span className="font-mono text-white">{preview.target_tables.join(', ')}</span></span>
        )}
      </div>
      <p className="text-sm text-white">
        Would affect <strong>{preview.affected_rows.toLocaleString()}</strong> row{preview.affected_rows === 1 ? '' : 's'}
        {total !== undefined && <> of {total.toLocaleString()}</>}.
      </p>
      {preview.warnings.length > 0 && (
        <ul className="space-y-1">
          {preview.warnings.map((w, i) => (
            <li key={i} className="flex items-start gap-2 text-sm text-semantic-amber">
              <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" />{w}
            </li>
          ))}
        </ul>
      )}
      {preview.approval_required && (
        <div role="note" className="flex items-start gap-2 text-sm text-semantic-amber bg-semantic-amber/5 border border-semantic-amber/20 rounded-lg px-3 py-2">
          <ShieldCheck className="w-4 h-4 mt-0.5 shrink-0" />
          <span>
            Needs an approver: {preview.approval_reasons.join('; ')}. After you confirm, it waits until an approver
            or admin approves it.
          </span>
        </div>
      )}
      <p className={`flex items-center gap-2 text-xs ${preview.undo_available ? 'text-primary-muted' : 'text-semantic-error'}`}>
        <RotateCcw className="w-3.5 h-3.5" />
        {preview.undo_available ? 'You can undo this change afterwards.' : 'This change cannot be undone.'}
      </p>
      <ColumnImpactList columns={preview.columns ?? []} />
      {preview.sample_before && preview.sample_before.rows.length > 0 && preview.sample_after && (
        <SampleDiff before={preview.sample_before} after={preview.sample_after} />
      )}
      {preview.sample_before && preview.sample_before.rows.length > 0 && !preview.sample_after && (
        <ResultTable title="Rows that would change (sample, before)" columns={preview.sample_before.columns}
                     rows={preview.sample_before.rows} maxHeight="max-h-[240px]" />
      )}
    </div>
  );
}
