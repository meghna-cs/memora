import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { Outlet } from 'react-router-dom';
import { api, queries } from './api';
import { ApiError } from './query-cache';

interface Identity {
  id: string;
  email: string;
  demo_access: boolean;
}

interface AuthState {
  user: Identity | null | undefined;
  error: string;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function useAuth() {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error('Authentication context is missing.');
  return auth;
}

export function register(email: string, password: string) {
  return api<{ message: string }>('/auth/register', { method: 'POST', body: JSON.stringify({ email, password }) });
}

export function AuthProvider() {
  const [user, setUser] = useState<Identity | null>();
  const [error, setError] = useState('');
  const revision = useRef(0);
  const identity = useRef<Identity | null>(null);

  function update(next: Identity | null) {
    if (identity.current?.id !== next?.id || identity.current?.demo_access !== next?.demo_access) queries.clear();
    identity.current = next;
    setUser(next);
  }

  useEffect(() => {
    function restore() {
      const previous = ++revision.current;
      void api<Identity>('/auth/me', { cache: 'no-store' }).then((result) => {
        if (revision.current !== previous) return;
        setError('');
        update(result);
      }, (reason: unknown) => {
        if (revision.current !== previous) return;
        update(null);
        setError(reason instanceof ApiError && reason.status === 401 ? '' : 'Could not check your session. Check that the MEMORA server is running.');
      });
    }
    function expired() {
      revision.current++;
      update(null);
    }
    restore();
    window.addEventListener('focus', restore);
    window.addEventListener('memora:session-invalid', expired);
    return () => {
      revision.current++;
      window.removeEventListener('focus', restore);
      window.removeEventListener('memora:session-invalid', expired);
      queries.clear();
    };
  }, []);

  const login = async (email: string, password: string) => {
    const result = await api<Identity>('/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) });
    revision.current++;
    setError('');
    update(result);
  };
  const logout = async () => {
    await api<void>('/auth/logout', { method: 'POST' });
    revision.current++;
    update(null);
  };

  return <AuthContext.Provider value={{ user, error, login, logout }}><Outlet /></AuthContext.Provider>;
}
