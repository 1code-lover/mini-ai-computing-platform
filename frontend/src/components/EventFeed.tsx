import { Activity, ArrowRight } from "lucide-react";
import type { TaskEvent } from "../types";
import { EVENT_LABELS, formatTime } from "../utils";

interface Props {
  events: TaskEvent[];
  onSelectTask: (taskId: string) => void;
}

function eventTone(type: string): string {
  if (type.includes("COMPLETED")) return "tone-green";
  if (type.includes("CANCELED")) return "tone-red";
  if (type.includes("SCHEDULED")) return "tone-indigo";
  if (type.includes("POLICY") || type.includes("CORDON")) return "tone-amber";
  if (type.includes("RECOVERED")) return "tone-cyan";
  return "tone-blue";
}

export function EventFeed({ events, onSelectTask }: Props) {
  return (
    <section id="events" className="card event-card">
      <div className="card-title-row">
        <div className="icon-tile icon-sky"><Activity size={18} /></div>
        <div>
          <h3>实时事件审计</h3>
          <p className="muted small">每次提交、调度、释放、策略变更均持久化留痕</p>
        </div>
      </div>

      {events.length === 0 ? (
        <div className="empty-state-compact">暂无事件</div>
      ) : (
        <ul className="timeline-list">
          {events.slice(0, 10).map((event) => (
            <li key={event.id} className="timeline-item">
              <span className={`timeline-dot ${eventTone(event.event_type)}`} />
              <div className="timeline-content">
                <div className="timeline-meta">
                  <strong>{EVENT_LABELS[event.event_type] || event.event_type}</strong>
                  <span>{formatTime(event.created_at)}</span>
                </div>
                <p>{event.message}</p>
                {event.task_id && (
                  <button
                    type="button"
                    className="link-button"
                    onClick={() => onSelectTask(event.task_id!)}
                  >
                    {event.task_name || "查看关联任务"} <ArrowRight size={11} />
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
