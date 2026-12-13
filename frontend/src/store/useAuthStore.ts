import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type { User } from '../api/types';
import { queryClient } from '../lib/queryClient';
import { useWorkspaceStore } from './useWorkspaceStore';

interface AuthState {
  user: User | null;
  token: string | null;
  isAuthenticated: boolean;
  login: (user: User, token: string) => void;
  /** Update the signed-in user (e.g. a role change seen by /auth/me). */
  setUser: (user: User) => void;
  logout: () => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      user: null,
      token: null,
      isAuthenticated: false,
      login: (user, token) => set({ user, token, isAuthenticated: true }),
      setUser: (user) => set({ user }),
      logout: () => {
        set({ user: null, token: null, isAuthenticated: false });
        // Nothing of this user's may show for the next one: cached data and notebook cells.
        queryClient.clear();
        useWorkspaceStore.getState().reset();
      },
    }),
    {
      name: 'sqlsense-auth-storage',
    }
  )
);
