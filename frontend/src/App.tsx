import { useEffect } from 'react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { api } from './api/client';
import Login from './screens/Login';
import Workspace from './screens/Workspace';
import { useAuthStore } from './store/useAuthStore';

/** Signed out: the sign-in screen. Signed in: the app, after checking the stored token is still
 *  good (a 401 signs out, see api/client.ts) and picking up the user's current role. */
function AuthGate({ children }: { children: React.ReactElement }) {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const setUser = useAuthStore((s) => s.setUser);

  useEffect(() => {
    if (!isAuthenticated) return;
    api.auth.me().then((r) => setUser(r.user)).catch(() => { /* 401 already signed out; else keep going */ });
  }, [isAuthenticated, setUser]);

  return isAuthenticated ? children : <Login />;
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthGate>
        <Routes>
          <Route path="/" element={<Workspace />} />
        </Routes>
      </AuthGate>
    </BrowserRouter>
  );
}
