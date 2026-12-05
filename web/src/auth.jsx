import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { get, post, setUnauthorizedHandler, tokenStore } from "./api";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);

  const logout = useCallback(() => {
    tokenStore.set(null); setUser(null);
    navigator.serviceWorker?.controller?.postMessage("clear-data");   // forget saved pages on this device
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(logout);
    if (!tokenStore.get()) { setReady(true); return; }
    get("/auth/me").then(setUser).catch(() => tokenStore.set(null)).finally(() => setReady(true));
  }, [logout]);

  const login = async (email, password) => {
    const res = await post("/auth/login", { email, password });
    tokenStore.set(res.access_token);
    setUser(res.user);
  };

  const can = (...roles) => !!user && roles.includes(user.role);

  return <AuthContext.Provider value={{ user, ready, login, logout, can }}>{children}</AuthContext.Provider>;
}

export const useAuth = () => useContext(AuthContext);
export const STAFF = ["admin", "manager"];
