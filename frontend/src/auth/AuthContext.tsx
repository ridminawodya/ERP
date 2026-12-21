import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, configureApi } from "../api/client";
import type { Me } from "../api/types";

export interface AuthState {
  status: "loading" | "anonymous" | "authenticated";
  user: Me | null;
  tenant: string | null;
  notice: string | null;
  login: (tenant: string, email: string, password: string) => Promise<void>;
  logout: (notice?: string) => void;
  can: (permission: string) => boolean;
}

export const AuthContext = createContext<AuthState | null>(null);

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}

const SESSION_KEY = "erp.session";
const LAST_TENANT_KEY = "erp.lastTenant";

interface Session { token: string; tenant: string }

function readSession(): Session | null {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    return raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    return null;
  }
}

export function lastTenant(): string {
  try {
    return localStorage.getItem(LAST_TENANT_KEY) ?? "";
  } catch {
    return "";
  }
}

/**
 * The access token lives in sessionStorage: it survives a page refresh but not a closed tab.
 * (A refresh-token flow with httpOnly cookies would be the next hardening step.)
 */
export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [session, setSession] = useState<Session | null>(readSession);
  const [user, setUser] = useState<Me | null>(null);
  const [status, setStatus] = useState<AuthState["status"]>(session ? "loading" : "anonymous");
  const [notice, setNotice] = useState<string | null>(null);

  const tokenRef = useRef<string | null>(session?.token ?? null);
  tokenRef.current = session?.token ?? null;

  const logout = useCallback(
    (message?: string) => {
      sessionStorage.removeItem(SESSION_KEY);
      tokenRef.current = null;
      setSession(null);
      setUser(null);
      setStatus("anonymous");
      setNotice(message ?? null);
      queryClient.clear();
    },
    [queryClient],
  );

  const logoutRef = useRef(logout);
  logoutRef.current = logout;
  configureApi({
    getToken: () => tokenRef.current,
    onUnauthorized: () => logoutRef.current("Your session expired. Please sign in again."),
  });

  useEffect(() => {
    if (!session) return;
    let cancelled = false;
    api
      .get<Me>("/auth/me")
      .then((me) => {
        if (cancelled) return;
        setUser(me);
        setStatus("authenticated");
      })
      .catch(() => {
        if (!cancelled) logoutRef.current();
      });
    return () => {
      cancelled = true;
    };
  }, [session]);

  const login = useCallback(async (tenant: string, email: string, password: string) => {
    const result = await api.post<{ access_token: string }>("/auth/login", { tenant, email, password });
    tokenRef.current = result.access_token;
    const next = { token: result.access_token, tenant };
    sessionStorage.setItem(SESSION_KEY, JSON.stringify(next));
    try {
      localStorage.setItem(LAST_TENANT_KEY, tenant);
    } catch {
      /* private mode: ignore */
    }
    setNotice(null);
    setStatus("loading");
    setSession(next);
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      status,
      user,
      tenant: session?.tenant ?? null,
      notice,
      login,
      logout,
      can: (permission) => user?.permissions.includes(permission) ?? false,
    }),
    [status, user, session, notice, login, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
