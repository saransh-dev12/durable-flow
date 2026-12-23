import { useEffect, useState } from "react";
import { Link } from "react-router";

import { api } from "../api";
import { StageBar } from "../components/StageBar";
import { EmptyState, ErrorState, Skeleton } from "../components/States";
import { errorMessage, formatClock, stageLabel, stageTone } from "../format";
import type { Dashboard, Group } from "../types";

const HEADLINE_STAGES = ["review", "approved", "rejected", "invalid"];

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
    <section className="panel" aria-labelledby={id}>
      <div className="panel-head">
        <h2 id={id}>{title}</h2>
      </div>
      <div className="table-wrap" role="region" aria-label={`${title} table`} tabIndex={0}>
        <table className="group-table">
          <caption className="visually-hidden">{title}: applications by stage</caption>
          <thead>
            <tr>
              <th scope="col">{column}</th>
              <th scope="col" className="mix">
                Mix
              </th>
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
                <td className="mix">
                  <StageBar stages={stages} counts={group.stages} />
                </td>
                <td className="num">{group.total}</td>
                {stages.map((stage) => (
                  <td key={stage} className={group.stages[stage] ? "num" : "num muted"}>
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
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const body = await api.get<Dashboard>("/api/dashboard/pipeline");
        if (!cancelled) {
          setData(body);
          setError(null);
          setCheckedAt(new Date());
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
        <div>
          <h1>Pipeline dashboard</h1>
          <p className="page-sub">Where every candidate application stands. Refreshes every 10 seconds.</p>
        </div>
        {checkedAt && (
          <p className={error ? "live tone-bad" : "live tone-ok"}>
            {error ? "Not updating" : `Updated ${formatClock(checkedAt)}`}
          </p>
        )}
      </div>

      {error && data && (
        <p className="banner tone-bad" role="alert">
          {error}
        </p>
      )}
      {!data && !error && (
        <section className="panel">
          <Skeleton rows={8} label="Loading the dashboard…" />
        </section>
      )}
      {!data && error && (
        <section className="panel">
          <ErrorState title="Could not load the dashboard" message={error} onRetry={() => setReloadKey((key) => key + 1)} />
        </section>
      )}
      {data && data.total === 0 && (
        <section className="panel">
          <EmptyState title="No applications yet.">Counts appear here once an application pipeline run is started.</EmptyState>
        </section>
      )}

      {data && data.total > 0 && (
        <>
          <ul className="stats">
            <li className="panel">
              <Link to="/?workflow=application_pipeline">
                <span className="stat-label">Applications</span>
                <span className="stat-value">{data.total}</span>
              </Link>
            </li>
            {HEADLINE_STAGES.map((stage) => (
              <li className="panel" key={stage}>
                <Link to={`/?workflow=application_pipeline&stage=${stage}`}>
                  <span className={`stat-label status tone-${stageTone(stage)}`}>{stageLabel(stage)}</span>
                  <span className="stat-value">{counts[stage] ?? 0}</span>
                </Link>
              </li>
            ))}
          </ul>

          <section className="panel distribution" aria-labelledby="by-stage">
            <h2 id="by-stage">By stage</h2>
            <StageBar stages={used} counts={counts} />
            <ul className="legend">
              {used.map((stage) => (
                <li key={stage}>
                  <span className={`swatch bg-${stageTone(stage)}`} aria-hidden="true" />
                  <Link to={`/?workflow=application_pipeline&stage=${stage}`}>{stageLabel(stage)}</Link>
                  <strong>{counts[stage]}</strong>
                  <span className="muted">{Math.round(((counts[stage] ?? 0) / data.total) * 100)}%</span>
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
