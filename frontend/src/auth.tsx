import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { Outlet, useLocation } from 'react-router-dom';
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
const SESSION_FRESH_MS = 30_000;

export function useAuth() {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error('Authentication context is missing.');
  return auth;
}

export function register(email: string, password: string, signupCode?: string) {
  return api<{ message: string }>('/auth/register', { method: 'POST',
    body: JSON.stringify({ email, password, signup_code: signupCode }) });
}

export function AuthProvider() {
  const needsSession = useLocation().pathname !== '/';
  const [user, setUser] = useState<Identity | null>();
  const [error, setError] = useState('');
  const revision = useRef(0);
  const identity = useRef<Identity | null>(null);
  const checkedAt = useRef<number | null>(null);
  const inFlight = useRef<Promise<Identity> | null>(null);

  function update(next: Identity | null) {
    if (identity.current?.id !== next?.id || identity.current?.demo_access !== next?.demo_access) queries.clear();
    identity.current = next;
    setUser(next);
  }

  useEffect(() => {
    function restore() {
      if (checkedAt.current !== null && (document.hidden || Date.now() - checkedAt.current < SESSION_FRESH_MS)) return;
      const previous = ++revision.current;
      const pending = inFlight.current ?? api<Identity>('/auth/me', { cache: 'no-store' });
      inFlight.current = pending;
      void pending.then((result) => {
        if (revision.current !== previous) return;
        checkedAt.current = Date.now();
        setError('');
        update(result);
      }, (reason: unknown) => {
        if (revision.current !== previous) return;
        checkedAt.current = Date.now();
        const denied = reason instanceof ApiError && reason.status === 401;
        if (denied || !identity.current) update(null);
        setError(denied ? '' : 'Could not check your session. Check that the MEMORA server is running.');
      }).finally(() => {
        if (inFlight.current === pending) inFlight.current = null;
      });
    }
    function expired() {
      revision.current++;
      checkedAt.current = Date.now();
      update(null);
    }
    if (needsSession) {
      restore();
      window.addEventListener('focus', restore);
    }
    window.addEventListener('memora:session-invalid', expired);
    return () => {
      revision.current++;
      window.removeEventListener('focus', restore);
      window.removeEventListener('memora:session-invalid', expired);
    };
  }, [needsSession]);

  useEffect(() => () => queries.clear(), []);

  const login = async (email: string, password: string) => {
    const result = await api<Identity>('/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) });
    revision.current++;
    inFlight.current = null;
    checkedAt.current = Date.now();
    setError('');
    update(result);
  };
  const logout = async () => {
    await api<void>('/auth/logout', { method: 'POST' });
    revision.current++;
    inFlight.current = null;
    checkedAt.current = Date.now();
    update(null);
  };

  return <AuthContext.Provider value={{ user, error, login, logout }}><Outlet /></AuthContext.Provider>;
}
