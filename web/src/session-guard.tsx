import { Navigate, Outlet, useLocation } from "react-router";

import { useSession } from "./session";

/** Sends visitors without a session to the sign-in page, remembering where they were going. */
export function RequireSignIn() {
  const { user, loaded } = useSession();
  const location = useLocation();
  if (!loaded) {
    return <p className="muted" role="status">Checking your session…</p>;
  }
  if (!user) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  return <Outlet />;
}
