import { useEffect, useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { ApiError, api } from "../api";
import { Brand } from "../components/Brand";
import { errorMessage, type Tone } from "../format";
import { useSession } from "../session";
import type { DemoViewer, SessionUser } from "../types";

// An example of the events the engine records when a worker dies mid-step. It is drawn, not fetched.
const EXAMPLE: { tone: Tone; event: string; detail: string }[] = [
  { tone: "muted", event: "Attempt started", detail: "worker-1 · fence 1" },
  { tone: "bad", event: "Lease expired; work reclaimed", detail: "worker-1 stopped responding" },
  { tone: "muted", event: "Attempt started", detail: "worker-2 · fence 2" },
  { tone: "bad", event: "Stale commit rejected", detail: "worker-1 came back with fence 1" },
  { tone: "ok", event: "Step succeeded", detail: "worker-2 · committed once" },
];

const FEATURES = [
  { title: "Leases and fencing", text: "A dead worker's step is reclaimed, and its late write is refused." },
  { title: "Retries and replay", text: "Failures retry with backoff. Dead-lettered runs can be replayed." },
  { title: "Timers and approvals", text: "A run can wait days for a reviewer without holding a worker." },
];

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

  return (
    <main className="signin">
      <div className="signin-grid">
        <div className="signin-intro">
          <p className="signin-brand">
            <Brand />
          </p>
          <h1 className="hero">Workflows that survive a crash.</h1>
          <p className="lead">
            A workflow engine that keeps every run, retry and timer in PostgreSQL. This console shows what happened to
            each one, step by step.
          </p>
        </div>

        <section className="panel signin-card" aria-labelledby="signin-heading">
          <h2 id="signin-heading">Open the console</h2>

          {demo === undefined && <div className="skeleton-block" aria-hidden="true" />}
          {demo && (
            <div className="signin-demo">
              <p className="muted">Demo runs, their timelines and the pipeline dashboard. Read-only, no sign-up.</p>
              <button
                type="button"
                className="button button-primary button-large"
                disabled={submitting !== null}
                onClick={() => void signIn("demo", { username: demo.username, password: demo.password })}
              >
                {submitting === "demo" ? "Opening console…" : "Explore as viewer"}
              </button>
              <p className="signin-hint">
                Signs in as <code>{demo.username}</code> with password <code>{demo.password}</code>
              </p>
              {error?.source === "demo" && (
                <p className="banner tone-bad" role="alert">
                  {error.message}
                </p>
              )}
              <p className="divider">
                <span>or use your own account</span>
              </p>
            </div>
          )}

          <form className="stack" onSubmit={submit} aria-describedby={error?.source === "form" ? "login-error" : undefined}>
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
            {error?.source === "form" && (
              <p id="login-error" className="banner tone-bad" role="alert">
                {error.message}
              </p>
            )}
            <button
              type="submit"
              className={demo === null ? "button button-primary" : "button"}
              disabled={submitting !== null}
            >
              {submitting === "form" ? "Signing in…" : "Sign in"}
            </button>
          </form>
          <p className="signin-hint">Operators can also approve applications, cancel runs and replay failed ones.</p>
        </section>

        <div className="signin-proof">
          <figure className="panel example">
            <figcaption>
              <span>How a run survives a crash</span>
              <span className="muted">Example</span>
            </figcaption>
            <ol className="timeline compact">
              {EXAMPLE.map((row, index) => (
                <li key={index} className={`tone-${row.tone}`}>
                  <span className="timeline-title">{row.event}</span>
                  <span className="timeline-detail">{row.detail}</span>
                </li>
              ))}
            </ol>
          </figure>
          <ul className="features">
            {FEATURES.map((feature) => (
              <li key={feature.title}>
                <strong>{feature.title}</strong>
                <span>{feature.text}</span>
              </li>
            ))}
          </ul>
          <p className="signin-source">
            <a href="https://github.com/saransh-dev12/durable-flow" target="_blank" rel="noreferrer">
              Source on GitHub
            </a>
          </p>
        </div>
      </div>
    </main>
  );
}
