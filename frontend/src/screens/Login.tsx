import { useState, type FormEvent } from 'react';
import { DatabaseZap, Loader2 } from 'lucide-react';
import { api, errorMessage } from '../api/client';
import { useAuthStore } from '../store/useAuthStore';

export const MIN_PASSWORD = 8;

type Mode = 'signin' | 'register';

const input =
  'w-full bg-slate-ground border border-slate-hairline rounded-lg px-3 py-2 text-primary focus:outline-none focus:border-accent-cyan transition-colors text-sm';

/** Sign in, or create an account. The server checks everything again; this only saves a round trip. */
export default function Login() {
  const login = useAuthStore((s) => s.login);
  const [mode, setMode] = useState<Mode>('signin');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const registering = mode === 'register';
  const problem =
    registering && password.length > 0 && password.length < MIN_PASSWORD ? `Use at least ${MIN_PASSWORD} characters.`
    : registering && confirm.length > 0 && confirm !== password ? 'The passwords do not match.'
    : null;
  const ready = email.trim() !== '' && password !== '' && !problem && (!registering || confirm === password);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!ready || busy) return;
    setBusy(true);
    setError(null);
    try {
      const req = { email: email.trim(), password };
      const res = registering ? await api.auth.register(req) : await api.auth.login(req);
      login(res.user, res.access_token);
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  }

  function switchMode(next: Mode) {
    setMode(next);
    setError(null);
    setConfirm('');
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-slate-ground px-4">
      <form onSubmit={submit} className="w-full max-w-sm bg-slate-panel border border-slate-hairline rounded-2xl p-8 space-y-5"
            aria-label={registering ? 'Create account' : 'Sign in'}>
        <div className="flex flex-col items-center gap-2 text-center">
          <DatabaseZap className="w-8 h-8 text-accent-cyan" />
          <h1 className="text-xl font-semibold text-white">{registering ? 'Create your account' : 'Sign in to SQLSense'}</h1>
          <p className="text-sm text-primary-muted">
            {registering ? 'Your tables are private to your account.' : 'Ask questions about your data in plain English or SQL.'}
          </p>
        </div>

        <div className="space-y-3">
          <div>
            <label htmlFor="email" className="block text-sm font-medium text-primary-muted mb-1">Email</label>
            <input id="email" type="email" autoComplete="email" required value={email}
                   onChange={(e) => setEmail(e.target.value)} className={input} />
          </div>
          <div>
            <label htmlFor="password" className="block text-sm font-medium text-primary-muted mb-1">Password</label>
            <input id="password" type="password" required value={password}
                   autoComplete={registering ? 'new-password' : 'current-password'}
                   onChange={(e) => setPassword(e.target.value)} className={input} />
          </div>
          {registering && (
            <div>
              <label htmlFor="confirm" className="block text-sm font-medium text-primary-muted mb-1">Confirm password</label>
              <input id="confirm" type="password" autoComplete="new-password" required value={confirm}
                     onChange={(e) => setConfirm(e.target.value)} className={input} />
            </div>
          )}
        </div>

        {(problem || error) && <p role="alert" className="text-sm text-semantic-error">{problem ?? error}</p>}

        <button type="submit" disabled={!ready || busy}
                className="w-full flex items-center justify-center gap-2 px-4 py-2 bg-accent-cyan text-slate-ground rounded-lg text-sm font-semibold disabled:opacity-50 disabled:cursor-not-allowed transition-opacity">
          {busy && <Loader2 className="w-4 h-4 animate-spin" />}
          {registering ? 'Create account' : 'Sign in'}
        </button>

        <p className="text-sm text-center text-primary-muted">
          {registering ? 'Already have an account?' : 'New here?'}{' '}
          <button type="button" onClick={() => switchMode(registering ? 'signin' : 'register')}
                  className="text-accent-cyan hover:underline">
            {registering ? 'Sign in' : 'Create an account'}
          </button>
        </p>
      </form>
    </div>
  );
}
