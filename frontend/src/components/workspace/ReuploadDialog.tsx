import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Loader2, UploadCloud } from 'lucide-react';
import { api, errorMessage } from '../../api/client';
import type { ChangeRequest, Datasource, ReuploadResponse } from '../../api/types';
import { invalidateAfterChange } from '../../lib/queryClient';
import { undoChange } from '../../lib/runners';
import Modal from '../Modal';
import ChangeReportView from '../changes/ChangeReportView';
import ConfirmControls from '../changes/ConfirmControls';
import ChangeOutcome from '../changes/ChangeOutcome';

interface Props {
  datasource: Datasource;
  onClose: () => void;
}

/**
 * Replace a table's data with a new CSV, or with one table of a PDF. The server stages it and reports what would change;
 * nothing changes until the user confirms, and the change can be undone afterwards.
 */
export default function ReuploadDialog({ datasource, onClose }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [table, setTable] = useState('');
  const [sourceTable, setSourceTable] = useState('');
  const isPdf = !!file && file.name.toLowerCase().endsWith('.pdf');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [staged, setStaged] = useState<ReuploadResponse | null>(null);
  const [change, setChange] = useState<ChangeRequest | null>(null);

  const { data: schema } = useQuery({ queryKey: ['schema', datasource.id], queryFn: () => api.datasources.schema(datasource.id) });
  const tables = schema?.tables.map((t) => t.name) ?? [];
  const needsTable = tables.length > 1;

  const stage = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      setStaged(await api.datasources.reupload(datasource.id, file, needsTable ? table : undefined,
                                               isPdf ? sourceTable.trim() || undefined : undefined));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const act = async (fn: () => Promise<ChangeRequest>): Promise<string | null> => {
    try {
      setChange(await fn());
      return null;
    } catch (err) {
      return errorMessage(err);
    } finally {
      await invalidateAfterChange();
    }
  };

  const cr = staged?.change_request;
  const target = cr?.target_tables[0];

  return (
    <Modal wide onClose={onClose} title={`Re-upload data · ${datasource.name}`}>
      {!staged && (
        <div className="space-y-4">
          <p className="text-sm text-primary-muted">
            Upload a new CSV or PDF for a table in this datasource. You'll see what changes before anything is replaced.
          </p>
          <label className="flex items-center gap-3 border-2 border-dashed border-slate-hairline rounded-xl p-5 cursor-pointer hover:border-accent-cyan transition-colors">
            <UploadCloud className="w-6 h-6 text-primary-muted" />
            <span className="text-sm text-white">{file ? file.name : 'Choose a CSV or PDF file'}</span>
            {file && <span className="text-xs text-primary-muted">{(file.size / 1024).toFixed(1)} KB</span>}
            <input type="file" accept=".csv,.pdf" aria-label="Data file" className="hidden"
                   onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </label>
          {needsTable && (
            <label className="block text-sm text-primary-muted">
              Table to replace
              <select aria-label="Table" value={table} onChange={(e) => setTable(e.target.value)}
                      className="mt-1 block w-full bg-slate-ground border border-slate-hairline rounded-lg px-3 py-2 text-sm text-primary font-mono">
                <option value="">Choose a table</option>
                {tables.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </label>
          )}
          {isPdf && (
            <label className="block text-sm text-primary-muted">
              Table in the PDF
              <input aria-label="Table in the PDF" value={sourceTable} onChange={(e) => setSourceTable(e.target.value)}
                     placeholder="same position as before, e.g. p3_1"
                     className="mt-1 block w-full bg-slate-ground border border-slate-hairline rounded-lg px-3 py-2 text-sm text-primary font-mono" />
              <span className="block mt-1 text-xs">
                p3_1 is the first table on page 3. Leave empty to use the table at the position this one came from.
              </span>
            </label>
          )}
          {error && <p role="alert" className="text-sm text-semantic-error">{error}</p>}
          <div className="flex justify-end gap-3">
            <button onClick={onClose} className="px-4 py-2 text-sm text-primary-muted hover:text-white">Cancel</button>
            <button onClick={stage} disabled={!file || (needsTable && !table) || busy}
                    className="flex items-center gap-2 px-4 py-2 bg-accent-cyan text-slate-ground hover:bg-white disabled:opacity-50 rounded-lg text-sm font-medium">
              {busy && <Loader2 className="w-4 h-4 animate-spin" />}
              {busy ? 'Comparing…' : 'Compare'}
            </button>
          </div>
        </div>
      )}

      {staged && cr && (
        <div className="space-y-6">
          <ChangeReportView report={staged.report} />
          <div className="border-t border-slate-hairline pt-4">
            {!change || change.status === 'previewed' ? (
              <ConfirmControls
                confirmation={staged.confirmation}
                phrase={target}
                expiresAt={cr.expires_at}
                confirmLabel={`Replace ${target ?? 'table'}`}
                onConfirm={(phrase) => act(() => api.sql.confirm(cr.id, phrase))}
                onReject={() => act(() => api.sql.reject(cr.id))}
              />
            ) : (
              <div className="space-y-4">
                <ChangeOutcome change={change} onUndo={async () => {
                  const err = await undoChange(cr.id);
                  if (!err) setChange(await api.sql.change(cr.id));
                  return err;
                }} />
                <div className="flex justify-end">
                  <button onClick={onClose} className="px-4 py-2 text-sm text-primary-muted hover:text-white">Close</button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}
