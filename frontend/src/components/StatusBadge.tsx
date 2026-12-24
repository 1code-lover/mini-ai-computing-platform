import { STATUS_LABELS, type TaskStatus } from "../types";

export function StatusBadge({ status }: { status: TaskStatus }) {
  return (
    <span className={`status-badge status-${status.toLowerCase()}`}>
      <span className="status-dot" />
      {STATUS_LABELS[status]}
    </span>
  );
}
