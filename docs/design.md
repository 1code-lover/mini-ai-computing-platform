# 系统设计与一致性模型

## 1. 设计目标与边界

本项目把重点放在**小型但正确的调度控制面**，而非真实训练框架：

- 正确性优先：任何时刻不出现跨节点拆分、不出现同一 GPU 分配给两个任务、不出现终态任务仍占用卡位。
- 可解释：调度结果、排队原因、策略切换和每次状态变化都有审计记录。
- 可恢复：进程重启后，数据库中的 `RUNNING` 任务不会永远丢失计时器或永久悬挂。
- 明确非目标：不执行真实 CUDA 进程，不处理网络/CPU/内存联合配额，不处理 NVLink 拓扑、MIG 切分或分布式多机 gang scheduling。

## 2. 模块职责

| 模块 | 职责 | 刻意不做什么 |
| --- | --- | --- |
| `models.py` | Pydantic 输入校验、枚举、响应模型 | 不拼 SQL、不触发调度 |
| `repository.py` | 参数化 SQL、查询筛选、卡位增删、事件写入 | 不自行开启事务，事务边界交给 Service |
| `service.py` | 状态机、事务边界、锁、调度循环、Timer 同步 | 不依赖 HTTP 对象，可独立单元测试 |
| `executor.py` | `TaskExecutor` 协议与 `MockExecutor` 守护 Timer | 不直接改数据库，只回调 `service.complete_task` |
| `main.py` / `api/` | HTTP 映射、统一错误结构、静态 SPA 托管 | 不写业务规则 |

这种分层使测试可以用 `RecordingExecutor` 替代真实 Timer，精确模拟「执行结束回调」，无需 `sleep` 猜测时序。

## 3. 数据模型

### 表关系

```text
nodes(name PK, total_gpus, cordoned)
settings(key PK, value)                       -- schedule_policy

tasks(
  seq INTEGER PK AUTOINCREMENT,               -- 严格入队顺序
  id UUID UNIQUE,
  name, gpu_count, status,
  node_name FK -> nodes(name),                -- 当前/历史执行节点
  duration_seconds, auto_complete, command,
  message, created_at, updated_at,
  started_at, finished_at, version,
  idempotency_key UNIQUE (partial index)
)

gpu_allocations(
  node_name, gpu_index,
  task_id FK -> tasks(id),
  allocated_at,
  PRIMARY KEY(node_name, gpu_index)            -- 防一卡多租的最终硬约束
)

events(id PK, task_id FK NULL, event_type, from_status, to_status, node_name, message, created_at)
```

### 不变量（Invariants）

1. **单节点约束**：一个任务最多有一个 `node_name`；一次调度只向某一个 `node_name` 插入 `gpu_count` 条 allocation。
2. **容量约束**：插入的卡位索引从 `0..total_gpus-1` 中排除当前已占用索引后选出；且主键 `(node_name, gpu_index)` 兜底禁止同一物理槽重复占用。
3. **RUNNING 一致性**：`RUNNING` 任务的 allocation 条数等于 `gpu_count`，`node_name` 等于任务落点，`gpu_indices` 为当前持有卡位。
4. **终态释放**：`COMPLETED` / `CANCELED` 对应 allocation 行数为 0。终态保留 `node_name` 仅表示历史落点，不表示继续占用资源。
5. **FIFO 顺序**：队列顺序为 `seq ASC`，由数据库自增序号确定，不依赖客户端时钟精度。

## 4. 状态机

```mermaid
stateDiagram-v2
    [*] --> QUEUED: submit
    QUEUED --> RUNNING: scheduler places on one node
    QUEUED --> CANCELED: cancel
    RUNNING --> COMPLETED: timer or manual complete
    RUNNING --> CANCELED: cancel + stop timer
    COMPLETED --> COMPLETED: idempotent complete
    CANCELED --> CANCELED: idempotent cancel
    COMPLETED --> [*]
    CANCELED --> [*]
```

允许的转移及幂等语义：

| 当前状态 | 操作 | 结果 |
| --- | --- | --- |
| `QUEUED` | 调度器分配 | `RUNNING`，插入卡位、写 `started_at`、事件 `TASK_SCHEDULED` |
| `RUNNING` | complete | `COMPLETED`，释放卡位、写 `finished_at`、触发下一轮调度 |
| `QUEUED` / `RUNNING` | cancel | `CANCELED`，若运行中释放卡位并取消 Timer，触发下一轮调度 |
| `COMPLETED` | complete | 幂等返回当前对象，HTTP 200，不重复写事件 |
| `CANCELED` | cancel | 幂等返回当前对象，HTTP 200，不重复写事件 |
| `COMPLETED` | cancel | HTTP 409 `INVALID_STATE_TRANSITION` |
| `CANCELED` | complete | HTTP 409 `INVALID_STATE_TRANSITION` |
| `QUEUED` | complete | HTTP 409（未运行的任务不能假装已完成） |

### 并发写入的两个层次

- **事务串行化**：所有写操作先获取本进程 `RLock`，再执行 SQLite `BEGIN IMMEDIATE`。`BEGIN IMMEDIATE` 在事务开始即获取数据库写锁，其他进程/连接不能同时基于旧快照做“检查后插入”。
- **乐观锁版本**：HTTP 可传 `expected_version`。如果读取页面后任务已被其他操作更新，且本次不是幂等重复请求，则返回 409 `VERSION_CONFLICT`，前端提示并刷新。

## 5. 一次完成并补位的事务顺序

伪代码：

```text
acquire service_lock
  BEGIN IMMEDIATE
    row = SELECT task WHERE id = ?
    validate transition and expected_version
    DELETE FROM gpu_allocations WHERE task_id = ?
    UPDATE tasks SET status='COMPLETED', finished_at=..., version=version+1 ...
    INSERT INTO events ... ('TASK_COMPLETED')
    starts = schedule_queued(conn):
      for each QUEUED task ORDER BY seq:
        compute feasible non-cordoned nodes from committed allocations + in-tx placements
        choose Best-Fit node or apply strict-FIFO break
        UPDATE task -> RUNNING
        INSERT allocations   -- PK guard still active inside same transaction
        INSERT event         -- TASK_SCHEDULED
  COMMIT                    -- 状态、卡位、后续补位同时对外可见
  executor.cancel(task_id)  -- 若来自人工完成，取消残留 Timer
  start timers for newly scheduled auto tasks
release service_lock
```

关键点是：**释放资源和调度等待者不在两个独立事务里**。外部读者看不到“资源已释放但还没补位”的中间状态，也不会出现两个并发完成请求各自读到旧空闲量从而超额补位。

## 6. 取消与 Timer 回调竞态

Timer 到点与用户点击取消可能同时发生：

1. `MockExecutor` 的 Timer 线程先从自己的 `_timers` 字典移除自身句柄并释放执行器锁，**然后**才调用 `service._handle_auto_complete`。
2. 两条路径最终都进入 `TaskService` 的同一把服务锁和同一个写事务。
3. 先到者把任务变成终态并删除 allocations；后到者读取到已是终态：若目标是同一终态则幂等返回，若目标是相反终态则按规则返回 409（自动回调内部吞掉 409，因为用户取消已经获胜）。
4. `MockExecutor` 以 token 标记每次 `start`，旧 Timer 即使晚触发，也不会误删新注册的 Timer 条目。

## 7. 崩溃与重启恢复

### 风险来源

SQLite 事务可以保证“已提交的数据不丢”，但进程内的 Python Timer 随进程死亡而消失。因此重启后可能出现：

- 数据库中仍是 `RUNNING`、但真实模拟时长早已结束的任务；
- 数据库中仍是 `RUNNING`、但只运行了一半的任务。

### `startup()` 恢复逻辑（默认 `AUTO_EXECUTOR=true`）

1. 初始化阶段使用带 15 秒总预算退避重试的 `Database.initialize()` 处理并发首次切换 WAL 的锁窗口，并在写事务内迁移/种子 `schema_meta`（主键去重）和默认节点；运行期事务采用 SQLite 默认 `synchronous=FULL`。
2. 开启写事务读取所有 `RUNNING` 行，用 `now - started_at` 计算已运行时间：
   - 自动模式且已运行时长 ≥ `duration_seconds`：直接在同一事务标记 `COMPLETED`、释放卡位并记录恢复事件；
   - 自动模式且未到期：计算剩余秒数，事务提交后重新注册 Timer；
   - 手动模式：无需 Timer，继续保持 `RUNNING` 等待人工操作。
3. 在同一事务末尾执行一次 `_schedule`：把恢复释放出的容量立即分配给 `QUEUED` 任务。
4. 提交事务后启动恢复的剩余 Timer 和新调度出的自动任务 Timer。

补充边界：服务关闭时 `_closed` 标记与服务锁互斥，已经进入 Timer 回调但尚未进入服务锁的任务会在看到 `_closed` 后直接返回，不会在关闭后继续写库。**全局 `AUTO_EXECUTOR=false` 模式**下调度账本与队列放置照常工作，但任何路径都不启动模拟完成 Timer，启动恢复也不自动完成超时任务，所有运行中任务统一等待手动 complete 释放资源。

### 尚未消除的极端窗口

「DB 提交成功」到「进程内 Timer 注册完成」之间若进程被 `SIGKILL`，新任务会暂时无本地 Timer；下次启动仍会被上述恢复逻辑兜底扫描。生产系统中不应依赖内存 Timer，而应使用外部工作负载控制器和事件监听（见下节）。

## 8. 多副本扩展边界

当前模拟执行器选择单进程模型，因此：

- Uvicorn 固定 `--workers 1`；Docker/K8s 固定 `replicas: 1`、`strategy: Recreate`、PVC `ReadWriteOnce`。
- `Recreate` 先停旧 Pod 再启新 Pod，避免滚动更新期间两个 Pod 同时认为自己在调度，或在短暂双写后只有一个进程能恢复 Timer。

若要水平扩展，建议路线：

1. **存储迁移**：SQLite 换 PostgreSQL。调度队列查询使用 `SELECT ... FOR UPDATE SKIP LOCKED`（或将调度 leader 与 API worker 解耦）。
2. **调度器 leader election**：通过 K8s Lease 或数据库 advisory lock 保证任意时刻只有一个主动调度循环；API 实例仍可多副本。
3. **执行状态外置**：把 `MockExecutor` 替换为 Kubernetes Job Executor，任务运行状态由 K8s Job/Pod watch + 周期性 reconcile 重建，平台进程本身无状态。
4. **Outbox / 消息队列**：跨服务通知采用 Transactional Outbox，避免「DB 已改、MQ 未发」的双写不一致。
