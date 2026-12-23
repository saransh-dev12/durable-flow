import { useId, useLayoutEffect, useRef, useState } from "react";

import { formatSpan } from "../format";

export interface LaneTask {
  id: number;
  step: string;
  kind: string;
}

export interface LaneAttempt {
  id: number;
  task_id: number;
  number: number;
  fence: number;
  worker_id: string;
  outcome: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface LaneEvent {
  seq: number;
  type: string;
  task_id: number | null;
  data: Record<string, unknown>;
  created_at: string | null;
}

interface Props {
  tasks: LaneTask[];
  attempts: LaneAttempt[];
  events: LaneEvent[];
  /** Taller lanes, for when the drawing is the page's subject. */
  tall?: boolean;
}

/** Something that occupies a lane for a stretch of time: an attempt on a worker, or a wait on nobody. */
interface Span {
  key: string;
  lane: string;
  start: number;
  end: number;
  tone: string;
  long: string;
  short: string;
  title: string;
  open: boolean;
  attempt?: LaneAttempt;
}

const NOBODY = "no worker";
// Below this width the lane names move above their lanes and bars carry only the fence number.
const NARROW = 640;
const GUTTER = 128;
const CHAR = 7.8;
const EXPIRED = " · lease expired";

const OUTCOME_WORDS: Record<string, string> = {
  running: "running",
  succeeded: "committed",
  failed: "failed",
  permanent_failure: "failed permanently",
  lease_expired: "lease expired",
  cancelled: "cancelled",
};

const at = (iso: string | null): number | null => (iso ? Date.parse(iso) : null);

function shortWorker(id: string): string {
  return id.length > 16 ? `…${id.slice(-15)}` : id;
}

function buildSpans({ tasks, attempts, events }: Props): { spans: Span[]; first: number } {
  const taskById = new Map(tasks.map((task) => [task.id, task]));
  const instants: number[] = [];
  for (const event of events) {
    const time = at(event.created_at);
    if (time !== null) instants.push(time);
  }
  for (const attempt of attempts) {
    for (const time of [at(attempt.started_at), at(attempt.finished_at)]) {
      if (time !== null) instants.push(time);
    }
  }
  if (instants.length === 0) return { spans: [], first: 0 };
  const first = Math.min(...instants);
  // Anything still open runs a moment past the newest thing on record, so it has a width.
  const edge = Math.max(...instants) + 1000;

  const spans: Span[] = [];
  for (const attempt of attempts) {
    const start = at(attempt.started_at);
    if (start === null) continue;
    const end = at(attempt.finished_at);
    const step = taskById.get(attempt.task_id)?.step ?? String(attempt.task_id);
    const words = OUTCOME_WORDS[attempt.outcome] ?? attempt.outcome;
    spans.push({
      key: `a${attempt.id}`,
      lane: attempt.worker_id,
      start,
      end: end ?? edge,
      open: end === null,
      tone: attempt.outcome,
      long: `${step} f${attempt.fence}`,
      short: `f${attempt.fence}`,
      title: `${step}, attempt ${attempt.number}, fence ${attempt.fence}, ${attempt.worker_id}: ${words}${
        end === null ? "" : ` after ${formatSpan(end - start)}`
      }`,
      attempt,
    });
  }

  // Waits: a signal nobody has sent yet, or a timer that has not come due. No worker holds these.
  for (const event of events) {
    const time = at(event.created_at);
    if (time === null || event.task_id === null) continue;
    const task = taskById.get(event.task_id);
    if (!task) continue;
    let end: number | null = null;
    let label = "";
    if (event.type === "signal.awaited") {
      const received = events.find((other) => other.type === "signal.received" && other.task_id === event.task_id);
      end = at(received?.created_at ?? null);
      label = `signal ${String(event.data.signal ?? task.step)}`;
    } else if (event.type === "step.scheduled" && task.kind === "sleep") {
      const woke = attempts.find((attempt) => attempt.task_id === task.id);
      end = at(woke?.started_at ?? null);
      if (end !== null && end - time < 500) continue;
      label = "timer";
    } else {
      continue;
    }
    spans.push({
      key: `w${event.seq}`,
      lane: NOBODY,
      start: time,
      end: end ?? edge,
      open: end === null,
      tone: "wait",
      long: `wait: ${label}`,
      short: "wait",
      title: `Waiting for ${label}${end === null ? "" : ` for ${formatSpan(end - time)}`}. No worker holds the run.`,
    });
  }
  spans.sort((a, b) => a.start - b.start || a.key.localeCompare(b.key));
  return { spans, first };
}

/**
 * Places instants left to right. Time is compressed: a 20 ms attempt and a two-minute lease have to
 * share one drawing, so widths grow with the logarithm of the duration and never fall below a label.
 */
function layout(spans: Span[], width: number, narrow: boolean) {
  const reclaimAt = new Set(spans.filter((span) => span.tone === "lease_expired").map((span) => span.end));
  const instants = [...new Set(spans.flatMap((span) => [span.start, span.end]))].sort((a, b) => a - b);
  const marks: number[] = [];
  for (const instant of instants) {
    marks.push(instant);
    // The moment a lease is taken over gets room of its own, so the handover can be drawn.
    if (reclaimAt.has(instant)) marks.push(instant);
  }
  const startIndex = (time: number) => marks.lastIndexOf(time);
  const endIndex = (time: number) => marks.indexOf(time);

  const count = Math.max(0, marks.length - 1);
  const min = new Array<number>(count).fill(0);
  const weight = new Array<number>(count).fill(0);
  for (let i = 0; i < count; i += 1) {
    const from = marks[i]!;
    const to = marks[i + 1]!;
    const busy = from !== to && spans.some((span) => span.start <= from && span.end >= to);
    const ms = to - from;
    if (ms === 0) {
      min[i] = narrow ? 22 : 46;
    } else if (busy) {
      min[i] = 4;
      weight[i] = 1 + Math.log10(1 + ms);
    } else {
      min[i] = ms < 100 ? 3 : narrow ? 14 : 44;
      weight[i] = ms < 100 ? 0 : 0.6 * Math.log10(1 + ms);
    }
  }
  for (const span of spans) {
    const from = startIndex(span.start);
    const to = endIndex(span.end);
    const label = span.tone === "lease_expired" ? `${span.long}${EXPIRED}` : span.long;
    const need = narrow ? 30 : label.length * CHAR + 20;
    const have = min.slice(from, to).reduce((sum, value) => sum + value, 0);
    for (let i = from; i < to; i += 1) min[i] = min[i]! + Math.max(0, need - have) / (to - from);
  }

  let floor = min.reduce((sum, value) => sum + value, 0);
  // A little over is squeezed to fit; only a run with many attempts scrolls inside its frame.
  if (floor > width && floor < width * 1.1) {
    for (let i = 0; i < count; i += 1) min[i] = (min[i]! * width) / floor;
    floor = width;
  }
  const total = weight.reduce((sum, value) => sum + value, 0) || 1;
  const spare = Math.max(0, width - floor);
  const x = [0];
  for (let i = 0; i < count; i += 1) x.push(x[i]! + min[i]! + (spare * weight[i]!) / total);
  return {
    width: Math.max(width, floor),
    left: (time: number) => x[startIndex(time)] ?? 0,
    right: (time: number) => x[endIndex(time)] ?? 0,
  };
}

function useWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => setWidth(element.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

/** What the drawing shows, in a sentence or two, taken from the same records. */
function findings({ tasks, attempts, events }: Props): { tone: string; text: string }[] {
  const step = (id: number | null) => tasks.find((task) => task.id === id)?.step ?? "a step";
  const out: { tone: string; text: string }[] = [];
  const failures = new Map<number, number>();
  for (const event of events) {
    if (event.type === "lease.expired") {
      const next = attempts.find(
        (attempt) => attempt.task_id === event.task_id && attempt.fence > Number(event.data.fence),
      );
      const held = attempts.find(
        (attempt) => attempt.task_id === event.task_id && attempt.fence === Number(event.data.fence),
      );
      const start = at(held?.started_at ?? null);
      const end = at(event.created_at);
      out.push({
        tone: "bad",
        text: `${String(event.data.worker)} stopped while holding ${step(event.task_id)} (fence ${String(event.data.fence)}). The lease expired${
          start !== null && end !== null ? ` after ${formatSpan(end - start)}` : ""
        }${next ? ` and ${next.worker_id} took over with fence ${next.fence}` : ""}.`,
      });
    } else if (event.type === "commit.rejected_stale") {
      out.push({
        tone: "bad",
        text: `A late commit with fence ${String(event.data.offered_fence)} was refused; the current fence was ${String(event.data.current_fence)}.`,
      });
    } else if (event.type === "step.retry_scheduled" && event.task_id !== null) {
      failures.set(event.task_id, (failures.get(event.task_id) ?? 0) + 1);
    } else if (event.type === "run.dead_lettered") {
      out.push({ tone: "bad", text: `Dead-lettered: ${String(event.data.reason ?? "the step could not succeed")}.` });
    } else if (event.type === "run.replayed") {
      out.push({ tone: "info", text: "Replayed with a fresh retry budget. Fence numbers keep counting up." });
    }
  }
  for (const [taskId, count] of failures) {
    out.unshift({
      tone: "warn",
      text: `${step(taskId)} failed and was retried ${count === 1 ? "once" : count === 2 ? "twice" : `${count} times`}, with backoff.`,
    });
  }
  return out;
}

/** The run as its workers saw it: one lane per worker, one bar per attempt, fence numbers on the bars. */
export function RunLanes(props: Props) {
  const [ref, measured] = useWidth();
  const hatch = `hatch${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  const { spans, first } = buildSpans(props);
  const notes = findings(props);

  const narrow = measured < NARROW;
  const gutter = narrow ? 0 : GUTTER;
  const workers = [...new Set(spans.filter((span) => span.lane !== NOBODY).map((span) => span.lane))];
  const lanes = spans.some((span) => span.lane === NOBODY) ? [...workers, NOBODY] : workers;
  const barHeight = narrow ? 28 : props.tall ? 36 : 30;
  const laneHeight = narrow ? 52 : barHeight + (props.tall ? 26 : 18);
  const barTop = narrow ? 19 : (laneHeight - barHeight) / 2;
  const height = lanes.length * laneHeight + 22;
  const scale = layout(spans, Math.max(0, measured - gutter - 2), narrow);
  const laneTop = (lane: string) => lanes.indexOf(lane) * laneHeight;
  const middle = (span: Span) => laneTop(span.lane) + barTop + barHeight / 2;

  // Each handover between attempts of one step: a retry after a failure, or a reclaim after a dead worker.
  const links = spans.flatMap((span) => {
    const attempt = span.attempt;
    if (!attempt) return [];
    const next = spans.find(
      (other) => other.attempt?.task_id === attempt.task_id && other.attempt.fence > attempt.fence,
    );
    return next ? [{ from: span, to: next }] : [];
  });

  let lastTick = -100;
  let lastLabel = "";
  const ticks = spans.flatMap((span) => {
    const x = scale.left(span.start);
    const label = span.start === first ? "+0" : `+${formatSpan(span.start - first)}`;
    if (label === lastLabel || x - lastTick < 66 || x > scale.width - 40) return [];
    lastTick = x;
    lastLabel = label;
    return [{ x, label }];
  });

  return (
    <div className="lanes">
      <div className="lanes-scroll" ref={ref}>
        {measured > 0 && spans.length > 0 && (
          <svg
            width={gutter + scale.width + 2}
            height={height}
            role="img"
            aria-label={`${spans.filter((span) => span.attempt).length} attempts on ${workers.length} ${
              workers.length === 1 ? "worker" : "workers"
            } over time`}
          >
            <defs>
              <pattern id={hatch} width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <rect width="7" height="7" className="hatch-bg" />
                <rect width="2" height="7" className="hatch-line" />
              </pattern>
            </defs>
            {lanes.map((lane) => (
              <g key={lane} transform={`translate(0 ${laneTop(lane)})`}>
                <line className="lane-rule" x1="0" x2="100%" y1="0.5" y2="0.5" />
                <text className="lane-name" x="0" y={narrow ? 13 : barTop + barHeight / 2 + 4}>
                  <title>{lane}</title>
                  {narrow || lane === NOBODY ? lane : shortWorker(lane)}
                </text>
              </g>
            ))}
            <line className="lane-rule" x1="0" x2="100%" y1={lanes.length * laneHeight + 0.5} y2={lanes.length * laneHeight + 0.5} />

            <g transform={`translate(${gutter} 0)`}>
              {links.map(({ from, to }) => {
                const reclaim = from.tone === "lease_expired";
                const x1 = scale.right(from.end) - 1;
                const x2 = scale.left(to.start) + 1;
                const y1 = middle(from);
                const y2 = middle(to);
                const elbow = x1 + (x2 - x1) / 2;
                const gap = to.start - from.end;
                return (
                  <g key={from.key} className={reclaim ? "link reclaim" : `link retry-${from.tone}`}>
                    <path d={`M${x1} ${y1} H${elbow} V${y2} H${x2}`} />
                    <polygon points={`${x2},${y2} ${x2 - 6},${y2 - 4} ${x2 - 6},${y2 + 4}`} />
                    {!narrow && !reclaim && y1 === y2 && x2 - x1 > formatSpan(gap).length * 7 + 8 && (
                      <text x={elbow} y={y1 - 6} textAnchor="middle">
                        {formatSpan(gap)}
                      </text>
                    )}
                  </g>
                );
              })}
              {spans.map((span) => {
                const x = scale.left(span.start) + 1;
                const w = Math.max(3, scale.right(span.end) - scale.left(span.start) - 2);
                const y = laneTop(span.lane) + barTop;
                const expired = span.tone === "lease_expired";
                let text = narrow ? span.short : span.long;
                if (expired && !narrow && w >= (span.long.length + EXPIRED.length) * CHAR + 16) text = `${span.long}${EXPIRED}`;
                return (
                  <g key={span.key} className={`bar bar-${span.tone}${span.open ? " open" : ""}`}>
                    <title>{span.title}</title>
                    <rect x={x} y={y} width={w} height={barHeight} rx="2" fill={expired ? `url(#${hatch})` : undefined} />
                    {w >= text.length * CHAR + 4 && (
                      <text x={x + w / 2} y={y + barHeight / 2 + 4} textAnchor="middle">
                        {text}
                      </text>
                    )}
                  </g>
                );
              })}
              {ticks.map((tick) => (
                <text className="tick" key={tick.x} x={tick.x} y={height - 5}>
                  {tick.label}
                </text>
              ))}
            </g>
          </svg>
        )}
        {spans.length === 0 && <p className="muted lanes-empty">No attempts yet. A worker has not picked this run up.</p>}
      </div>
      {notes.length > 0 && (
        <ul className="findings">
          {notes.map((note) => (
            <li key={note.text} className={`tone-${note.tone}`}>
              {note.text}
            </li>
          ))}
        </ul>
      )}
      <p className="lanes-key">
        Each bar is an attempt; <b>f</b> is its fence token. Time is compressed.
      </p>
    </div>
  );
}
