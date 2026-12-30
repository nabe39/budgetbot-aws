import axios from 'axios';

const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000';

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

// Auto-logout on 401 (skip login/register requests so wrong password errors stay visible)
api.interceptors.response.use(
  (res) => res,
  (err) => {
    const reqUrl = String(err.config?.url || '');
    const isAuthReq = reqUrl.includes('/login') || reqUrl.includes('/register');
    if (err.response?.status === 401 && !isAuthReq) {
      localStorage.removeItem('token');
      localStorage.removeItem('user');
      if (window.location.pathname !== '/login') {
        window.location.href = '/login';
      }
    }
    return Promise.reject(err);
  }
);

export default api;
