import { useEffect, useState } from "react";
import { Link } from "react-router";

import { api } from "../api";
import { StageBar } from "../components/StageBar";
import { EmptyState, ErrorState, Skeleton } from "../components/States";
import { errorMessage, stageLabel, stageTone } from "../format";
import type { Dashboard, Group } from "../types";

function GroupTable({
  id,
  title,
  column,
  param,
  groups,
  stages,
}: {
  id: string;
  title: string;
  column: string;
  param: "university" | "role";
  groups: Group[];
  stages: string[];
}) {
  return (
    <section className="sheet" aria-labelledby={id}>
      <div className="sheet-head">
        <h2 id={id}>{title}</h2>
      </div>
      <div className="table-wrap" role="region" aria-label={`${title} table`} tabIndex={0}>
        <table className="group-table">
          <caption className="visually-hidden">{title}: applications by stage</caption>
          <thead>
            <tr>
              <th scope="col">{column}</th>
              <th scope="col" className="num">
                Total
              </th>
              {stages.map((stage) => (
                <th scope="col" className="num" key={stage}>
                  {stageLabel(stage)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {groups.map((group) => (
              <tr key={group.key}>
                <th scope="row">
                  <Link to={`/?${param}=${encodeURIComponent(group.key)}`}>{group.key}</Link>
                </th>
                <td className="num" data-label="Total">
                  {group.total}
                </td>
                {stages.map((stage) => (
                  <td key={stage} className={group.stages[stage] ? "num" : "num muted"} data-label={stageLabel(stage)}>
                    {group.stages[stage] ?? 0}
                  </td>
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
  const [reloadKey, setReloadKey] = useState(0);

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
  }, [reloadKey]);

  const counts = Object.fromEntries((data?.by_stage ?? []).map((row) => [row.stage, row.total]));
  const used = (data?.stages ?? []).filter((stage) => (counts[stage] ?? 0) > 0);

  return (
    <>
      <div className="page-head">
        <h1>Pipeline</h1>
        <p className="muted">Each application is one workflow run. Refreshes every 10&nbsp;s.</p>
      </div>

      {error && data && (
        <p className="banner tone-bad" role="alert">
          {error}
        </p>
      )}
      {!data && !error && (
        <section className="sheet">
          <Skeleton rows={8} label="Loading the dashboard…" />
        </section>
      )}
      {!data && error && (
        <section className="sheet">
          <ErrorState title="Could not load the dashboard" message={error} onRetry={() => setReloadKey((key) => key + 1)} />
        </section>
      )}
      {data && data.total === 0 && (
        <section className="sheet">
          <EmptyState title="No applications yet.">Counts appear here once an application pipeline run is started.</EmptyState>
        </section>
      )}

      {data && data.total > 0 && (
        <>
          <section className="sheet" aria-labelledby="by-stage">
            <h2 id="by-stage" className="visually-hidden">
              By stage
            </h2>
            <StageBar stages={used} counts={counts} />
            <ul className="stats">
              <li>
                <Link to="/?workflow=application_pipeline">
                  <span className="stat-value">{data.total}</span>
                  <span className="stat-label">Applications</span>
                </Link>
              </li>
              {used.map((stage) => (
                <li key={stage}>
                  <Link to={`/?workflow=application_pipeline&stage=${stage}`}>
                    <span className="stat-value">{counts[stage]}</span>
                    <span className="stat-label">
                      <span className={`swatch bg-${stageTone(stage)}`} aria-hidden="true" />
                      {stageLabel(stage)}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>

          <GroupTable id="by-university" title="By university" column="University" param="university" groups={data.by_university} stages={used} />
          <GroupTable id="by-role" title="By role" column="Role" param="role" groups={data.by_role} stages={used} />
        </>
      )}
    </>
  );
}
