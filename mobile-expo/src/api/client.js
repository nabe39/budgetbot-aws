import axios from 'axios';
import { Platform } from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { getSecureItem, deleteSecureItem } from '../utils/secureStorage';

// Override via EXPO_PUBLIC_API_BASE in .env when testing on a physical device,
// e.g. EXPO_PUBLIC_API_BASE=http://192.168.1.10:8000
const DEFAULT_BASE =
  Platform.OS === 'android' ? 'http://10.0.2.2:8000' : 'http://localhost:8000';

export const API_BASE = process.env.EXPO_PUBLIC_API_BASE || DEFAULT_BASE;

let onUnauthorized = null;

export function setUnauthorizedHandler(handler) {
  onUnauthorized = handler;
}

const api = axios.create({
  baseURL: API_BASE,
  headers: { 'Content-Type': 'application/json' },
  timeout: 60000,
});

api.interceptors.request.use(async (cfg) => {
  const token = await getSecureItem('token');
  if (token) {
    cfg.headers.Authorization = `Bearer ${token}`;
  }
  return cfg;
});

export async function clearMobileAuthStorage(explicitUid = null) {
  try {
    let uid = explicitUid;
    if (!uid) {
      const rawUser = await AsyncStorage.getItem('user');
      if (rawUser) {
        const parsed = JSON.parse(rawUser);
        uid = parsed?.user_id || null;
      }
    }
    if (uid) {
      await AsyncStorage.multiRemove([
        `chat_history_${uid}`,
        `chat_txn_history_${uid}`,
        `coach_report_${uid}`,
      ]);
    } else {
      const allKeys = await AsyncStorage.getAllKeys();
      const sensitiveKeys = allKeys.filter(
        (k) =>
          k.startsWith('chat_history_') ||
          k.startsWith('chat_txn_history_') ||
          k.startsWith('coach_report_')
      );
      if (sensitiveKeys.length > 0) {
        await AsyncStorage.multiRemove(sensitiveKeys);
      }
    }
  } catch {
    // Ignore storage cleanup errors
  }
  await deleteSecureItem('token');
  await AsyncStorage.removeItem('user');
}

api.interceptors.response.use(
  (res) => res,
  async (err) => {
    const reqUrl = String(err.config?.url || '');
    const isAuthRoute = reqUrl.includes('/login') || reqUrl.includes('/register');
    const status = err.response?.status;
    const detail = String(err.response?.data?.detail || '');
    const isDeactivated = status === 403 && /deactivated/i.test(detail);
    if ((status === 401 || isDeactivated) && !isAuthRoute) {
      await clearMobileAuthStorage();
      if (onUnauthorized) {
        onUnauthorized();
      }
    }
    return Promise.reject(err);
  }
);

export default api;
