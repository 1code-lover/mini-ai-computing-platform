import { useEffect, useState } from "react";
import { Ban, CheckCircle2, Clock3, Cpu, Server, Terminal, X } from "lucide-react";
import type { TaskEvent, TaskItem } from "../types";
import { formatTime, shortId } from "../utils";
import { StatusBadge } from "./StatusBadge";

interface Props {
  task: TaskItem | null;
  events: TaskEvent[];
  loading: boolean;
  actionBusy: boolean;
  onClose: () => void;
  onComplete: (task: TaskItem) => void;
  onCancel: (task: TaskItem, reason?: string) => void;
}

export function TaskDrawer({ task, events, loading, actionBusy, onClose, onComplete, onCancel }: Props) {
  const [reason, setReason] = useState("");

  useEffect(() => {
    setReason("");
  }, [task?.id]);

  const taskId = task?.id;

  useEffect(() => {
    if (!taskId) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = previousOverflow;
    };
  }, [taskId, onClose]);

  if (!task) return null;

  return (
    <div className="drawer-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <aside className="drawer" role="dialog" aria-modal="true" aria-label={`任务详情 ${task.name}`}>
        <div className="drawer-header">
          <div>
            <span className="mono muted small">TASK #{shortId(task.id)}</span>
            <h2>{task.name}</h2>
          </div>
          <button type="button" className="icon-button" onClick={onClose} aria-label="关闭详情">
            <X size={20} />
          </button>
        </div>

        {loading && <div className="drawer-loading-bar" />}

        <div className="drawer-body">
          <div className="drawer-status-row">
            <StatusBadge status={task.status} />
            <span className="muted small">乐观锁版本 v{task.version}</span>
          </div>

          {(task.status === "RUNNING" || task.status === "QUEUED") && (
            <div className="drawer-actions-box">
              {task.status === "RUNNING" && (
                <button
                  type="button"
                  className="btn btn-primary btn-flex"
                  disabled={actionBusy}
                  onClick={() => onComplete(task)}
                >
                  <CheckCircle2 size={16} /> 手动完成并释放 GPU
                </button>
              )}
              <div className="drawer-cancel-row">
                <input
                  className="input"
                  value={reason}
                  maxLength={200}
                  onChange={(event) => setReason(event.target.value)}
                  placeholder="取消原因（可选）"
                />
                <button
                  type="button"
                  className="btn btn-danger btn-flex-nowrap"
                  disabled={actionBusy}
                  onClick={() => onCancel(task, reason || undefined)}
                >
                  <Ban size={15} /> 取消
                </button>
              </div>
            </div>
          )}

          <section className="detail-section">
            <h4>任务参数与调度落点</h4>
            <div className="detail-grid">
              <div><span>申请资源</span><strong><Cpu size={14} /> {task.gpu_count} GPU</strong></div>
              <div>
                <span>运行节点</span>
                <strong><Server size={14} /> {task.node_name || "尚未分配"}</strong>
              </div>
              <div>
                <span>当前占用卡位</span>
                <strong>{task.gpu_indices.length ? task.gpu_indices.map((i) => `GPU ${i}`).join("、") : "无（未持有资源）"}</strong>
              </div>
              <div>
                <span>完成模式</span>
                <strong><Clock3 size={14} /> {task.auto_complete ? `自动 · ${task.duration_seconds}s` : "手动完成"}</strong>
              </div>
            </div>
            {task.queue_reason && <div className="drawer-note">{task.queue_reason}</div>}
            <p className="drawer-message">{task.message}</p>
          </section>

          <section className="detail-section">
            <h4><Terminal size={15} /> 启动命令（模拟元数据）</h4>
            <pre className="command-box"><code>{task.command}</code></pre>
            <p className="muted small">当前执行器为 MockExecutor（守护线程定时器），不会启动真实 GPU 进程。</p>
          </section>

          <section className="detail-section">
            <h4>时间戳</h4>
            <dl className="timestamp-list">
              <div><dt>创建时间</dt><dd>{formatTime(task.created_at, true)}</dd></div>
              <div><dt>开始运行</dt><dd>{formatTime(task.started_at, true)}</dd></div>
              <div><dt>结束时间</dt><dd>{formatTime(task.finished_at, true)}</dd></div>
              <div><dt>最近更新</dt><dd>{formatTime(task.updated_at, true)}</dd></div>
            </dl>
            <p className="mono tiny muted break-all">{task.id}</p>
          </section>

          <section className="detail-section">
            <h4>状态流转审计（{events.length}）</h4>
            <ol className="audit-list">
              {events.map((event) => (
                <li key={event.id}>
                  <div className="audit-line">
                    <strong>{event.event_type}</strong>
                    <span>{formatTime(event.created_at, true)}</span>
                  </div>
                  {event.from_status && event.to_status && (
                    <div className="audit-transition">{event.from_status} → {event.to_status}</div>
                  )}
                  <p>{event.message}</p>
                </li>
              ))}
            </ol>
          </section>
        </div>
      </aside>
    </div>
  );
}
