export type TaskStatus = "QUEUED" | "RUNNING" | "COMPLETED" | "CANCELED";
export type SchedulePolicy = "BEST_FIT_BACKFILL" | "STRICT_FIFO";

export interface SlotInfo {
  index: number;
  allocated: boolean;
  task_id: string | null;
  task_name: string | null;
}

export interface NodeInfo {
  name: string;
  total_gpus: number;
  allocated_gpus: number;
  free_gpus: number;
  available_gpus: number;
  cordoned: boolean;
  slots: SlotInfo[];
}

export interface PolicyInfo {
  value: SchedulePolicy;
  label: string;
  description: string;
}

export interface ClusterSummary {
  total_gpus: number;
  allocated_gpus: number;
  free_gpus: number;
  available_gpus: number;
  cordoned_gpus: number;
  utilization: number;
  queued_tasks: number;
  running_tasks: number;
  completed_tasks: number;
  canceled_tasks: number;
}

export interface ClusterResponse {
  nodes: NodeInfo[];
  summary: ClusterSummary;
  policy: SchedulePolicy;
  policies: PolicyInfo[];
  updated_at: string;
}

export interface TaskItem {
  id: string;
  name: string;
  gpu_count: number;
  status: TaskStatus;
  node_name: string | null;
  gpu_indices: number[];
  duration_seconds: number;
  auto_complete: boolean;
  command: string;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
  version: number;
  message: string;
  queue_position: number | null;
  queue_reason: string | null;
}

export interface TaskListResponse {
  items: TaskItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface TaskEvent {
  id: number;
  task_id: string | null;
  task_name: string | null;
  event_type: string;
  from_status: string | null;
  to_status: string | null;
  node_name: string | null;
  message: string;
  created_at: string;
}

export interface TaskCreatePayload {
  name: string;
  gpu_count: number;
  auto_complete: boolean;
  duration_seconds: number;
  command: string;
}

export const STATUS_LABELS: Record<TaskStatus, string> = {
  QUEUED: "排队中",
  RUNNING: "运行中",
  COMPLETED: "已完成",
  CANCELED: "已取消",
};
