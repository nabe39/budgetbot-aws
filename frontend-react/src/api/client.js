import axios from 'axios';

const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000';

let onUnauthorized = null;

export function setUnauthorizedHandler(handler) {
  onUnauthorized = handler;
}

export function clearAuthStorage(explicitUid = null) {
  try {
    let uid = explicitUid;
    if (!uid) {
      const rawUser = localStorage.getItem('user');
      if (rawUser) {
        const parsed = JSON.parse(rawUser);
        uid = parsed?.user_id || null;
      }
    }
    if (uid) {
      localStorage.removeItem(`chat_history_${uid}`);
      localStorage.removeItem(`chat_txn_history_${uid}`);
      localStorage.removeItem(`coach_report_${uid}`);
    } else {
      // Sweep any orphaned financial cache keys if user record was already missing/corrupted
      for (let i = localStorage.length - 1; i >= 0; i -= 1) {
        const k = localStorage.key(i);
        if (
          k &&
          (k.startsWith('chat_history_') ||
            k.startsWith('chat_txn_history_') ||
            k.startsWith('coach_report_'))
        ) {
          localStorage.removeItem(k);
        }
      }
    }
  } catch {
    // Ignore storage parsing errors during cleanup
  }
  localStorage.removeItem('token');
  localStorage.removeItem('user');
}

const api = axios.create({
  baseURL: API_BASE,
  headers: { 'Content-Type': 'application/json' },
});

// Attach JWT token to every request automatically
api.interceptors.request.use((cfg) => {
  const token = localStorage.getItem('token');
  if (token) {
    cfg.headers.Authorization = `Bearer ${token}`;
  }
  return cfg;
});

// Auto-logout on 401 or 403 deactivated account (skip login/register so wrong credentials stay visible)
api.interceptors.response.use(
  (res) => res,
  (err) => {
    const reqUrl = String(err.config?.url || '');
    const isAuthReq = reqUrl.includes('/login') || reqUrl.includes('/register');
    const status = err.response?.status;
    const detail = String(err.response?.data?.detail || '');
    const isDeactivated = status === 403 && /deactivated/i.test(detail);
    if ((status === 401 || isDeactivated) && !isAuthReq) {
      clearAuthStorage();
      if (typeof onUnauthorized === 'function') {
        onUnauthorized();
      }
      if (window.location.pathname !== '/login') {
        window.location.href = '/login';
      }
    }
    return Promise.reject(err);
  }
);

export default api;
