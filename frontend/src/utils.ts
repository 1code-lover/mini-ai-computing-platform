export function formatTime(value: string | null, withDate = false): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("zh-CN", {
    ...(withDate ? { month: "2-digit", day: "2-digit" } : {}),
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

export function jobColorClass(id: string | null | undefined): string {
  if (!id) return "job-color-0";
  let hash = 0;
  for (let i = 0; i < id.length; i += 1) hash = (hash * 31 + id.charCodeAt(i)) >>> 0;
  return `job-color-${hash % 6}`;
}

export function shortId(id: string): string {
  return id.length > 10 ? id.slice(0, 8) : id;
}

export function elapsedSeconds(taskStartedAt: string | null, nowMs: number): number {
  if (!taskStartedAt) return 0;
  return Math.max(0, (nowMs - new Date(taskStartedAt).getTime()) / 1000);
}

export const EVENT_LABELS: Record<string, string> = {
  TASK_SUBMITTED: "提交任务",
  TASK_SCHEDULED: "调度成功",
  TASK_COMPLETED: "任务完成",
  TASK_CANCELED: "任务取消",
  TASK_RECOVERED: "故障恢复",
  POLICY_CHANGED: "策略切换",
  NODE_CORDONED: "节点隔离",
  NODE_UNCORDONED: "恢复节点",
};
