import { useEffect, useState } from 'react';
import type { Confirmation } from '../../api/types';

interface Props {
  confirmation: Confirmation;
  /** The text to type when confirmation is "type_table_name": the target table. */
  phrase?: string;
  expiresAt?: string | null;
  confirmLabel?: string;
  /** Each returns an error message, or null on success. */
  onConfirm: (phrase?: string) => Promise<string | null>;
  onReject: () => Promise<string | null>;
}

function useSecondsLeft(expiresAt?: string | null): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!expiresAt) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [expiresAt]);
  if (!expiresAt) return null;
  return Math.max(0, Math.floor((new Date(expiresAt).getTime() - now) / 1000));
}

/** Confirm or reject a previewed change. Dangerous changes need the table name typed first;
 *  the server checks the phrase again, this only keeps the button disabled until it matches. */
export default function ConfirmControls({ confirmation, phrase, expiresAt, confirmLabel = 'Confirm change',
                                          onConfirm, onReject }: Props) {
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const left = useSecondsLeft(expiresAt);
  const expired = left === 0;
  const needsPhrase = confirmation === 'type_table_name';
  const phraseOk = !needsPhrase || typed.trim() === (phrase ?? '');

  const act = async (fn: () => Promise<string | null>) => {
    setBusy(true);
    setError(null);
    const err = await fn();
    setBusy(false);
    if (err) setError(err);
  };

  return (
    <div className="space-y-3">
      {needsPhrase && (
        <label className="block text-sm text-primary">
          This change is dangerous. Type <code className="font-mono text-semantic-error">{phrase}</code> to confirm:
          <input
            aria-label="Confirmation phrase"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            className="mt-2 block w-full max-w-xs bg-slate-ground border border-slate-hairline rounded-lg px-3 py-1.5 font-mono text-sm text-primary focus:outline-none focus:border-semantic-error"
            autoComplete="off"
            spellCheck={false}
          />
        </label>
      )}
      <div className="flex items-center gap-3 flex-wrap">
        <button
          onClick={() => act(() => onConfirm(needsPhrase ? typed.trim() : undefined))}
          disabled={busy || expired || !phraseOk}
          className={`px-4 py-1.5 rounded-lg text-sm font-medium transition-colors disabled:opacity-40 ${
            needsPhrase ? 'bg-semantic-error text-white hover:bg-semantic-error/80' : 'bg-accent-cyan text-slate-ground hover:bg-white'
          }`}
        >
          {busy ? 'Working…' : confirmLabel}
        </button>
        <button
          onClick={() => act(onReject)}
          disabled={busy}
          className="px-4 py-1.5 rounded-lg text-sm font-medium text-primary-muted hover:text-white border border-slate-hairline transition-colors disabled:opacity-40"
        >
          Reject
        </button>
        {left !== null && (
          <span className={`text-xs font-mono ${expired ? 'text-semantic-error' : 'text-primary-muted'}`}>
            {expired ? 'Preview expired: run the statement again' : `expires in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`}
          </span>
        )}
      </div>
      {error && <p role="alert" className="text-sm text-semantic-error">{error}</p>}
    </div>
  );
}
