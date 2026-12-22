"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { api, getToken, setToken, setUnauthorizedHandler } from "./api";
import type { Profile, User } from "./types";

interface AuthState {
  user: User | null;
  ready: boolean; // false until the stored token has been checked
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string, profile: Partial<Profile>) => Promise<void>;
  logout: () => void;
  setUser: (user: User) => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  // Without a stored token there is nothing to check. (Not rendered directly, so SSR/client can differ.)
  const [ready, setReady] = useState(() => typeof window !== "undefined" && !getToken());

  const logout = useCallback(() => {
    setToken(null);
    setUser(null);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(logout);
    if (!getToken()) return () => setUnauthorizedHandler(null);
    api
      .me()
      .then(setUser)
      .catch(() => logout())
      .finally(() => setReady(true));
    return () => setUnauthorizedHandler(null);
  }, [logout]);

  const login = useCallback(async (email: string, password: string) => {
    const res = await api.login(email, password);
    setToken(res.access_token);
    setUser(res.user);
  }, []);

  const signup = useCallback(async (email: string, password: string, profile: Partial<Profile>) => {
    const res = await api.signup(email, password, profile);
    setToken(res.access_token);
    setUser(res.user);
  }, []);

  const value = useMemo(() => ({ user, ready, login, signup, logout, setUser }), [user, ready, login, signup, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}

/** For pages that need a signed-in user: redirects to /login otherwise. */
export function useRequireUser(): User | null {
  const { user, ready } = useAuth();
  const router = useRouter();
  useEffect(() => {
    if (ready && !user) router.replace("/login");
  }, [ready, user, router]);
  return user;
}
