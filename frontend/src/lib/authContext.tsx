"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import {
  apiLogin,
  apiLogout,
  apiMe,
  apiRefresh,
  apiRegister,
  AuthApiError,
  UserOut,
} from "@/lib/authApi";

const AUTH_STORAGE_KEY = "smartcampus.auth";

interface AuthState {
  user: UserOut | null;
  accessToken: string | null;
  refreshToken: string | null;
}

interface AuthContextValue extends AuthState {
  login: (email: string, password: string) => Promise<UserOut>;
  register: (
    email: string,
    fullName: string,
    password: string,
    preferredLanguage?: string,
  ) => Promise<UserOut>;
  logout: () => Promise<void>;
  withFreshToken: <T>(fn: (token: string) => Promise<T>) => Promise<T>;
  isLoading: boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<AuthState>({
    user: null,
    accessToken: null,
    refreshToken: null,
  });
  const [isLoading, setIsLoading] = useState(true);
  // Single-flight refresh mutex: concurrent 401s share one rotation call so
  // backend reuse detection never falsely revokes the active session.
  const refreshPromiseRef = useRef<Promise<string> | null>(null);

  const persist = useCallback((next: AuthState) => {
    setState(next);
    if (next.accessToken && next.user) {
      localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(next));
    } else {
      localStorage.removeItem(AUTH_STORAGE_KEY);
    }
  }, []);

  useEffect(() => {
    let active = true;
    async function restore() {
      try {
        const raw = localStorage.getItem(AUTH_STORAGE_KEY);
        if (!raw) return;
        const parsed = JSON.parse(raw) as AuthState;
        if (!parsed.accessToken) return;
        try {
          const user = await apiMe(parsed.accessToken);
          if (active) {
            persist({
              user,
              accessToken: parsed.accessToken,
              refreshToken: parsed.refreshToken ?? null,
            });
          }
        } catch {
          if (parsed.refreshToken) {
            const refreshed = await apiRefresh(parsed.refreshToken);
            if (active) {
              persist({
                user: refreshed.user,
                accessToken: refreshed.access_token,
                refreshToken: refreshed.refresh_token,
              });
            }
          } else {
            localStorage.removeItem(AUTH_STORAGE_KEY);
          }
        }
      } catch {
        localStorage.removeItem(AUTH_STORAGE_KEY);
      } finally {
        if (active) setIsLoading(false);
      }
    }
    restore();
    return () => {
      active = false;
    };
  }, [persist]);

  const login = useCallback(
    async (email: string, password: string) => {
      const res = await apiLogin(email, password);
      persist({
        user: res.user,
        accessToken: res.access_token,
        refreshToken: res.refresh_token,
      });
      return res.user;
    },
    [persist],
  );

  const register = useCallback(
    async (
      email: string,
      fullName: string,
      password: string,
      preferredLanguage?: string,
    ) => {
      const res = await apiRegister(email, fullName, password, preferredLanguage);
      persist({
        user: res.user,
        accessToken: res.access_token,
        refreshToken: res.refresh_token,
      });
      return res.user;
    },
    [persist],
  );

  const logout = useCallback(async () => {
    const rt = state.refreshToken;
    persist({ user: null, accessToken: null, refreshToken: null });
    if (rt) {
      await apiLogout(rt).catch(() => undefined);
    }
  }, [persist, state.refreshToken]);

  const withFreshToken = useCallback(
    async <T,>(fn: (token: string) => Promise<T>): Promise<T> => {
      if (!state.accessToken) {
        throw new AuthApiError("Authentification requise.", 401);
      }
      try {
        return await fn(state.accessToken);
      } catch (err) {
        if (
          err instanceof AuthApiError &&
          err.status === 401 &&
          state.refreshToken
        ) {
          try {
            if (!refreshPromiseRef.current) {
              const rt = state.refreshToken;
              refreshPromiseRef.current = apiRefresh(rt)
                .then((refreshed) => {
                  persist({
                    user: refreshed.user,
                    accessToken: refreshed.access_token,
                    refreshToken: refreshed.refresh_token,
                  });
                  return refreshed.access_token;
                })
                .finally(() => {
                  refreshPromiseRef.current = null;
                });
            }
            const nextToken = await refreshPromiseRef.current;
            return await fn(nextToken);
          } catch {
            persist({ user: null, accessToken: null, refreshToken: null });
            throw err;
          }
        }
        throw err;
      }
    },
    [persist, state.accessToken, state.refreshToken],
  );

  const value = useMemo(
    () => ({
      ...state,
      login,
      register,
      logout,
      withFreshToken,
      isLoading,
    }),
    [state, login, register, logout, withFreshToken, isLoading],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
