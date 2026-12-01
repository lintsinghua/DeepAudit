import { createContext, useCallback, useContext, useState, useEffect, ReactNode } from 'react';
import { isAxiosError } from 'axios';
import { apiClient, AUTH_EXPIRED_EVENT, clearAccessToken, getAccessToken } from '../api/serverClient';
import { logger, LogCategory } from '../utils/logger';

interface User {
  id: string;
  email: string;
  full_name: string;
  role: string;
  is_superuser: boolean;
  avatar_url?: string;
}

interface AuthContextType {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  login: (token: string, rememberMe?: boolean) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider = ({ children }: { children: ReactNode }) => {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  const logout = useCallback(() => {
    clearAccessToken();
    logger.clearLogs();
    setUser(null);
  }, []);

  useEffect(() => {
    let active = true;
    window.addEventListener(AUTH_EXPIRED_EVENT, logout);
    const checkAuth = async () => {
      const token = getAccessToken();
      if (token) {
        try {
          const response = await apiClient.get('/users/me');
          if (active && token === getAccessToken()) setUser(response.data);
        } catch (error) {
          if (active && token === getAccessToken()) {
            const status = isAxiosError(error) ? error.response?.status : undefined;
            if (status === 401 || status === 403) logout();
            else logger.warn(LogCategory.SYSTEM, 'Could not validate session', error);
          }
        }
      }
      if (active) setIsLoading(false);
    };

    void checkAuth();
    return () => {
      active = false;
      window.removeEventListener(AUTH_EXPIRED_EVENT, logout);
    };
  }, [logout]);

  const login = async (token: string, rememberMe: boolean = false) => {
    const response = await apiClient.get('/users/me', { headers: { Authorization: `Bearer ${token}` } });
    clearAccessToken();
    (rememberMe ? localStorage : sessionStorage).setItem('access_token', token);
    setUser(response.data);
  };

  return (
    <AuthContext.Provider value={{ user, isAuthenticated: !!user, isLoading, login, logout }}>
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

