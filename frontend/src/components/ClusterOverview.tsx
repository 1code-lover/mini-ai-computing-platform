import { Ban, Cpu, Layers3, Server, ShieldCheck, Zap } from "lucide-react";
import type { ClusterResponse, NodeInfo, SchedulePolicy } from "../types";
import { jobColorClass } from "../utils";

interface Props {
  cluster: ClusterResponse;
  policyBusy: boolean;
  cordonBusy: string | null;
  onPolicyChange: (policy: SchedulePolicy) => void;
  onCordon: (nodeName: string, cordoned: boolean) => void;
  onSelectTask: (taskId: string) => void;
}

function NodeCard({
  node,
  busy,
  onCordon,
  onSelectTask,
}: {
  node: NodeInfo;
  busy: boolean;
  onCordon: (nodeName: string, cordoned: boolean) => void;
  onSelectTask: (taskId: string) => void;
}) {
  const allocatedPct = Math.round((node.allocated_gpus / node.total_gpus) * 100);
  return (
    <article className={`node-card ${node.cordoned ? "node-cordoned" : ""}`}>
      <div className="node-card-header">
        <div className="node-title-wrap">
          <div className={`node-icon ${node.cordoned ? "icon-muted" : ""}`}>
            <Server size={19} />
          </div>
          <div>
            <div className="node-name-line">
              <h3>{node.name}</h3>
              {node.cordoned ? (
                <span className="tag tag-warning">Cordoned · 不调度新任务</span>
              ) : (
                <span className="tag tag-ok">Ready</span>
              )}
            </div>
            <p className="muted small">homogeneous-gpu · linux · topology: single-node</p>
          </div>
        </div>
        <button
          type="button"
          className={`btn btn-sm ${node.cordoned ? "btn-primary-soft" : "btn-ghost"}`}
          disabled={busy}
          onClick={() => onCordon(node.name, !node.cordoned)}
          title={node.cordoned ? "恢复向该节点分配新任务" : "类似 kubectl cordon：保留运行中任务，不再分配新任务"}
        >
          <Ban size={14} />
          {busy ? "处理中…" : node.cordoned ? "恢复调度" : "隔离节点"}
        </button>
      </div>

      <div className="gpu-slots">
        {node.slots.map((slot) =>
          slot.allocated ? (
            <button
              type="button"
              key={slot.index}
              className={`gpu-slot gpu-allocated ${jobColorClass(slot.task_id)}`}
              onClick={() => slot.task_id && onSelectTask(slot.task_id)}
              title={`${slot.task_name}\n点击查看任务详情`}
            >
              <span className="gpu-slot-index">
                <Cpu size={13} /> GPU {slot.index}
              </span>
              <strong>{slot.task_name}</strong>
              <span className="gpu-slot-state">RUNNING</span>
            </button>
          ) : (
            <div key={slot.index} className="gpu-slot gpu-free">
              <span className="gpu-slot-index">
                <Cpu size={13} /> GPU {slot.index}
              </span>
              <strong>{node.cordoned ? "已隔离 · 空闲" : "Available"}</strong>
              <span className="gpu-slot-state">空闲可分配</span>
            </div>
          ),
        )}
      </div>

      <div className="node-capacity-footer">
        <div className="capacity-labels">
          <span>
            已分配 <strong>{node.allocated_gpus}</strong> / {node.total_gpus} GPU
          </span>
          <span className="muted">可调度空闲 {node.available_gpus} 张</span>
        </div>
        <div className="progress-track">
          <div className={`progress-bar ${node.cordoned ? "bar-muted" : ""}`} style={{ width: `${allocatedPct}%` }} />
        </div>
      </div>
    </article>
  );
}

export function ClusterOverview({
  cluster,
  policyBusy,
  cordonBusy,
  onPolicyChange,
  onCordon,
  onSelectTask,
}: Props) {
  const activePolicy = cluster.policies.find((item) => item.value === cluster.policy);
  return (
    <section id="overview" className="section-block">
      <div className="section-heading">
        <div>
          <h2>集群资源视图</h2>
          <p>物理卡位账本实时映射，单任务严格绑定单一节点</p>
        </div>
        <div className="legend-row">
          <span className="legend-item"><i className="legend-dot legend-allocated" />已分配</span>
          <span className="legend-item"><i className="legend-dot legend-free" />空闲</span>
          <span className="mono muted small">拓扑：node-a ×4 / node-b ×2</span>
        </div>
      </div>

      <div className="cluster-grid">
        <div className="nodes-grid">
          {cluster.nodes.map((node) => (
            <NodeCard
              key={node.name}
              node={node}
              busy={cordonBusy === node.name}
              onCordon={onCordon}
              onSelectTask={onSelectTask}
            />
          ))}
        </div>

        <aside className="policy-card card">
          <div className="card-title-row">
            <div className="icon-tile icon-indigo"><Layers3 size={18} /></div>
            <div>
              <h3>调度策略</h3>
              <p className="muted small">在线切换后立即触发一次队列调度</p>
            </div>
          </div>

          <div className="policy-options">
            {cluster.policies.map((item) => {
              const active = cluster.policy === item.value;
              return (
                <button
                  type="button"
                  key={item.value}
                  className={`policy-option ${active ? "policy-option-active" : ""}`}
                  disabled={policyBusy || active}
                  onClick={() => onPolicyChange(item.value)}
                >
                  <span className="radio-indicator" />
                  <span>
                    <strong>{item.label}</strong>
                    <small>{item.value}</small>
                  </span>
                </button>
              );
            })}
          </div>

          <div className="policy-explanation">
            <Zap size={15} />
            <p>{activePolicy?.description}</p>
          </div>

          <div className="invariant-list">
            <div><ShieldCheck size={15} /><span>每任务最多落在一台节点</span></div>
            <div><ShieldCheck size={15} /><span>数据库主键约束杜绝一卡多租</span></div>
            <div><ShieldCheck size={15} /><span>完成 / 取消同事务释放并补位</span></div>
          </div>
        </aside>
      </div>
    </section>
  );
}
