import { useEffect, useRef, useState, type FormEvent } from "react";
import { Cpu, Play, Plus, Terminal } from "lucide-react";
import type { TaskCreatePayload, TaskItem } from "../types";
import { makeIdempotencyKey } from "../logic";

interface Props {
  onSubmit: (payload: TaskCreatePayload, idempotencyKey: string) => Promise<TaskItem>;
  maxNodeGpus: number;
  maxNodeName: string;
}

function suggestedName() {
  const now = new Date();
  const stamp = [now.getHours(), now.getMinutes(), now.getSeconds()]
    .map((value) => String(value).padStart(2, "0"))
    .join("");
  return `train-job-${stamp}`;
}

export function TaskForm({ onSubmit, maxNodeGpus, maxNodeName }: Props) {
  const [name, setName] = useState(suggestedName);
  const [gpuCount, setGpuCount] = useState(2);
  const [autoComplete, setAutoComplete] = useState(true);
  const [duration, setDuration] = useState(60);
  const [command, setCommand] = useState("python train.py --epochs 10");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const idempotencyKeyRef = useRef(makeIdempotencyKey());

  useEffect(() => {
    if (gpuCount > maxNodeGpus) setGpuCount(maxNodeGpus);
  }, [gpuCount, maxNodeGpus]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const cleanName = name.trim();
    if (!cleanName) {
      setError("请填写任务名称");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await onSubmit(
        {
          name: cleanName,
          gpu_count: gpuCount,
          auto_complete: autoComplete,
          duration_seconds: duration,
          command: command.trim() || "python train.py",
        },
        idempotencyKeyRef.current,
      );
      idempotencyKeyRef.current = makeIdempotencyKey();
      setName(suggestedName());
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交失败，请稍后重试");
    } finally {
      setSubmitting(false);
    }
  }

  const fitHint =
    gpuCount === maxNodeGpus
      ? `仅 ${maxNodeName}（${maxNodeGpus} 卡）可容纳该任务；若空闲不足将排队。`
      : gpuCount <= 2
        ? `需要单节点 ${gpuCount} 个空闲 GPU 名额（不跨节点）；Best-Fit 会优先紧凑放置。`
        : `仅 ${maxNodeName}（${maxNodeGpus} 卡）能容纳该任务；空闲不足时进入队列。`;

  return (
    <form className="card submit-card" onSubmit={handleSubmit}>
      <div className="card-title-row">
        <div className="icon-tile icon-violet"><Plus size={19} /></div>
        <div>
          <h3>提交 GPU 计算任务</h3>
          <p className="muted small">创建后立即进入调度器，支持模拟自动完成</p>
        </div>
      </div>

      <label className="field-label" htmlFor="task-name">任务名称</label>
      <input
        id="task-name"
        className="input"
        value={name}
        maxLength={80}
        onChange={(event) => setName(event.target.value)}
        placeholder="例如 llm-sft-exp-01"
        required
      />

      <div className="field-label-row">
        <label className="field-label">申请 GPU 数量</label>
        <span className="muted small mono">gpu_count</span>
      </div>
      <div className="gpu-choice-group">
        {Array.from({ length: Math.max(1, maxNodeGpus) }, (_, index) => index + 1).map((count) => (
          <button
            type="button"
            key={count}
            className={`gpu-choice ${gpuCount === count ? "gpu-choice-active" : ""}`}
            onClick={() => setGpuCount(count)}
          >
            <Cpu size={15} />
            <strong>{count}</strong> 卡
          </button>
        ))}
      </div>
      <p className="field-hint">{fitHint}</p>

      <label className="field-label">执行生命周期</label>
      <div className="segmented-control">
        <button
          type="button"
          className={autoComplete ? "segment-active" : ""}
          onClick={() => setAutoComplete(true)}
        >
          定时自动完成
        </button>
        <button
          type="button"
          className={!autoComplete ? "segment-active" : ""}
          onClick={() => setAutoComplete(false)}
        >
          仅手动完成
        </button>
      </div>
      {autoComplete && (
        <div className="duration-select-wrap">
          <label className="small muted" htmlFor="duration-select">模拟运行时长</label>
          <select
            id="duration-select"
            className="input select-input"
            value={duration}
            onChange={(event) => setDuration(Number(event.target.value))}
          >
            <option value={10}>10 秒（快速演示）</option>
            <option value={30}>30 秒</option>
            <option value={60}>60 秒</option>
            <option value={300}>5 分钟</option>
          </select>
        </div>
      )}

      <label className="field-label" htmlFor="task-command">启动命令（元数据展示）</label>
      <div className="input-icon-wrap">
        <Terminal size={15} />
        <input
          id="task-command"
          className="input"
          value={command}
          maxLength={500}
          onChange={(event) => setCommand(event.target.value)}
          placeholder="python train.py"
        />
      </div>

      {error && <div className="inline-error">{error}</div>}

      <button type="submit" className="btn btn-primary btn-block" disabled={submitting}>
        {submitting ? <span className="spinner" /> : <Play size={16} fill="currentColor" />}
        {submitting ? "正在提交并调度…" : "提交并触发调度"}
      </button>
      <p className="form-footnote">携带 Idempotency-Key 提交，网络重试不会重复创建任务。</p>
    </form>
  );
}
