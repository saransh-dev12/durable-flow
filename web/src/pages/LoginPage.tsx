import { useEffect, useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { ApiError, api } from "../api";
import { Brand } from "../components/Brand";
import { RunLanes } from "../components/RunLanes";
import { errorMessage } from "../format";
import recorded from "../recorded-run.json";
import { useSession } from "../session";
import type { DemoViewer, SessionUser } from "../types";

type Source = "demo" | "form";


export function LoginPage() {
  const { user, setUser } = useSession();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? "/";

  // undefined while the sign-in config is loading; null when there is no public demo account.
  const [demo, setDemo] = useState<DemoViewer | null | undefined>(undefined);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<{ source: Source; message: string } | null>(null);
  const [submitting, setSubmitting] = useState<Source | null>(null);

  useEffect(() => {
    api
      .get<{ demo_viewer: DemoViewer | null }>("/api/auth/config")
      .then((body) => setDemo(body.demo_viewer))
      .catch(() => setDemo(null));
  }, []);

  if (user) {
    return <Navigate to={from} replace />;
  }

  async function signIn(source: Source, credentials: { username: string; password: string }) {
    setError(null);
    setSubmitting(source);
    try {
      const body = await api.post<{ user: SessionUser }>("/api/auth/login", credentials);
      setUser(body.user);
      navigate(from, { replace: true });
    } catch (err) {
      const message =
        err instanceof ApiError && err.status === 401 ? "That username or password is not correct." : errorMessage(err);
      setError({ source, message });
    } finally {
      setSubmitting(null);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void signIn("form", { username, password });
  }

  const form = (
    <form className="signin-form" onSubmit={submit} aria-describedby={error?.source === "form" ? "login-error" : undefined}>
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
      <button type="submit" className="button" disabled={submitting !== null}>
        {submitting === "form" ? "Signing in…" : "Sign in"}
      </button>
      {error?.source === "form" && (
        <p id="login-error" className="banner tone-bad" role="alert">
          {error.message}
        </p>
      )}
    </form>
  );

  return (
    <main className="signin">
      <header className="signin-bar">
        <Brand />
        <a href="https://github.com/saransh-dev12/durable-flow" target="_blank" rel="noreferrer">
          Source on GitHub
        </a>
      </header>

      <div className="signin-body">
      <div className="signin-head">
        <div>
          <h1>A durable workflow engine on PostgreSQL.</h1>
          <p className="lead">Leases, fencing and retries let a run finish even when its worker dies.</p>
        </div>

        <section className="signin-entry" aria-label="Open the console">
          {demo === undefined && <div className="skeleton-block" aria-hidden="true" />}
          {demo && (
            <>
              <button
                type="button"
                className="button button-primary button-large"
                disabled={submitting !== null}
                onClick={() => void signIn("demo", { username: demo.username, password: demo.password })}
              >
                {submitting === "demo" ? "Opening console…" : "Explore as viewer"}
              </button>
              <p className="signin-hint">
                Read-only. <code>{demo.username}</code> / <code>{demo.password}</code>
              </p>
              {error?.source === "demo" && (
                <p className="banner tone-bad" role="alert">
                  {error.message}
                </p>
              )}
              <details className="signin-other">
                <summary>Sign in with another account</summary>
                {form}
              </details>
            </>
          )}
          {demo === null && form}
        </section>
      </div>

      <figure className="sheet">
        <figcaption className="sheet-head">
          <h2>A worker died mid-step. Another took over.</h2>
          {/* A real run from the public deployment, saved so it can be drawn without a session. */}
          <span className="muted">
            recorded run <span className="mono">{recorded.id.slice(0, 8)}</span>
          </span>
        </figcaption>
        <RunLanes tasks={recorded.tasks} attempts={recorded.attempts} events={recorded.events} tall />
      </figure>
      </div>
    </main>
  );
}
