import { TASK_TONES } from "../format";
import type { TaskRow } from "../types";

function note(task: TaskRow): string {
  if (task.kind === "sleep") {
    return task.status === "succeeded" ? "timer fired" : "timer";
  }
  if (task.kind === "wait") {
    return task.status === "succeeded" ? "signal received" : "signal wait";
  }
  if (task.status === "succeeded" || task.status === "dead") {
    return task.attempts === 1 ? "1 attempt" : `${task.attempts} attempts`;
  }
  return task.status;
}

/** The steps this run has scheduled, in order: the route it actually took through the workflow. */
export function RunPath({ tasks }: { tasks: TaskRow[] }) {
  if (tasks.length === 0) {
    return null;
  }
  return (
    <ol className="run-path" aria-label="Path through the workflow">
      {tasks.map((task) => (
        <li key={task.id} className={`tone-${TASK_TONES[task.status] ?? "muted"}`}>
          <span className="run-path-step">{task.step}</span>
          <span className="run-path-note">{note(task)}</span>
        </li>
      ))}
    </ol>
  );
}
