import { FileText } from 'lucide-react';
import type { DocumentSource } from '../../api/types';

/** The PDF passages a document answer drew on, with their page numbers. */
export default function DocumentSources({ sources }: { sources: DocumentSource[] }) {
  if (sources.length === 0) return null;
  return (
    <section aria-label="Sources" className="space-y-2">
      <h3 className="text-xs font-mono font-semibold uppercase tracking-wider text-primary-muted flex items-center gap-1.5">
        <FileText className="w-3.5 h-3.5" /> Sources
      </h3>
      <ol className="space-y-2">
        {sources.map((s, i) => (
          <li key={i} className="bg-slate-ground border border-slate-hairline rounded-lg px-4 py-2.5 text-sm text-primary">
            <div className="flex items-center gap-2 mb-1 text-xs font-mono text-accent-cyan">
              <span>p. {s.page}</span>
              {s.ocr && (
                <span className="text-primary-muted border border-slate-hairline rounded px-1"
                      title="Read from a scanned page with OCR: check the original for exact figures">
                  OCR
                </span>
              )}
            </div>
            <p className="whitespace-pre-wrap leading-relaxed">{s.text}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}
