import { useEffect, useRef, useState, type FormEvent, type InputHTMLAttributes } from "react";
import { useNavigate } from "react-router";

import { api, ApiError } from "../api";
import { EmptyState } from "../components/States";
import { errorMessage, newIdempotencyKey } from "../format";
import { useSession } from "../session";
import type { WorkflowInfo } from "../types";

const UNIVERSITIES = ["Northfield University", "Riverbend Institute", "Lakeside College", "Hillcrest Tech"];
const ROLES = ["backend", "data", "frontend", "platform"];

const JSON_DEFAULTS: Record<string, string> = {
  bench_chain: JSON.stringify({ tag: "manual" }, null, 2),
  fault_demo: JSON.stringify(
    { mode: "transient", failing_attempts: 2, hang_attempts: 1, hold_seconds: 30, sleep_seconds: 1 },
    null,
    2,
  ),
};

interface ApplicationForm {
  candidateRef: string;
  university: string;
  role: string;
  graduationYear: string;
  cgpa: string;
  skills: string;
  filename: string;
  sizeBytes: string;
  pages: string;
  sha256: string;
}

interface PendingSubmit {
  body: string;
  key: string;
}

function blankApplication(): ApplicationForm {
  const digest = Array.from(crypto.getRandomValues(new Uint8Array(32)), (b) => b.toString(16).padStart(2, "0")).join("");
  return {
    candidateRef: "cand-0100",
    university: UNIVERSITIES[0] ?? "",
    role: "backend",
    graduationYear: "2027",
    cgpa: "8.4",
    skills: "python, sql, django, postgresql",
    filename: "cv.pdf",
    sizeBytes: "800000",
    pages: "2",
    sha256: digest,
  };
}

function applicationInput(form: ApplicationForm) {
  return {
    candidate_ref: form.candidateRef.trim(),
    university: form.university,
    role: form.role,
    graduation_year: Number(form.graduationYear),
    cgpa: Number(form.cgpa),
    skills: form.skills
      .split(",")
      .map((skill) => skill.trim())
      .filter(Boolean),
    resume: {
      filename: form.filename.trim(),
      size_bytes: Number(form.sizeBytes),
      pages: Number(form.pages),
      sha256: form.sha256.trim(),
    },
  };
}

// The server refuses one idempotency key used with two different payloads. So a key belongs to one
// payload: an unchanged payload keeps its key when it is submitted again, a changed one gets a new key.
function keyFor(pending: PendingSubmit | null, body: string): PendingSubmit {
  return pending && pending.body === body ? pending : { body, key: newIdempotencyKey() };
}

export function NewRunPage() {
  const navigate = useNavigate();
  const { user } = useSession();
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [workflow, setWorkflow] = useState("application_pipeline");
  const [application, setApplication] = useState<ApplicationForm>(blankApplication);
  const [json, setJson] = useState("{}");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const pendingRef = useRef<PendingSubmit | null>(null);

  useEffect(() => {
    api
      .get<{ workflows: WorkflowInfo[] }>("/api/workflows")
      .then((body) => setWorkflows(body.workflows))
      .catch((err: unknown) => setLoadError(errorMessage(err)));
  }, []);

  function changeWorkflow(name: string) {
    setWorkflow(name);
    setJson(JSON_DEFAULTS[name] ?? "{}");
    setError(null);
  }

  function field(key: keyof ApplicationForm, label: string, props: InputHTMLAttributes<HTMLInputElement> = {}) {
    const id = `app-${key}`;
    return (
      <div className="field" key={key}>
        <label htmlFor={id}>{label}</label>
        <input
          id={id}
          value={application[key]}
          onChange={(e) => setApplication((previous) => ({ ...previous, [key]: e.target.value }))}
          {...props}
        />
      </div>
    );
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    let input: unknown;
    try {
      input = workflow === "application_pipeline" ? applicationInput(application) : JSON.parse(json);
    } catch {
      setError("The input is not valid JSON. Check the braces and quotes.");
      return;
    }
    const body = JSON.stringify({ workflow, input });
    const pending = keyFor(pendingRef.current, body);
    pendingRef.current = pending;
    setSubmitting(true);
    try {
      const run = await api.post<{ id: string }>("/api/runs", { workflow, input }, { "Idempotency-Key": pending.key });
      pendingRef.current = null;
      navigate(`/runs/${run.id}`);
    } catch (err) {
      // A 4xx answer means the server created no run, so the next submit may use a new key. Any other
      // failure (a dropped connection, a 5xx) may have created the run, so the key is kept and a retry
      // returns that run instead of starting a second one.
      if (err instanceof ApiError && err.status < 500) {
        pendingRef.current = null;
      }
      setError(errorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  if (user?.role !== "operator") {
    return (
      <>
        <div className="page-head">
          <h1>New run</h1>
        </div>
        <section className="panel">
          <EmptyState title="Only operators can start runs.">
            You are signed in as a viewer, which allows read-only access.
          </EmptyState>
        </section>
      </>
    );
  }

  const isPipeline = workflow === "application_pipeline";
  const selected = workflows.find((item) => item.name === workflow);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>New run</h1>
          <p className="page-sub">
            If a submit fails because the connection dropped, submitting the same form again returns the run that was
            already started instead of starting a second one.
          </p>
        </div>
      </div>
      {loadError && (
        <p className="banner tone-bad" role="alert">
          Could not load the workflows: {loadError}
        </p>
      )}
      <div className="detail-grid">
      <form className="panel panel-body stack" onSubmit={submit}>
        <div className="field">
          <label htmlFor="workflow">Workflow</label>
          <select id="workflow" value={workflow} onChange={(e) => changeWorkflow(e.target.value)}>
            {workflows.map((item) => (
              <option key={item.name} value={item.name}>
                {item.name} (version {item.version})
              </option>
            ))}
            {workflows.length === 0 && <option value={workflow}>{workflow}</option>}
          </select>
        </div>

        {isPipeline ? (
          <fieldset className="form-grid">
            <legend>Candidate application</legend>
            {field("candidateRef", "Candidate reference", { required: true })}
            <div className="field">
              <label htmlFor="app-university">University</label>
              <select
                id="app-university"
                value={application.university}
                onChange={(e) => setApplication({ ...application, university: e.target.value })}
              >
                {UNIVERSITIES.map((item) => (
                  <option key={item}>{item}</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="app-role">Role</label>
              <select id="app-role" value={application.role} onChange={(e) => setApplication({ ...application, role: e.target.value })}>
                {ROLES.map((item) => (
                  <option key={item}>{item}</option>
                ))}
              </select>
            </div>
            {field("graduationYear", "Graduation year", { type: "number", step: 1 })}
            {field("cgpa", "CGPA (out of 10)", { type: "number", step: "0.01", min: 0, max: 10 })}
            <div className="field wide">
              <label htmlFor="app-skills">Skills (comma-separated)</label>
              <input id="app-skills" value={application.skills} onChange={(e) => setApplication({ ...application, skills: e.target.value })} />
            </div>
            {field("filename", "Resume file name")}
            {field("sizeBytes", "Resume size in bytes", { type: "number", min: 0, step: 1 })}
            {field("pages", "Resume pages", { type: "number", min: 1, step: 1 })}
            <div className="field wide">
              <label htmlFor="app-sha256">Resume SHA-256 (64 lowercase hex characters)</label>
              <input
                id="app-sha256"
                className="mono"
                value={application.sha256}
                onChange={(e) => setApplication({ ...application, sha256: e.target.value })}
              />
            </div>
          </fieldset>
        ) : (
          <div className="field">
            <label htmlFor="input-json">Input (JSON)</label>
            <textarea id="input-json" rows={10} className="mono" value={json} onChange={(e) => setJson(e.target.value)} />
          </div>
        )}

        {error && (
          <p className="banner tone-bad" role="alert">
            {error}
          </p>
        )}
        <div>
          <button type="submit" className="button button-primary" disabled={submitting}>
            {submitting ? "Starting…" : "Start run"}
          </button>
        </div>
      </form>
      {selected && (
        <aside className="panel detail-side" aria-labelledby="workflow-heading">
          <div className="panel-head">
            <h2 id="workflow-heading">Steps in this workflow</h2>
          </div>
          <div className="panel-body">
            <p className="muted">{selected.description}</p>
            <ul className="step-list">
              {selected.steps.map((step) => (
                <li key={step.name}>
                  <span>{step.name}</span>
                  <span className="muted">{step.kind}</span>
                </li>
              ))}
            </ul>
          </div>
        </aside>
      )}
      </div>
    </>
  );
}
