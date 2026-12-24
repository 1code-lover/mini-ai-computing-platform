import { CheckCircle2, ChevronLeft, ChevronRight, Search, Timer } from "lucide-react";
import { Ban } from "lucide-react";
import type { TaskItem, TaskStatus } from "../types";
import { STATUS_LABELS } from "../types";
import { elapsedSeconds, formatTime, shortId } from "../utils";
import { StatusBadge } from "./StatusBadge";

export type StatusFilter = TaskStatus | "ALL";

interface Props {
  items: TaskItem[];
  total: number;
  loading: boolean;
  filter: StatusFilter;
  search: string;
  offset: number;
  pageSize: number;
  counts: Record<TaskStatus, number>;
  pendingIds: Set<string>;
  nowMs: number;
  onFilterChange: (filter: StatusFilter) => void;
  onSearchChange: (value: string) => void;
  onOffsetChange: (offset: number) => void;
  onComplete: (task: TaskItem) => void;
  onCancel: (task: TaskItem) => void;
  onSelect: (task: TaskItem) => void;
}

export function TaskTable({
  items,
  total,
  loading,
  filter,
  search,
  offset,
  pageSize,
  counts,
  pendingIds,
  nowMs,
  onFilterChange,
  onSearchChange,
  onOffsetChange,
  onComplete,
  onCancel,
  onSelect,
}: Props) {
  const tabs: { value: StatusFilter; label: string; count?: number }[] = [
    { value: "ALL", label: "全部" },
    { value: "RUNNING", label: STATUS_LABELS.RUNNING, count: counts.RUNNING },
    { value: "QUEUED", label: STATUS_LABELS.QUEUED, count: counts.QUEUED },
    { value: "COMPLETED", label: STATUS_LABELS.COMPLETED, count: counts.COMPLETED },
    { value: "CANCELED", label: STATUS_LABELS.CANCELED, count: counts.CANCELED },
  ];
  const rangeStart = total === 0 ? 0 : offset + 1;
  const rangeEnd = Math.min(offset + items.length, total);

  return (
    <section id="tasks" className="card task-table-card">
      <div className="task-toolbar">
        <div>
          <h2>任务列表</h2>
          <p className="muted small">点击任意任务查看命令、版本号与完整状态流转记录</p>
        </div>
        <div className="search-box">
          <Search size={16} />
          <input
            value={search}
            onChange={(event) => onSearchChange(event.target.value)}
            placeholder="搜索任务名称或 ID…"
            aria-label="搜索任务"
          />
          {search && <button type="button" onClick={() => onSearchChange("")} className="clear-search">×</button>}
        </div>
      </div>

      <div className="filter-tabs">
        {tabs.map((tab) => (
          <button
            type="button"
            key={tab.value}
            className={`filter-tab ${filter === tab.value ? "filter-tab-active" : ""}`}
            onClick={() => onFilterChange(tab.value)}
          >
            {tab.label}
            {tab.count !== undefined && <span className="tab-count">{tab.count}</span>}
          </button>
        ))}
      </div>

      <div className="table-scroll">
        <table className="task-table">
          <thead>
            <tr>
              <th>任务名称 / ID</th>
              <th>GPU 需求</th>
              <th>状态</th>
              <th>节点与卡位</th>
              <th>执行进度 / 排队原因</th>
              <th>提交时间</th>
              <th className="align-right">操作</th>
            </tr>
          </thead>
          <tbody>
            {loading && items.length === 0 ? (
              <tr><td colSpan={7} className="empty-cell">正在加载任务数据…</td></tr>
            ) : items.length === 0 ? (
              <tr><td colSpan={7} className="empty-cell">当前筛选条件下没有任务，可调整筛选或提交新任务。</td></tr>
            ) : (
              items.map((task) => {
                const busy = pendingIds.has(task.id);
                const elapsed = elapsedSeconds(task.started_at, nowMs);
                const pct = task.duration_seconds
                  ? Math.min(100, Math.max(3, (elapsed / task.duration_seconds) * 100))
                  : 0;
                return (
                  <tr key={task.id} className="task-row" onClick={() => onSelect(task)}>
                    <td>
                      <div className="task-name-cell">
                        <strong>{task.name}</strong>
                        <span className="mono muted small">#{shortId(task.id)} · v{task.version}</span>
                      </div>
                    </td>
                    <td><span className="gpu-count-pill">{task.gpu_count} GPU</span></td>
                    <td><StatusBadge status={task.status} /></td>
                    <td>
                      {task.node_name ? (
                        <div className="placement-cell">
                          <span className="node-chip">{task.node_name}</span>
                          {task.gpu_indices.length > 0 ? (
                            <span className="gpu-index-text">[{task.gpu_indices.join(", ")}]</span>
                          ) : (
                            <span className="muted small">历史落点</span>
                          )}
                        </div>
                      ) : <span className="muted">未分配</span>}
                    </td>
                    <td className="reason-cell">
                      {task.status === "RUNNING" ? (
                        task.auto_complete ? (
                          <div className="mini-progress-block">
                            <div className="mini-progress-label">
                              <span><Timer size={12} /> 模拟执行中</span>
                              <span>{Math.min(Math.floor(elapsed), task.duration_seconds)}s / {task.duration_seconds}s</span>
                            </div>
                            <div className="progress-track progress-thin">
                              <div className="progress-bar" style={{ width: `${pct}%` }} />
                            </div>
                          </div>
                        ) : (
                          <span className="tag tag-neutral">手动模式 · 等待人工完成</span>
                        )
                      ) : task.status === "QUEUED" ? (
                        <span className="queue-reason" title={task.queue_reason ?? task.message}>
                          {task.queue_reason || "等待资源"}
                        </span>
                      ) : (
                        <span className="muted small" title={task.message}>{task.message}</span>
                      )}
                    </td>
                    <td className="muted small nowrap">{formatTime(task.created_at, true)}</td>
                    <td className="align-right" onClick={(event) => event.stopPropagation()}>
                      {task.status === "RUNNING" || task.status === "QUEUED" ? (
                        <div className="row-actions">
                          {task.status === "RUNNING" && (
                            <button
                              type="button"
                              className="btn btn-xs btn-success-soft"
                              disabled={busy}
                              onClick={() => onComplete(task)}
                            >
                              <CheckCircle2 size={13} /> 完成
                            </button>
                          )}
                          <button
                            type="button"
                            className="btn btn-xs btn-danger-soft"
                            disabled={busy}
                            onClick={() => onCancel(task)}
                          >
                            <Ban size={13} /> {busy ? "…" : "取消"}
                          </button>
                        </div>
                      ) : (
                        <span className="muted small">已结束</span>
                      )}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      <div className="table-pagination">
        <span className="muted small">显示 {rangeStart}–{rangeEnd}，共 {total} 条{loading ? " · 刷新中" : ""}</span>
        <div className="pagination-buttons">
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            disabled={offset === 0 || loading}
            onClick={() => onOffsetChange(Math.max(0, offset - pageSize))}
          >
            <ChevronLeft size={15} /> 上一页
          </button>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            disabled={offset + items.length >= total || loading}
            onClick={() => onOffsetChange(offset + pageSize)}
          >
            下一页 <ChevronRight size={15} />
          </button>
        </div>
      </div>
    </section>
  );
}
