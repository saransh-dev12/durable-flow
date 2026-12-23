import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { ApiError, api } from "./api";
import type { SessionUser } from "./types";

interface SessionState {
  user: SessionUser | null;
  loaded: boolean;
  setUser: (user: SessionUser | null) => void;
}

const SessionContext = createContext<SessionState | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<SessionUser | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .get<{ user: SessionUser }>("/api/auth/me")
      .then((body) => !cancelled && setUser(body.user))
      .catch((error: unknown) => {
        if (!cancelled && !(error instanceof ApiError && error.status === 401)) {
          setUser(null);
        }
      })
      .finally(() => !cancelled && setLoaded(true));
    return () => {
      cancelled = true;
    };
  }, []);

  const update = useCallback((next: SessionUser | null) => setUser(next), []);
  const value = useMemo(() => ({ user, loaded, setUser: update }), [user, loaded, update]);
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionState {
  const value = useContext(SessionContext);
  if (!value) {
    throw new Error("useSession must be used inside SessionProvider");
  }
  return value;
}
