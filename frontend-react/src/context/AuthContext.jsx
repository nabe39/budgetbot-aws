import { useContext, createContext, useState, useEffect, useCallback, useRef } from 'react';
import api, { clearAuthStorage, setUnauthorizedHandler } from '../api/client';
import { formatApiError } from '../utils/format';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(() => {
    const saved = localStorage.getItem('user');
    if (!saved) return null;
    try {
      const parsed = JSON.parse(saved);
      return parsed && parsed.user_id ? parsed : null;
    } catch {
      clearAuthStorage();
      return null;
    }
  });
  const [token, setToken] = useState(() => localStorage.getItem('token'));
  const [initializing, setInitializing] = useState(() => Boolean(localStorage.getItem('token')));
  const [loading, setLoading] = useState(false);
  const userRef = useRef(user);
  userRef.current = user;

  const logout = useCallback(() => {
    clearAuthStorage(userRef.current?.user_id || null);
    setToken(null);
    setUser(null);
    setInitializing(false);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(logout);
    return () => setUnauthorizedHandler(null);
  }, [logout]);

  // Validate stored JWT against /profile on startup before mounting protected routes
  useEffect(() => {
    if (!token) {
      setInitializing(false);
      return undefined;
    }
    let active = true;
    api
      .get('/profile')
      .then((res) => {
        if (!active) return;
        if (!res.data?.user_id) {
          logout();
          return;
        }
        const freshUser = {
          user_id: res.data.user_id,
          username: res.data.username,
          full_name: res.data.full_name,
        };
        localStorage.setItem('user', JSON.stringify(freshUser));
        setUser(freshUser);
      })
      .catch((err) => {
        if (!active) return;
        const status = err?.response?.status;
        const detail = String(err?.response?.data?.detail || '');
        const isAuthFailure = status === 401 || (status === 403 && /deactivated/i.test(detail));
        if (isAuthFailure || !userRef.current) {
          logout();
        }
      })
      .finally(() => {
        if (active) setInitializing(false);
      });
    return () => {
      active = false;
    };
  }, [token, logout]);

  const login = async (username, password) => {
    setLoading(true);
    try {
      const res = await api.post('/login', { username, password });
      const { access_token, user_id, username: uname, full_name } = res.data;
      localStorage.setItem('token', access_token);
      localStorage.setItem('user', JSON.stringify({ user_id, username: uname, full_name }));
      setToken(access_token);
      setUser({ user_id, username: uname, full_name });
      setInitializing(false);
      return { success: true };
    } catch (err) {
      return { success: false, error: formatApiError(err, 'Login failed') };
    } finally {
      setLoading(false);
    }
  };

  const register = async (full_name, username, password) => {
    setLoading(true);
    try {
      await api.post('/register', { full_name, username, password });
      return { success: true };
    } catch (err) {
      return { success: false, error: formatApiError(err, 'Registration failed') };
    } finally {
      setLoading(false);
    }
  };

  const isAuthenticated = Boolean(token && user);

  return (
    <AuthContext.Provider value={{ user, token, loading, initializing, login, register, logout, isAuthenticated }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
