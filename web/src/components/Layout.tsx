import { useState } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router";

import { api } from "../api";
import { useSession } from "../session";

export function Layout() {
  const { user, setUser } = useSession();
  const navigate = useNavigate();
  const [signingOut, setSigningOut] = useState(false);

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
      <header className="site-header">
        <div className="site-header-inner">
          <Link to="/" className="brand">
            Durable Flow
          </Link>
          <nav aria-label="Main">
            <ul className="nav-list">
              <li>
                <NavLink to="/" end>
                  Runs
                </NavLink>
              </li>
              <li>
                <NavLink to="/dashboard">Pipeline dashboard</NavLink>
              </li>
              {user?.role === "operator" && (
                <li>
                  <NavLink to="/new">New run</NavLink>
                </li>
              )}
            </ul>
          </nav>
          <div className="account">
            <span>
              Signed in as <strong>{user?.username}</strong> ({user?.role})
            </span>
            <button type="button" className="button" onClick={signOut} disabled={signingOut}>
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
