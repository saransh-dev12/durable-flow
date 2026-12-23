import { useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router";

import { api } from "../api";
import { useSession } from "../session";
import { Brand } from "./Brand";

export function Layout() {
  const { user, setUser } = useSession();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [signingOut, setSigningOut] = useState(false);
  // A run's own page belongs to the Runs tab.
  const onRuns = pathname === "/" || pathname.startsWith("/runs/");

  async function signOut() {
    setSigningOut(true);
    try {
      await api.post("/api/auth/logout");
    } finally {
      setUser(null);
      setSigningOut(false);
      navigate("/login", { replace: true });
    }
  }

  return (
    <>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <header className="topbar">
        <div className="topbar-inner">
          <Link to="/" className="brand">
            <Brand />
          </Link>
          <nav className="tabs" aria-label="Main">
            <Link to="/" className={onRuns ? "active" : undefined} aria-current={onRuns ? "page" : undefined}>
              Runs
            </Link>
            <NavLink to="/dashboard">Pipeline</NavLink>
            {user?.role === "operator" && <NavLink to="/new">New run</NavLink>}
          </nav>
          <div className="account">
            <span className="account-name">{user?.username}</span>
            <span className="pill">{user?.role === "viewer" ? "read-only" : user?.role}</span>
            <button type="button" className="button button-small" onClick={signOut} disabled={signingOut}>
              {signingOut ? "Signing out…" : "Sign out"}
            </button>
          </div>
        </div>
      </header>
      <main id="main" className="page" tabIndex={-1}>
        <Outlet />
      </main>
    </>
  );
}
