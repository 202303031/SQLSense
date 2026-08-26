import React, { useEffect } from 'react';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { useAuthStore } from './store/useAuthStore';
import { api } from './api/client';
import Workspace from './screens/Workspace';
import { DatabaseZap } from 'lucide-react';

function AutoAuthLoader({ children }: { children: React.ReactElement }) {
  const isAuthenticated = useAuthStore(state => state.isAuthenticated);
  const login = useAuthStore(state => state.login);
  const [error, setError] = React.useState<string | null>(null);

  useEffect(() => {
    if (isAuthenticated) return;
    const autoLogin = async () => {
      try {
        let res;
        try {
          res = await api.auth.login({ email: "test@test.com", password: "password" });
        } catch (e) {
          res = await api.auth.register({ email: "test@test.com", password: "password" });
        }
        login(res.user, res.access_token);
      } catch (err: any) {
        console.error("Auto login failed", err);
        setError("Could not connect to the backend server. Is it running?");
      }
    };
    autoLogin();
  }, [isAuthenticated, login]);

  if (error) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-base">
        <div className="bg-red-500/10 text-red-500 p-4 rounded-lg border border-red-500/20">
          {error}
        </div>
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-base">
        <DatabaseZap className="w-8 h-8 text-accent-cyan animate-pulse" />
      </div>
    );
  }

  return children;
}

export default function App() {
  return (
    <BrowserRouter>
      <AutoAuthLoader>
        <Routes>
          <Route path="/" element={<Workspace />} />
        </Routes>
      </AutoAuthLoader>
    </BrowserRouter>
  );
}
