import { useEffect, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';

interface Props {
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
}

export default function Modal({ title, onClose, children, wide }: Props) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  // A portal: an ancestor with a transform (e.g. the drawer's slide-in) would otherwise
  // become the containing block of this fixed overlay and squeeze it into that ancestor.
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 backdrop-blur-sm p-4 md:p-10 overflow-y-auto"
         onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div role="dialog" aria-modal="true"
           className={`w-full ${wide ? 'max-w-4xl' : 'max-w-lg'} bg-slate-panel border border-slate-hairline rounded-xl shadow-2xl animate-fade-slide-in`}>
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-hairline">
          <h2 className="font-semibold text-white">{title}</h2>
          <button onClick={onClose} className="text-primary-muted hover:text-white" aria-label="Close"><X className="w-5 h-5" /></button>
        </div>
        <div className="p-5">{children}</div>
      </div>
    </div>,
    document.body,
  );
}
