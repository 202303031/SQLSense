import { Check, Copy } from 'lucide-react';
import { useState } from 'react';

export default function CopyButton({ text, title = 'Copy SQL' }: { text: string; title?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      onClick={() => {
        void navigator.clipboard.writeText(text);
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      }}
      className="p-1.5 bg-slate-panel border border-slate-hairline rounded text-primary-muted hover:text-white transition-colors"
      title={title}
    >
      {copied ? <Check className="w-4 h-4 text-accent-cyan" /> : <Copy className="w-4 h-4" />}
    </button>
  );
}
