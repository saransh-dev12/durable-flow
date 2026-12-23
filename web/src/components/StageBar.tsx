import { stageLabel, stageTone } from "../format";

/** One bar split by stage. The counts next to it are the accessible form of the same data. */
export function StageBar({ stages, counts }: { stages: string[]; counts: Record<string, number> }) {
  const total = stages.reduce((sum, stage) => sum + (counts[stage] ?? 0), 0);
  let start = 0;
  return (
    <svg className="stage-bar" width="100%" height="8" aria-hidden="true" focusable="false">
      {stages.map((stage) => {
        const count = counts[stage] ?? 0;
        if (count === 0) {
          return null;
        }
        const x = start;
        start += (count / total) * 100;
        return (
          <rect key={stage} className={`fill-${stageTone(stage)}`} x={`${x}%`} y="-1" width={`${(count / total) * 100}%`} height="10">
            <title>{`${stageLabel(stage)}: ${count} of ${total}`}</title>
          </rect>
        );
      })}
    </svg>
  );
}
