import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Cpu,
  ExternalLink,
  Layers3,
  ListChecks,
  RefreshCw,
  Server,
  Sparkles,
  Zap,
} from "lucide-react";
import { ApiError, api } from "./api";
import { makeIdempotencyKey, validPageOffset } from "./logic";
import type {
  ClusterResponse,
  SchedulePolicy,
  TaskCreatePayload,
  TaskEvent,
  TaskItem,
  TaskStatus,
} from "./types";
import { ClusterOverview } from "./components/ClusterOverview";
import { EventFeed } from "./components/EventFeed";
import { TaskDrawer } from "./components/TaskDrawer";
import { TaskForm } from "./components/TaskForm";
import { TaskTable, type StatusFilter } from "./components/TaskTable";

const PAGE_SIZE = 50;

interface Toast {
  id: number;
  kind: "success" | "error" | "info";
  text: string;
}

export default function App() {
  const [cluster, setCluster] = useState<ClusterResponse | null>(null);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [taskTotal, setTaskTotal] = useState(0);
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [filter, setFilter] = useState<StatusFilter>("ALL");
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [online, setOnline] = useState(true);
  const [lastSynced, setLastSynced] = useState<string | null>(null);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [nowMs, setNowMs] = useState(Date.now());
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [policyBusy, setPolicyBusy] = useState(false);
  const [cordonBusy, setCordonBusy] = useState<string | null>(null);
  const [demoBusy, setDemoBusy] = useState(false);
  const [pendingIds, setPendingIds] = useState<Set<string>>(new Set());

  const [selectedTask, setSelectedTask] = useState<TaskItem | null>(null);
  const [selectedEvents, setSelectedEvents] = useState<TaskEvent[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);

  const requestSeqRef = useRef(0);
  const selectedIdRef = useRef<string | null>(null);

  const pushToast = useCallback((kind: Toast["kind"], text: string) => {
    const id = Date.now() + Math.floor(Math.random() * 1000);
    setToasts((current) => [...current.slice(-3), { id, kind, text }]);
    window.setTimeout(() => {
      setToasts((current) => current.filter((toast) => toast.id !== id));
    }, 4200);
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(searchInput), 250);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const refresh = useCallback(
    async (silent = true) => {
      const sequence = ++requestSeqRef.current;
      if (!silent) setLoading(true);
      const status: TaskStatus | null = filter === "ALL" ? null : filter;
      try {
        const [clusterData, taskData, eventData] = await Promise.all([
          api.cluster(),
          api.tasks({ status, q: debouncedSearch, limit: PAGE_SIZE, offset }),
          api.events(30),
        ]);
        if (sequence !== requestSeqRef.current) return;
        setCluster(clusterData);
        const safeOffset = validPageOffset(offset, taskData.total, PAGE_SIZE);
        if (safeOffset !== offset) {
          setOffset(safeOffset);
          return; // offset change triggers a fresh request for the last non-empty page
        }
        setTasks(taskData.items);
        setTaskTotal(taskData.total);
        setEvents(eventData.items);
        setOnline(true);
        setLastSynced(
          new Intl.DateTimeFormat("zh-CN", {
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
            hour12: false,
          }).format(new Date()),
        );
      } catch (error) {
        if (sequence !== requestSeqRef.current) return;
        // HTTP 4xx/5xx proves the HTTP server responded; only transport/timeout failures mean offline.
        setOnline(!(error instanceof ApiError) || error.status === 0);
        if (!silent) {
          pushToast("error", error instanceof Error ? error.message : "无法连接后端服务");
        }
      } finally {
        if (sequence === requestSeqRef.current) setLoading(false);
      }
    },
    [debouncedSearch, filter, offset, pushToast],
  );

  useEffect(() => {
    void refresh(false);
  }, [refresh]);

  useEffect(() => {
    if (!autoRefresh) return undefined;
    let cancelled = false;
    let timer: number | undefined;
    const tick = async () => {
      // Self-scheduling after completion avoids overlapping polls when responses exceed 2s.
      if (document.visibilityState === "visible") {
        await refresh(true);
      }
      if (!cancelled) {
        timer = window.setTimeout(tick, document.visibilityState === "visible" ? 2000 : 5000);
      }
    };
    timer = window.setTimeout(tick, 2000);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [autoRefresh, refresh]);

  const loadDetail = useCallback(async (taskId: string, initial = false) => {
    if (initial) setDetailLoading(true);
    try {
      const [task, detailEvents] = await Promise.all([api.getTask(taskId), api.events(100, taskId)]);
      if (selectedIdRef.current === taskId) {
        setSelectedTask(task);
        setSelectedEvents(detailEvents.items);
      }
    } catch (error) {
      if (initial) pushToast("error", error instanceof Error ? error.message : "加载任务详情失败");
    } finally {
      if (initial) setDetailLoading(false);
    }
  }, [pushToast]);

  useEffect(() => {
    const id = selectedIdRef.current;
    if (id) void loadDetail(id, false);
  }, [loadDetail, refreshNonce, tasks]);

  const openTaskById = useCallback(
    (taskId: string, preview?: TaskItem) => {
      selectedIdRef.current = taskId;
      if (preview) setSelectedTask(preview);
      void loadDetail(taskId, !preview);
    },
    [loadDetail],
  );

  const closeDrawer = useCallback(() => {
    selectedIdRef.current = null;
    setSelectedTask(null);
    setSelectedEvents([]);
  }, []);

  const handlePolicyChange = async (policy: SchedulePolicy) => {
    setPolicyBusy(true);
    try {
      await api.changePolicy(policy);
      pushToast("success", `已切换调度策略并立即执行一轮队列扫描`);
      await refresh(true);
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : "策略切换失败");
    } finally {
      setPolicyBusy(false);
    }
  };

  const handleCordon = async (nodeName: string, cordoned: boolean) => {
    setCordonBusy(nodeName);
    try {
      await api.setCordon(nodeName, cordoned);
      pushToast("info", cordoned ? `${nodeName} 已隔离：现有任务继续运行，新任务不再分配至此` : `${nodeName} 已恢复调度`);
      await refresh(true);
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : "节点状态更新失败");
    } finally {
      setCordonBusy(null);
    }
  };

  const handleComplete = useCallback(
    async (task: TaskItem) => {
      setPendingIds((current) => new Set(current).add(task.id));
      try {
        await api.completeTask(task.id, task.version);
        pushToast("success", `任务「${task.name}」已完成，资源已释放并触发候补调度`);
        await refresh(true);
        setRefreshNonce((value) => value + 1);
      } catch (error) {
        pushToast("error", error instanceof Error ? error.message : "完成操作失败");
        await refresh(true);
      } finally {
        setPendingIds((current) => {
          const next = new Set(current);
          next.delete(task.id);
          return next;
        });
      }
    },
    [pushToast, refresh],
  );

  const handleCancel = useCallback(
    async (task: TaskItem, reason?: string) => {
      setPendingIds((current) => new Set(current).add(task.id));
      try {
        await api.cancelTask(task.id, task.version, reason);
        pushToast("info", `任务「${task.name}」已取消${task.status === "RUNNING" ? "，占用 GPU 已释放" : ""}`);
        await refresh(true);
        setRefreshNonce((value) => value + 1);
      } catch (error) {
        pushToast("error", error instanceof Error ? error.message : "取消操作失败");
        await refresh(true);
      } finally {
        setPendingIds((current) => {
          const next = new Set(current);
          next.delete(task.id);
          return next;
        });
      }
    },
    [pushToast, refresh],
  );

  const handleCreateTask = async (payload: TaskCreatePayload, idempotencyKey: string) => {
    const created = await api.createTask(payload, idempotencyKey);
    pushToast(
      "success",
      created.status === "RUNNING"
        ? `已调度到 ${created.node_name}（GPU ${created.gpu_indices.join(", ")}）`
        : "当前单节点资源不足，任务已进入等待队列",
    );
    if (filter !== "ALL") {
      setFilter("ALL");
      setOffset(0);
    } else {
      await refresh(true);
    }
    return created;
  };

  const handleDemoScenario = async () => {
    setDemoBusy(true);
    const tag = Date.now().toString().slice(-5);
    const jobs = [
      { name: `pretrain-${tag}`, gpu_count: 4, command: "torchrun --nproc_per_node=4 pretrain.py" },
      { name: `lora-sft-${tag}`, gpu_count: 2, command: "torchrun --nproc_per_node=2 sft.py" },
      { name: `eval-large-${tag}`, gpu_count: 3, command: "python eval_multimodal.py" },
      { name: `infer-probe-${tag}`, gpu_count: 1, command: "python serve_probe.py" },
    ];
    try {
      for (const job of jobs) {
        await api.createTask(
          { ...job, auto_complete: false, duration_seconds: 120 },
          makeIdempotencyKey(),
        );
      }
      pushToast("info", "已顺序提交 4 个手动模式演示任务：可观察落点、排队及完成后的自动补位");
      if (filter !== "ALL") setFilter("ALL");
      await refresh(true);
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : "演示负载提交失败");
      await refresh(true);
    } finally {
      setDemoBusy(false);
    }
  };

  const summary = cluster?.summary;
  const counts: Record<TaskStatus, number> = {
    QUEUED: summary?.queued_tasks ?? 0,
    RUNNING: summary?.running_tasks ?? 0,
    COMPLETED: summary?.completed_tasks ?? 0,
    CANCELED: summary?.canceled_tasks ?? 0,
  };
  const utilizationPct = Math.round((summary?.utilization ?? 0) * 100);
  const maxNodeGpus = cluster?.nodes.reduce((max, node) => Math.max(max, node.total_gpus), 0) || 4;
  const maxNodeName = cluster?.nodes.find((node) => node.total_gpus === maxNodeGpus)?.name ?? "node-a";

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <a className="brand" href="#top">
          <span className="brand-mark"><Layers3 size={22} /></span>
          <span className="brand-text">
            <strong>MiniCompute</strong>
            <small>AI Computing Infra</small>
          </span>
        </a>

        <nav className="side-nav" aria-label="页面导航">
          <a href="#overview" className="nav-link nav-link-active"><Cpu size={17} /><span>集群与资源</span></a>
          <a href="#tasks" className="nav-link"><ListChecks size={17} /><span>任务队列</span></a>
          <a href="#events" className="nav-link"><Activity size={17} /><span>审计事件</span></a>
        </nav>

        <div className="sidebar-bottom">
          <div className="side-cluster-card">
            <span className="side-card-eyebrow">SIMULATED TOPOLOGY</span>
            <div><span className="side-dot" />node-a <strong>4 GPU</strong></div>
            <div><span className="side-dot" />node-b <strong>2 GPU</strong></div>
            <p>单任务不跨节点拆分</p>
          </div>
          <a className="docs-side-link" href="/docs" target="_blank" rel="noreferrer">
            <BookOpen size={16} /> OpenAPI 文档 <ExternalLink size={12} />
          </a>
        </div>
      </aside>

      <main id="top" className="main-content">
        <header className="page-header">
          <div>
            <div className="eyebrow">AISHI TECH · GPU ORCHESTRATOR</div>
            <h1>迷你智算平台控制台</h1>
            <p>GPU 任务生命周期管理、事务级配额调度与集群卡位可视化</p>
          </div>
          <div className="header-actions">
            <span className={`health-pill ${online ? "health-online" : "health-offline"}`}>
              <i /> {online ? "服务在线" : "连接断开"}
            </span>
            <button
              type="button"
              className={`btn btn-ghost auto-refresh-btn ${autoRefresh ? "auto-refresh-on" : ""}`}
              onClick={() => setAutoRefresh((value) => !value)}
              title="每 2 秒自动同步集群与队列状态"
            >
              <Zap size={14} /> 自动刷新 {autoRefresh ? "开" : "关"}
            </button>
            <button
              type="button"
              className="btn btn-ghost icon-only"
              onClick={() => void refresh(false)}
              title={lastSynced ? `上次同步 ${lastSynced}` : "立即刷新"}
              aria-label="立即刷新"
            >
              <RefreshCw size={17} className={loading ? "spin-icon" : ""} />
            </button>
            <a className="btn btn-ghost docs-header-btn" href="/docs" target="_blank" rel="noreferrer">
              API Docs <ExternalLink size={13} />
            </a>
          </div>
        </header>

        {!online && (
          <div className="offline-banner">
            <AlertTriangle size={17} />
            <span>暂时无法连接 FastAPI 服务，页面保留最近一次数据。请确认后端已在 8000 端口启动。</span>
            <button type="button" className="btn btn-sm btn-primary-soft" onClick={() => void refresh(false)}>重试连接</button>
          </div>
        )}

        <section className="kpi-grid" aria-label="集群关键指标">
          <article className="kpi-card">
            <div className="kpi-top"><span>GPU 分配率</span><span className="kpi-icon icon-indigo"><Cpu size={18} /></span></div>
            <div className="kpi-value">{summary?.allocated_gpus ?? 0}<small> / {summary?.total_gpus ?? 6} 卡</small></div>
            <div className="progress-track progress-thin"><div className="progress-bar" style={{ width: `${utilizationPct}%` }} /></div>
            <p className="muted small">当前利用率 <strong>{utilizationPct}%</strong> · 物理空闲 {summary?.free_gpus ?? 6} 卡</p>
          </article>
          <article className="kpi-card">
            <div className="kpi-top"><span>运行中任务</span><span className="kpi-icon icon-emerald"><Activity size={18} /></span></div>
            <div className="kpi-value">{summary?.running_tasks ?? 0}<small> 个任务</small></div>
            <p className="muted small">已完成 {summary?.completed_tasks ?? 0} · 已取消 {summary?.canceled_tasks ?? 0}</p>
          </article>
          <article className="kpi-card">
            <div className="kpi-top"><span>等待队列</span><span className="kpi-icon icon-amber"><ListChecks size={18} /></span></div>
            <div className="kpi-value">{summary?.queued_tasks ?? 0}<small> 个等待</small></div>
            <p className="muted small">策略：{cluster?.policies.find((p) => p.value === cluster.policy)?.label ?? "加载中"}</p>
          </article>
          <article className="kpi-card">
            <div className="kpi-top"><span>可调度空闲</span><span className="kpi-icon icon-sky"><Server size={18} /></span></div>
            <div className="kpi-value">{summary?.available_gpus ?? 6}<small> 张可用</small></div>
            <p className="muted small">{summary?.cordoned_gpus ? `${summary.cordoned_gpus} 张处于隔离节点` : "两节点均正常参与新任务调度"}</p>
          </article>
        </section>

        {cluster ? (
          <ClusterOverview
            cluster={cluster}
            policyBusy={policyBusy}
            cordonBusy={cordonBusy}
            onPolicyChange={(policy) => void handlePolicyChange(policy)}
            onCordon={(name, cordoned) => void handleCordon(name, cordoned)}
            onSelectTask={(id) => openTaskById(id)}
          />
        ) : (
          <div className="card skeleton-card">正在读取集群拓扑与 GPU 卡位账本…</div>
        )}

        <div className="workbench-grid">
          <TaskTable
            items={tasks}
            total={taskTotal}
            loading={loading}
            filter={filter}
            search={searchInput}
            offset={offset}
            pageSize={PAGE_SIZE}
            counts={counts}
            pendingIds={pendingIds}
            nowMs={nowMs}
            onFilterChange={(next) => { setFilter(next); setOffset(0); }}
            onSearchChange={(value) => { setSearchInput(value); setOffset(0); }}
            onOffsetChange={setOffset}
            onComplete={(task) => void handleComplete(task)}
            onCancel={(task) => void handleCancel(task)}
            onSelect={(task) => openTaskById(task.id, task)}
          />
          <TaskForm onSubmit={handleCreateTask} maxNodeGpus={maxNodeGpus} maxNodeName={maxNodeName} />
        </div>

        <div className="bottom-grid">
          <section className="card lifecycle-card">
            <div className="card-title-row">
              <div className="icon-tile icon-indigo"><Sparkles size={18} /></div>
              <div>
                <h3>演示脚本与状态机</h3>
                <p className="muted small">一键构造多任务争抢场景，观察队列调度与资源回收</p>
              </div>
            </div>

            <button
              type="button"
              className="btn btn-primary-soft btn-block demo-btn"
              disabled={demoBusy}
              onClick={() => void handleDemoScenario()}
            >
              <Sparkles size={15} /> {demoBusy ? "正在生成演示任务…" : "生成 4 个演示任务（4/2/3/1 卡）"}
            </button>
            <p className="demo-tip">在初始空闲集群下，前两个任务依次占满 node-a（4 卡）与 node-b（2 卡），后两个任务进入等待队列；随后手动点击任意“完成”或“取消”即可看到自动补位。已有占用时按实时资源调度。</p>

            <div className="state-machine-diagram">
              <div className="sm-row">
                <span className="sm-node sm-queued">QUEUED</span>
                <span className="sm-arrow">资源满足 →</span>
                <span className="sm-node sm-running">RUNNING</span>
              </div>
              <div className="sm-branches">
                <span>定时 / 手动完成 → <b>COMPLETED</b></span>
                <span>排队或运行取消 → <b>CANCELED</b></span>
              </div>
            </div>

            <ul className="engineering-notes">
              <li><CheckCircle2 size={14} /><span>事务内释放 GPU 卡位 + 触发下一轮调度，无中间超分窗口</span></li>
              <li><CheckCircle2 size={14} /><span>重复完成 / 取消幂等返回；相反终态操作返回 409</span></li>
              <li><CheckCircle2 size={14} /><span>重启时扫描 RUNNING 账本，恢复未到期计时器并清理已到期任务</span></li>
            </ul>
          </section>

          <EventFeed events={events} onSelectTask={(id) => openTaskById(id)} />
        </div>

        <footer className="page-footer">
          <span>Mini AI Computing Platform · FastAPI + SQLite (WAL) + React</span>
          <span>{lastSynced ? `最近同步 ${lastSynced}` : "正在同步"}</span>
        </footer>
      </main>

      <TaskDrawer
        task={selectedTask}
        events={selectedEvents}
        loading={detailLoading}
        actionBusy={Boolean(selectedTask && pendingIds.has(selectedTask.id))}
        onClose={closeDrawer}
        onComplete={(task) => void handleComplete(task)}
        onCancel={(task, reason) => void handleCancel(task, reason)}
      />

      <div className="toast-stack" aria-live="polite">
        {toasts.map((toast) => (
          <div key={toast.id} className={`toast toast-${toast.kind}`}>
            {toast.kind === "error" ? <AlertTriangle size={16} /> : <CheckCircle2 size={16} />}
            <span>{toast.text}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
