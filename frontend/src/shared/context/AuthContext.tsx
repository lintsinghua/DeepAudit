import { createContext, useCallback, useContext, useState, useEffect, useRef, ReactNode } from 'react';
import { isAxiosError } from 'axios';
import { apiClient, AUTH_EXPIRED_EVENT, clearAccessToken, getAccessToken } from '../api/serverClient';
import { logger, LogCategory } from '../utils/logger';
import type { UserRecord } from '../types';
import { isAdmin } from '../utils/permissions';

interface User extends Omit<UserRecord, 'is_active'> {
  is_active?: boolean;
}

interface AuthContextType {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  isAdmin: boolean;
  refreshUser: () => Promise<void>;
  login: (token: string, rememberMe?: boolean) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider = ({ children }: { children: ReactNode }) => {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const profileRequest = useRef(0);

  const logout = useCallback(() => {
    profileRequest.current++;
    clearAccessToken();
    logger.clearLogs();
    setUser(null);
  }, []);

  const refreshUser = useCallback(async () => {
    const token = getAccessToken();
    if (!token) return;
    const request = ++profileRequest.current;
    try {
      const response = await apiClient.get<User>('/users/me');
      if (request === profileRequest.current && token === getAccessToken()) setUser(response.data);
    } catch (error) {
      if (request !== profileRequest.current || token !== getAccessToken()) return;
      const status = isAxiosError(error) ? error.response?.status : undefined;
      if (status === 401 || status === 403) logout();
      else throw error;
    }
  }, [logout]);

  useEffect(() => {
    let active = true;
    window.addEventListener(AUTH_EXPIRED_EVENT, logout);
    void refreshUser()
      .catch(error => logger.warn(LogCategory.SYSTEM, 'Could not validate session', error))
      .finally(() => { if (active) setIsLoading(false); });
    return () => {
      active = false;
      profileRequest.current++;
      window.removeEventListener(AUTH_EXPIRED_EVENT, logout);
    };
  }, [logout, refreshUser]);

  const login = async (token: string, rememberMe: boolean = false) => {
    const response = await apiClient.get('/users/me', { headers: { Authorization: `Bearer ${token}` } });
    profileRequest.current++;
    clearAccessToken();
    (rememberMe ? localStorage : sessionStorage).setItem('access_token', token);
    setUser(response.data);
  };

  return (
    <AuthContext.Provider value={{ user, isAuthenticated: !!user, isLoading, isAdmin: isAdmin(user), refreshUser, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};

