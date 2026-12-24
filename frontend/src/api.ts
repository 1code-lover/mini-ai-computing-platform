import type {
  ClusterResponse,
  SchedulePolicy,
  TaskCreatePayload,
  TaskEvent,
  TaskItem,
  TaskListResponse,
  TaskStatus,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ?? "";

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status: number, code: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const timeoutController = new AbortController();
  let timedOut = false;
  const timer = globalThis.setTimeout(() => {
    timedOut = true;
    timeoutController.abort();
  }, 8000);

  try {
    const response = await fetch(`${API_BASE}${path}`, {
      ...init,
      signal: init?.signal ?? timeoutController.signal,
      headers: {
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...init?.headers,
      },
    });

    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      // Non-JSON proxy errors are handled below using status text.
    }

    if (!response.ok) {
      const structured = payload as { error?: { message?: string; code?: string }; detail?: string } | null;
      throw new ApiError(
        structured?.error?.message || structured?.detail || `请求失败（HTTP ${response.status}）`,
        response.status,
        structured?.error?.code || "HTTP_ERROR",
      );
    }
    return payload as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (timedOut) {
      throw new ApiError("请求超时（8 秒），请检查后端负载后重试", 0, "REQUEST_TIMEOUT");
    }
    throw new ApiError("网络连接失败，请确认后端服务在线", 0, "NETWORK_ERROR");
  } finally {
    globalThis.clearTimeout(timer);
  }
}

export const api = {
  cluster: () => request<ClusterResponse>("/api/v1/cluster"),
  tasks: (params: { status?: TaskStatus | null; q?: string; limit?: number; offset?: number }) => {
    const search = new URLSearchParams();
    if (params.status) search.set("status", params.status);
    if (params.q?.trim()) search.set("q", params.q.trim());
    search.set("limit", String(params.limit ?? 50));
    search.set("offset", String(params.offset ?? 0));
    return request<TaskListResponse>(`/api/v1/tasks?${search.toString()}`);
  },
  getTask: (id: string) => request<TaskItem>(`/api/v1/tasks/${encodeURIComponent(id)}`),
  createTask: (payload: TaskCreatePayload, idempotencyKey: string) =>
    request<TaskItem>("/api/v1/tasks", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    }),
  completeTask: (id: string, expectedVersion?: number) =>
    request<TaskItem>(`/api/v1/tasks/${encodeURIComponent(id)}/complete`, {
      method: "POST",
      body: JSON.stringify({ expected_version: expectedVersion ?? null }),
    }),
  cancelTask: (id: string, expectedVersion?: number, reason?: string) =>
    request<TaskItem>(`/api/v1/tasks/${encodeURIComponent(id)}/cancel`, {
      method: "POST",
      body: JSON.stringify({ expected_version: expectedVersion ?? null, reason: reason || null }),
    }),
  changePolicy: (policy: SchedulePolicy) =>
    request<ClusterResponse>("/api/v1/cluster/policy", {
      method: "PATCH",
      body: JSON.stringify({ policy }),
    }),
  setCordon: (nodeName: string, cordoned: boolean) =>
    request<ClusterResponse>(`/api/v1/nodes/${encodeURIComponent(nodeName)}`, {
      method: "PATCH",
      body: JSON.stringify({ cordoned }),
    }),
  events: (limit = 30, taskId?: string) => {
    const search = new URLSearchParams({ limit: String(limit) });
    if (taskId) return request<{ items: TaskEvent[] }>(`/api/v1/tasks/${encodeURIComponent(taskId)}/events?${search}`);
    return request<{ items: TaskEvent[] }>(`/api/v1/events?${search}`);
  },
};
