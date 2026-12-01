import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios';

// API base URL - points to /api/v1 on the backend
const baseURL = import.meta.env.VITE_API_BASE_URL || '/api/v1';

export const apiClient = axios.create({
  baseURL,
  headers: {
    'Content-Type': 'application/json',
  },
  // 确保重定向时保留Authorization header
  maxRedirects: 5,
});

export const AUTH_EXPIRED_EVENT = 'auth:expired';
export class SessionExpiredError extends Error {}

export function getAccessToken() {
  return localStorage.getItem('access_token') || sessionStorage.getItem('access_token');
}

export function clearAccessToken() {
  localStorage.removeItem('access_token');
  sessionStorage.removeItem('access_token');
}

const loginPath = /^\/login\/*$/i;

export function safeReturnTo(value: unknown): string | undefined {
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//') || /[\\\s]/.test(value)) return;
  try {
    const url = new URL(value, window.location.origin);
    const path = decodeURIComponent(url.pathname);
    if (url.origin === window.location.origin && !path.startsWith('//') && !path.includes('\\') && !loginPath.test(path)) {
      return url.pathname + url.search + url.hash;
    }
  } catch { /* Invalid return destination. */ }
}

export function handleAuthExpired(requestToken = getAccessToken()) {
  // A late 401 for an older session must not sign out a newly authenticated user.
  if (requestToken !== getAccessToken()) return;
  clearAccessToken();
  window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
  const { pathname, search } = window.location;
  if (!loginPath.test(pathname)) {
    window.location.href = '/login?' + new URLSearchParams({ returnTo: pathname + search });
  }
}

// Request interceptor to add token
apiClient.interceptors.request.use(
  (config: InternalAxiosRequestConfig) => {
    // Check both localStorage (remember me) and sessionStorage (session only)
    const token = getAccessToken();
    if (token && !config.headers.Authorization) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(error)
);

// Response interceptor to handle 401
apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    if (error.response?.status === 401) {
      const authorization = error.config?.headers?.Authorization;
      handleAuthExpired(error.config ? String(authorization || '').replace(/^Bearer /, '') || null : undefined);
    }
    return Promise.reject(error);
  }
);
