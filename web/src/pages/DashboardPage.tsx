import { useEffect, useState } from "react";

import { api } from "../api";
import { errorMessage, stageLabel } from "../format";
import type { Dashboard, Group } from "../types";

function GroupTable({ id, title, groups, stages }: { id: string; title: string; groups: Group[]; stages: string[] }) {
  const used = stages.filter((stage) => groups.some((group) => (group.stages[stage] ?? 0) > 0));
  return (
    <section aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      <div className="table-wrap" role="region" aria-labelledby={id} tabIndex={0}>
        <table>
          <caption className="visually-hidden">{title}: applications by stage</caption>
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Total</th>
              {used.map((stage) => (
                <th scope="col" key={stage}>
                  {stageLabel(stage)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {groups.length === 0 && (
              <tr>
                <td colSpan={used.length + 2}>No applications yet.</td>
              </tr>
            )}
            {groups.map((group) => (
              <tr key={group.key}>
                <th scope="row">{group.key}</th>
                <td>{group.total}</td>
                {used.map((stage) => (
                  <td key={stage}>{group.stages[stage] ?? 0}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function DashboardPage() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const body = await api.get<Dashboard>("/api/dashboard/pipeline");
        if (!cancelled) {
          setData(body);
          setError(null);
        }
      } catch (err) {
        if (!cancelled) {
          setError(errorMessage(err));
        }
      }
    }
    void load();
    const timer = window.setInterval(load, 10000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  return (
    <>
      <h1>Pipeline dashboard</h1>
      <p className="muted">Counts for the candidate application pipeline. Refreshes every 10 seconds.</p>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {!data && !error && <p role="status">Loading…</p>}
      {data && (
        <>
          <p className="summary-total">
            <span className="big-number">{data.total}</span> applications in total
          </p>
          <GroupTable id="by-university" title="By university" groups={data.by_university} stages={data.stages} />
          <GroupTable id="by-role" title="By role" groups={data.by_role} stages={data.stages} />
          <section aria-labelledby="by-stage">
            <h2 id="by-stage">By stage</h2>
            <ul className="plain-list">
              {data.by_stage.map((row) => (
                <li key={row.stage}>
                  {stageLabel(row.stage)}: <strong>{row.total}</strong>
                </li>
              ))}
              {data.by_stage.length === 0 && <li>No applications yet.</li>}
            </ul>
          </section>
        </>
      )}
    </>
  );
}
