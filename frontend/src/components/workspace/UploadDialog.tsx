import { useRef, useState } from 'react';
import { previewFile, type CsvPreview } from '../../lib/csvPreview';
import { X, UploadCloud, Loader2 } from 'lucide-react';
import { api, errorMessage } from '../../api/client';
import type { PdfUploadReport } from '../../api/types';
import { useWorkspaceStore } from '../../store/useWorkspaceStore';
import { useQueryClient } from '@tanstack/react-query';

interface Props {
  onClose: () => void;
}

export default function UploadDialog({ onClose }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [tableName, setTableName] = useState('');
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<CsvPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [report, setReport] = useState<PdfUploadReport | null>(null);
  const isPdf = !!file && isPdfFile(file);
  const setActiveDatasource = useWorkspaceStore(state => state.setActiveDatasource);
  const queryClient = useQueryClient();

  const chosen = useRef<File | null>(null);
  const choose = (f: File | null) => {
    chosen.current = f;
    setFile(f);
    setPreview(null);
    setPreviewError(null);
    if (!f) return;
    setTableName(f.name.replace(/\.(csv|pdf)$/i, '').toLowerCase());
    if (isPdfFile(f)) return; // read on the server only
    previewFile(f)
      .then((p) => {
        if (chosen.current !== f) return; // another file was picked meanwhile
        if (p.columns.length) setPreview(p); else setPreviewError('The file looks empty.');
      })
      .catch(() => { if (chosen.current === f) setPreviewError('Could not read the file to preview its columns.'); });
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    if (e.dataTransfer.files?.length) {
      const dropped = e.dataTransfer.files[0];
      if (dropped.type === 'text/csv' || dropped.name.toLowerCase().endsWith('.csv') || isPdfFile(dropped)) choose(dropped);
    }
  };

  const handleUpload = async () => {
    if (!file || !tableName) return;
    setUploading(true);
    setError(null);
    try {
      const newDs = await api.datasources.upload(file, tableName);
      // Invalidate the datasources query to refresh the left rail
      await queryClient.invalidateQueries({ queryKey: ['datasources'] });
      // Set active to the new one
      setActiveDatasource(newDs.id);
      if (newDs.report) setReport(newDs.report); // a PDF: show what was read before closing
      else onClose();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setUploading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-ground/80 backdrop-blur-sm p-4">
      <div className="bg-slate-panel border border-slate-hairline w-full max-w-lg rounded-xl shadow-2xl animate-fade-slide-in">
        <div className="flex items-center justify-between p-4 border-b border-slate-hairline">
          <h2 className="font-semibold text-white">Upload CSV or PDF</h2>
          <button onClick={onClose} className="text-primary-muted hover:text-white transition-colors">
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-6">
          {report ? <PdfSummary report={report} /> : !file ? (
            <div 
              onDragOver={(e) => e.preventDefault()}
              onDrop={handleDrop}
              className="border-2 border-dashed border-slate-hairline rounded-xl p-8 flex flex-col items-center justify-center text-center hover:border-accent-cyan hover:bg-slate-ground/50 transition-colors cursor-pointer"
            >
              <UploadCloud className="w-8 h-8 text-primary-muted mb-3" />
              <p className="text-sm font-medium text-white mb-1">Drag and drop a CSV or PDF here</p>
              <p className="text-xs text-primary-muted">CSV up to 50 MB and 200 columns; PDF up to 20 MB and 100 pages</p>
              
              <label className="mt-4 px-4 py-2 bg-slate-hairline hover:bg-slate-hairline/80 rounded-lg text-sm font-medium cursor-pointer transition-colors">
                Browse Files
                <input 
                  type="file" 
                  accept=".csv,.pdf" 
                  className="hidden" 
                  onChange={(e) => { const f = e.target.files?.[0]; if (f) choose(f); }} 
                />
              </label>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex items-center justify-between bg-slate-ground p-3 rounded-lg border border-slate-hairline">
                <div className="flex items-center gap-3">
                  <UploadCloud className="w-5 h-5 text-accent-cyan" />
                  <div>
                    <p className="text-sm font-medium text-white">{file.name}</p>
                    <p className="text-xs text-primary-muted">{(file.size / 1024).toFixed(1)} KB</p>
                  </div>
                </div>
                <button onClick={() => choose(null)} aria-label="Remove file" className="text-primary-muted hover:text-white p-1">
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div>
                <label className="block text-sm font-medium text-primary-muted mb-1">{isPdf ? 'Name' : 'Table Name'}</label>
                <input 
                  type="text" 
                  value={tableName}
                  onChange={(e) => setTableName(e.target.value)}
                  className="w-full bg-slate-ground border border-slate-hairline rounded-lg px-3 py-2 text-primary focus:outline-none focus:border-accent-cyan transition-colors font-mono text-sm"
                />
              </div>

              {isPdf ? <PdfNote name={tableName} /> : <DetectedColumns preview={preview} error={previewError} />}
            </div>
          )}
        </div>

        {error && <p role="alert" className="px-6 pb-4 text-sm text-semantic-error">{error}</p>}
        <div className="flex items-center justify-end gap-3 p-4 border-t border-slate-hairline">
          {report ? (
            <button onClick={onClose}
                    className="px-4 py-2 bg-accent-cyan text-slate-ground hover:bg-white rounded-lg text-sm font-medium transition-colors">
              Done
            </button>
          ) : (<>
          <button 
            onClick={onClose}
            className="px-4 py-2 text-sm font-medium text-primary-muted hover:text-white transition-colors"
          >
            Cancel
          </button>
          <button 
            onClick={handleUpload}
            disabled={!file || !tableName || uploading}
            className="flex items-center gap-2 px-4 py-2 bg-accent-cyan text-slate-ground hover:bg-white disabled:opacity-50 rounded-lg text-sm font-medium transition-colors"
          >
            {uploading && <Loader2 className="w-4 h-4 animate-spin" />}
            {uploading ? (isPdf ? 'Reading the PDF…' : 'Uploading...') : 'Upload & Process'}
          </button>
          </>)}
        </div>
      </div>
    </div>
  );
}

const MAX_COLUMNS = 200;

function isPdfFile(f: File): boolean {
  return f.type === 'application/pdf' || f.name.toLowerCase().endsWith('.pdf');
}

function pages(list: number[]): string {
  return list.length === 1 ? `page ${list[0]}` : `pages ${list.join(', ')}`;
}

/** What happens to a PDF: its tables are read on the server (the browser can't preview them). */
function PdfNote({ name }: { name: string }) {
  const base = name.trim() || 'name';
  return (
    <div className="text-sm text-primary-muted space-y-1" role="note">
      <p>The server reads the PDF: each table becomes a SQL table, and the text can be asked about.</p>
      <p className="text-xs font-mono">Tables are named {base}_p&lt;page&gt;_&lt;n&gt;, e.g. {base}_p1_1.</p>
      <p className="text-xs">Scanned pages are read with OCR when the server has it (text only).</p>
    </div>
  );
}

/** After a PDF upload: the tables created, the text kept, and what was skipped. */
function PdfSummary({ report }: { report: PdfUploadReport }) {
  return (
    <div className="space-y-4 text-sm" aria-label="PDF upload summary">
      <p className="text-white">
        Read {report.page_count} page{report.page_count === 1 ? '' : 's'}: {report.tables.length} table
        {report.tables.length === 1 ? '' : 's'} and {report.text_chunks} text passage{report.text_chunks === 1 ? '' : 's'}.
      </p>
      {report.tables.length > 0 && (
        <ul className="bg-slate-ground border border-slate-hairline rounded-lg text-xs font-mono max-h-48 overflow-y-auto" aria-label="Tables created">
          {report.tables.map((t) => (
            <li key={t.name} className="flex justify-between gap-3 px-3 py-1.5 border-b border-slate-hairline last:border-b-0 text-primary">
              <span className="truncate">{t.name}</span>
              <span className="text-primary-muted shrink-0">{pages(t.pages)} · {t.row_count} rows · {t.columns.length} cols</span>
            </li>
          ))}
        </ul>
      )}
      {report.text_pages.length > 0 && (
        <p className="text-primary-muted">
          Text from {pages(report.text_pages)}{report.ocr_pages.length > 0 && <> (OCR: {pages(report.ocr_pages)})</>}.
        </p>
      )}
      {report.skipped.length > 0 && (
        <div>
          <p className="text-semantic-amber mb-1">Skipped</p>
          <ul className="text-xs text-primary-muted space-y-0.5" aria-label="Skipped">
            {report.skipped.map((s, i) => <li key={i}>{s.page != null ? `Page ${s.page}: ` : ''}{s.reason}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}

/** The file's header and the types the upload will probably give each column (see lib/csvPreview). */
function DetectedColumns({ preview, error }: { preview: CsvPreview | null; error: string | null }) {
  if (error) return <p className="text-sm text-primary-muted">{error}</p>;
  if (!preview) return <p className="text-sm text-primary-muted">Reading columns…</p>;
  const { columns, rowsRead, partial } = preview;
  return (
    <div>
      <label className="block text-sm font-medium text-primary-muted mb-2">
        Detected columns ({columns.length})
      </label>
      <div className="bg-slate-ground border border-slate-hairline rounded-lg overflow-y-auto max-h-48 text-xs font-mono" role="list"
           aria-label="Detected columns">
        {columns.map((c) => {
          const renamed = c.header.trim().toLowerCase() !== c.name; // not just lowercased
          return (
          <div key={c.name} role="listitem" className="flex justify-between gap-3 px-3 py-1.5 border-b border-slate-hairline last:border-b-0 text-primary">
            <span className="truncate" title={renamed ? `"${c.header}" in the file` : undefined}>
              {c.name}{renamed && <span className="text-primary-muted"> ← {c.header || '(blank)'}</span>}
            </span>
            <span className="text-accent-cyan shrink-0">{c.type}</span>
          </div>
          );
        })}
      </div>
      <p className="mt-1 text-xs text-primary-muted">
        Types guessed from the first {rowsRead} row{rowsRead === 1 ? '' : 's'}{partial ? ' of the file' : ''}; the upload decides.
      </p>
      {columns.length > MAX_COLUMNS && (
        <p role="alert" className="mt-1 text-xs text-semantic-error">
          The file has {columns.length} columns; the limit is {MAX_COLUMNS}.
        </p>
      )}
    </div>
  );
}
