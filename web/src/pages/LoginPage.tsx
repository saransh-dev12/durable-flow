import { useEffect, useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { ApiError, api } from "../api";
import { errorMessage } from "../format";
import { useSession } from "../session";
import type { DemoViewer, SessionUser } from "../types";

export function LoginPage() {
  const { user, setUser } = useSession();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? "/";

  const [demo, setDemo] = useState<DemoViewer | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    api
      .get<{ demo_viewer: DemoViewer | null }>("/api/auth/config")
      .then((body) => setDemo(body.demo_viewer))
      .catch(() => setDemo(null));
  }, []);

  if (user) {
    return <Navigate to={from} replace />;
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const body = await api.post<{ user: SessionUser }>("/api/auth/login", { username, password });
      setUser(body.user);
      navigate(from, { replace: true });
    } catch (err) {
      setError(err instanceof ApiError && err.status === 401 ? "That username or password is not correct." : errorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="page narrow">
      <h1>Sign in</h1>
      <p>
        Viewers can read every run. Operators can also approve or reject applications, cancel runs
        and replay dead-lettered runs.
      </p>

      {demo && (
        <section className="notice" aria-labelledby="demo-heading">
          <h2 id="demo-heading">Public demo viewer</h2>
          <p>
            This account is read-only. Username <code>{demo.username}</code>, password{" "}
            <code>{demo.password}</code>.
          </p>
          <button
            type="button"
            className="button"
            onClick={() => {
              setUsername(demo.username);
              setPassword(demo.password);
            }}
          >
            Fill in the demo credentials
          </button>
        </section>
      )}

      <form className="stack" onSubmit={submit} aria-describedby={error ? "login-error" : undefined}>
        <div className="field">
          <label htmlFor="username">Username</label>
          <input
            id="username"
            name="username"
            autoComplete="username"
            required
            value={username}
            onChange={(event) => setUsername(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="password">Password</label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </div>
        {error && (
          <p id="login-error" className="form-error" role="alert">
            {error}
          </p>
        )}
        <div>
          <button type="submit" className="button button-primary" disabled={submitting}>
            {submitting ? "Signing in…" : "Sign in"}
          </button>
        </div>
      </form>
    </main>
  );
}
