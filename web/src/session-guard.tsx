import { Navigate, Outlet, useLocation } from "react-router";

import { Skeleton } from "./components/States";
import { useSession } from "./session";

/** Sends visitors without a session to the sign-in page, remembering where they were going. */
export function RequireSignIn() {
  const { user, loaded } = useSession();
  const location = useLocation();
  if (!loaded) {
    return (
      <div className="page">
        <Skeleton rows={6} label="Checking your session…" />
      </div>
    );
  }
  if (!user) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  return <Outlet />;
}
