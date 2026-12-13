import { useEffect } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { api } from './api/client';
import AdminHistory from './screens/AdminHistory';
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

/** Admin pages: everyone else goes back to the workspace (the server also refuses them, 403). */
function AdminOnly({ children }: { children: React.ReactElement }) {
  const isAdmin = useAuthStore((s) => s.user?.role === 'admin');
  return isAdmin ? children : <Navigate to="/" replace />;
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthGate>
        <Routes>
          <Route path="/" element={<Workspace />} />
          <Route path="/admin/history" element={<AdminOnly><AdminHistory /></AdminOnly>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthGate>
    </BrowserRouter>
  );
}
