import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { getSecureItem, setSecureItem, deleteSecureItem } from '../utils/secureStorage';
import { formatApiError } from '../utils/format';
import api, { setUnauthorizedHandler, clearMobileAuthStorage } from '../api/client';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [token, setToken] = useState(null);
  const [initializing, setInitializing] = useState(true);
  const [loading, setLoading] = useState(false);

  const logout = useCallback(async () => {
    await clearMobileAuthStorage();
    setToken(null);
    setUser(null);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(logout);
    const restoreSession = async () => {
      try {
        const [savedToken, savedUserRaw] = await Promise.all([
          getSecureItem('token'),
          AsyncStorage.getItem('user'),
        ]);
        if (!savedToken) {
          return;
        }
        let parsedUser = null;
        if (savedUserRaw) {
          try {
            const candidate = JSON.parse(savedUserRaw);
            if (candidate && candidate.user_id) {
              parsedUser = candidate;
            }
          } catch {
            parsedUser = null;
          }
        }
        try {
          const res = await api.get('/profile', {
            headers: { Authorization: `Bearer ${savedToken}` },
          });
          if (res.data?.user_id) {
            const freshUser = {
              user_id: res.data.user_id,
              username: res.data.username,
              full_name: res.data.full_name,
            };
            await AsyncStorage.setItem('user', JSON.stringify(freshUser));
            setUser(freshUser);
            setToken(savedToken);
            return;
          }
        } catch (err) {
          const status = err?.response?.status;
          const detail = String(err?.response?.data?.detail || '');
          const isAuthFailure = status === 401 || (status === 403 && /deactivated/i.test(detail));
          if (isAuthFailure || !parsedUser) {
            await clearMobileAuthStorage();
            return;
          }
          // Network/offline fallback when both savedToken and valid savedUser exist
          setUser(parsedUser);
          setToken(savedToken);
          return;
        }
        if (parsedUser) {
          setUser(parsedUser);
          setToken(savedToken);
        } else {
          await clearMobileAuthStorage();
        }
      } catch {
        await clearMobileAuthStorage();
      } finally {
        setInitializing(false);
      }
    };
    restoreSession();
  }, [logout]);

  const login = async (username, password) => {
    setLoading(true);
    try {
      const res = await api.post('/login', { username, password });
      const { access_token, user_id, username: uname, full_name } = res.data;
      const userObj = { user_id, username: uname, full_name };
      await setSecureItem('token', access_token);
      await AsyncStorage.setItem('user', JSON.stringify(userObj));
      setToken(access_token);
      setUser(userObj);
      return { success: true };
    } catch (err) {
      return {
        success: false,
        error: formatApiError(err, 'Login failed. Check API connection.'),
      };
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
      return {
        success: false,
        error: formatApiError(err, 'Registration failed.'),
      };
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        loading,
        initializing,
        login,
        register,
        logout,
        isAuthenticated: Boolean(token && user),
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
