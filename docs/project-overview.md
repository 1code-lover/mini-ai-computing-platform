# Mini AI Computing Platform（迷你智算平台）项目全景介绍

> 一份面向答辩、面试和交付评审的项目导读：涵盖**功能完成度核对、技术栈、技术框架、核心亮点与实现思路、验证结果、演进方向**。
> 所有描述均对照当前仓库代码与实机运行结果整理，边界处明确标注“已验证”与“未涉及”的范围。

---

## 1. 项目一句话定位与背景

**Mini AI Computing Platform** 是一个面向 AI 训练/推理场景的轻量级 GPU 任务管理与调度平台（模拟智算集群管理面）。用户可以：

- 通过 Web 控制台或 REST API 提交指定名称、GPU 数量、模拟命令与生命周期的任务；
- 由内置调度器根据 `node-a`（4 卡）、`node-b`（2 卡）两个逻辑节点的实时卡位状态自动放置任务，放不下时进入等待队列并给出排队位置和原因；
- 在网页上查看每台节点逐张 GPU 的占用色块、任务列表与详情抽屉、实时审计事件流，并对任务执行完成、取消，或调整调度策略、隔离节点（cordon）；
- 在进程重启、容器重建甚至 Kubernetes Pod 被删除重建后，依然从持久化存储中恢复调度账本和模拟运行状态，不丢卡位、不超分。

**项目背景（爱诗科技 7 天独立作业）**：视频生成与多模态大模型团队需要一个简化的智算平台原型，考察软件工程与全栈能力、分布式资源调度基础认知、Linux/容器/Kubernetes 理解，以及 Git/测试/交付能力。题目允许自由选技术框架、允许 AI 辅助开发，且**明确不要求真正执行 GPU 计算**。

**重要边界声明（面试红线）**：

- 平台“任务执行”默认由 `MockExecutor`（内存守护线程 Timer）模拟生命周期；提交参数里的 `command`（如 `torchrun ...`）作为元数据记录和展示，不会真正拉起 CUDA 进程或访问显卡。
- 所有“真实实现”的部分是：**调度状态机、GPU 卡位账本、并发不超分约束、事务一致性、接口幂等与乐观锁、故障/重启恢复、前后端交互，以及容器与 Kubernetes 部署清单本身**。

---

## 2. 功能完成情况：作业要求 100% 完成

### 2.1 必做要求逐项核对

| 题号 | 原始要求 | 当前实现 | 状态 |
| --- | --- | --- | --- |
| 任务一-1 | 提交 GPU 计算任务，指定名称和 GPU 数量 | Web 表单 + `POST /api/v1/tasks`；额外支持模拟命令 `command`、自动完成开关 `auto_complete`、模拟时长 `duration_seconds`（1–86400 秒，默认 30 秒） | ✅ 已完成 |
| 任务一-2 | 每个任务只运行在一台节点，不允许跨节点拆分 GPU | 每个任务绑定唯一 `node_name`；可行节点集合要求单节点可分配空闲卡数 `f_n >= g`；即使集群总空闲够但单节点不够，仍保持 `QUEUED` 并明确提示“单节点空闲不足”；`gpu_count > 4`（超过最大单节点 4 卡）直接返回 422 拒绝无意义永久排队 | ✅ 已完成 |
| 任务一-3 | 一个 GPU 同一时刻只能分配给一个任务，不允许超额分配 | 三重防线：进程内 `RLock` 串行化 + SQLite `BEGIN IMMEDIATE` 写事务互斥 + 数据库表 `gpu_allocations` 主键 `PRIMARY KEY(node_name, gpu_index)` 硬约束兜底 | ✅ 已完成 |
| 任务一-4 | 资源充足进入运行状态，不足进入等待队列 | 提交后同步触发调度循环，可放置则转 `RUNNING` 并写入具体卡位索引 `gpu_indices`，否则保持 `QUEUED` | ✅ 已完成 |
| 任务一-5 | 任务完成或取消后释放资源，并尝试调度等待中的任务 | 释放卡位、更新任务终态、写入审计事件、扫描队列补位**在同一个 SQLite 事务内完成**，提交后同步注册新任务的模拟计时器 | ✅ 已完成 |
| 任务一-6 | 查询任务状态和 GPU 资源使用情况 | 任务列表/详情 REST API + 集群资源接口 `GET /api/v1/cluster` + Web 实时监控面板（逐卡占用色块、总利用率、可用卡数、各状态任务数） | ✅ 已完成 |
| 状态要求 | 至少支持 `QUEUED`、`RUNNING`、`COMPLETED`、`CANCELED` | 严格四状态状态机；重复完成/取消幂等返回 200；非法跨终态操作（如对已完成任务取消、对排队任务手动完成）返回 409 | ✅ 已完成 |
| 模拟执行 | 模拟执行器或手动完成方式模拟生命周期 | **两种同时支持**：默认守护 `threading.Timer` 到点自动完成；也可按任务设 `auto_complete=false` 或全局 `AUTO_EXECUTOR=false` 纯手动完成 | ✅ 已完成 |
| 调度策略 | 可自选 FIFO、Best Fit 等并解释原因 | **默认 Best-Fit 紧放置 + 队列回填（`BEST_FIT_BACKFILL`）**，同时支持在线切换 **严格 FIFO（`STRICT_FIFO`）**，Web 与 API 均可一键切换并写审计事件；选择原因见第 5.2 节 | ✅ 已完成 |
| 任务二-1 | Web 页面支持 GPU 任务提交 | 提交表单（名称、GPU 数、模拟命令、时长、是否自动完成、幂等键自动生成）+ 一键生成 4/2/3/1 卡演示任务组 | ✅ 已完成 |
| 任务二-2 | 任务列表及状态展示 | 状态彩色徽标、状态筛选、关键词防抖搜索（250ms）、分页与越界自动回退、队列位置与排队原因展示、详情抽屉查看命令/版本号/事件链 | ✅ 已完成 |
| 任务二-3 | GPU 节点资源使用情况 | 集群总览卡 + 每节点 4/2 个 GPU 插槽逐卡色块可视化（点击色块可打开占用任务详情）、物理空闲 `free_gpus` 与可调度空闲 `available_gpus` 区分展示 | ✅ 已完成 |
| 任务二-4 | 任务完成或取消操作 | 列表与详情抽屉均提供「完成」「取消」按钮，取消支持填写原因；操作携带乐观锁 `version`，版本冲突时前端提示并刷新 | ✅ 已完成 |

### 2.2 超出必做项的工程扩展（均已实现并测试）

1. **双调度策略在线切换与对比演示**：默认 `BEST_FIT_BACKFILL`，可切 `STRICT_FIFO` 观察队首阻塞（Head-of-Line Blocking）差异，切换后立即触发一轮调度。
2. **节点隔离/恢复（`cordon`）**：`PATCH /api/v1/nodes/{node_name}` 将节点标记隔离；正在运行的任务不受影响，但空闲卡不再分配给新任务，方便演示“节点维护期间只出不进”。
3. **乐观锁并发控制（`version` / `expected_version`）**：每次状态变更版本号 +1；多个页面同时操作同一任务时，后提交的过期版本返回 409 `VERSION_CONFLICT`，避免“盲写覆盖”。
4. **幂等提交（`Idempotency-Key`）**：客户端重试或双击携带相同幂等键和相同参数时返回已存在的任务（HTTP 200）而不新建重复任务；同键不同参数返回 409 `IDEMPOTENCY_CONFLICT`。前端自动为每次新提交生成键，并兼容非 HTTPS/非安全上下文环境。
5. **全链路审计事件流**：每次提交、调度、完成、取消、策略变更、节点隔离/恢复、重启恢复都写入 `events` 表；Web 端有全局实时事件流和单任务事件时间线，能回答“这个任务为什么在这个节点上跑”。
6. **崩溃/重启状态恢复**：重启后自动扫描 `RUNNING` 任务，根据已运行时长决定“立即补完成并释放卡位”还是“按剩余时间续跑 Timer”，并在同一事务末尾执行一轮排队补位。
7. **严格输入校验与统一错误结构**：所有写请求模型 `extra="forbid"`（拼错字段如 `auto_complate` 直接返回 422 而不是静默忽略）；统一返回 `{"error": {"code", "message", "details"}}` 结构；未知 `/api` 路径返回 JSON 404 而不会回退成前端 HTML。
8. **HTTP 安全加固与默认回环绑定**：全局响应头 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`；本地脚本和 `docker-compose.yml` 默认只绑定 `127.0.0.1`，避免无登录鉴权的演示平台误暴露公网。
9. **容器与 Kubernetes 完整交付**：多阶段非 root `Dockerfile`、加固 `docker-compose.yml`、Kustomize 编排的 K8s 清单、真实 GPU 工作负载示例 Job 清单，以及一键隔离验收脚本 `scripts/verify_docker_k8s.sh`。

### 2.3 刻意未做的非目标（不是作业遗漏，答辩时按边界说明）

| 非目标项 | 当前取舍与原因 |
| --- | --- |
| 真实 GPU/CUDA 训练执行 | 题目明确不要求真实 GPU 计算；`MockExecutor` 让平台在普通笔记本和 4GB 内存 ECS 上都能演示与压测。代码通过 `TaskExecutor` 协议预留了替换真实执行器的扩展点。 |
| 示例 GPU Job 在真 GPU 节点执行 | `deploy/k8s/example-gpu-job.yaml` 提供了规范的 `nvidia.com/gpu` 申请与节点标签示例，但未在真实 NVIDIA GPU + 设备插件节点上运行（当前验证环境均为无 GPU 主机/kind）。 |
| 异构卡型、MIG 切分、NVLink 拓扑 | 题目固定逻辑集群 4+2 卡、不跨节点；未建模 H100/A100 型号差异、显存配额或 NVSwitch 拓扑亲和性。 |
| 多副本高可用水平扩展 | 由于模拟计时器在单进程内存中、SQLite 位于 RWO（ReadWriteOnce）卷上，刻意固定 Uvicorn `--workers 1`、K8s `replicas: 1` + `Recreate` 策略，优先保证单写者正确性而非假装高可用。 |
| 用户登录鉴权与多租户配额 | 定位为内网单集群演示平台，因此默认只绑回环地址；未实现 RBAC、团队配额、优先级抢占与账单计量。 |

---

## 3. 技术栈与版本清单

### 3.1 后端与数据存储

| 类别 | 技术选型 | 版本 / 说明 |
| --- | --- | --- |
| 编程语言 | Python | 要求 3.11+；开发验证环境 Python 3.12.10（Docker 运行镜像 `python:3.12-slim`） |
| Web 框架 | FastAPI | 0.168.4（基于 Starlette 1.11.2，自带 OpenAPI/Swagger） |
| 数据校验与序列化 | Pydantic | 2.14.4（`BaseModel`、`field_validator`、`ConfigDict(extra="forbid")`、`StrEnum`） |
| ASGI 服务器 | Uvicorn | 0.58.0（固定 `--workers 1`，保证进程内计时器与内存锁语义一致） |
| 数据库 | SQLite（Python 标准库 `sqlite3`） | WAL 日志模式 + `synchronous=FULL` + `BEGIN IMMEDIATE` 写事务；无重型 ORM，直接写参数化 SQL |
| 模拟执行器 | Python `threading.Timer` + `TaskExecutor` 协议 | 守护线程 Timer，接口抽象支持测试替换 `RecordingExecutor` |
| 包与依赖锁定 | uv + `pyproject.toml` + `uv.lock` | 生产依赖导出为 `requirements.lock` 供 Docker 构建逐版本安装 |

### 3.2 前端

| 类别 | 技术选型 | 版本 / 说明 |
| --- | --- | --- |
| UI 框架 | React | 18.3（函数组件 + Hooks） |
| 类型系统 | TypeScript | 5.6（开启 strict，构建前执行 `tsc --noEmit`） |
| 构建工具 | Vite | 5.4（开发服务器将 `/api` 与 `/healthz` 代理到后端 8000；生产构建产物由 FastAPI 直接托管） |
| 图标与样式 | lucide-react 0.468 + 原生 CSS | 无重型 UI 组件库依赖，深色科技风控制台与响应式布局手写可控 |
| 状态与通信 | React Hooks + 原生 `fetch` 封装 | `AbortController` 超时控制、串行自调度轮询、请求竞态丢弃 |
| 单元测试 | Vitest | 2.1（针对轮询/分页/幂等键等纯逻辑函数，6 项测试） |

### 3.3 测试、质量门禁与 CI/CD

- **后端测试**：pytest（≥8.2）+ pytest-cov，共 **29 项测试全过**，代码覆盖率 **96.51%**（门槛设为 ≥90%）。覆盖正常调度、边界条件、并发抢卡、冷启动并发建库、重启恢复、关闭后回调拒绝写库、800 步随机不变量压测、API 契约、YAML 清单与脚本守护测试。
- **代码规范**：Ruff（lint 规则 `E, F, I, UP, B`，行宽 110）同时承担 `ruff check` 和 `ruff format --check`。
- **Shell 与配置守护**：`bash -n`、官方 ShellCheck v0.10.0 0 警告；`pytest` 解析 K8s YAML 与 Compose YAML 校验单副本、RWO、资源请求、非 root 安全上下文和 LF 换行。
- **持续集成（GitHub Actions `.github/workflows/ci.yml`）**：两条并行 Job——`backend`（`uv sync --frozen` → Ruff → pytest 覆盖率门禁）和 `frontend`（Node 22 `npm ci` → `vitest run` → `tsc && vite build`）。
- **本地脚本**：Windows PowerShell `scripts/dev.ps1`、`scripts/test.ps1` 与跨平台 `scripts/dev.sh`、Makefile。

### 3.4 容器与 Kubernetes 交付技术

- **Docker**：多阶段构建（`node:22-alpine` 编译前端 → `python:3.12-slim` 运行后端并拷贝 `frontend/dist`）；非 root 用户 `UID:GID = 10001:10001`。
- **Docker Compose**：官方 Compose v2 实测验证；只读根文件系统 `read_only: true`、`tmpfs` 挂载 `/tmp`、`no-new-privileges:true`、命名卷 `platform-data`、健康检查、默认回环端口绑定 `${BIND_ADDRESS:-127.0.0.1}:${PORT:-8000}:8000`。
- **Kubernetes**：Kustomize（`kubectl apply -k deploy/k8s`）、Deployment、Service（ClusterIP）、ConfigMap、PersistentVolumeClaim（1Gi `ReadWriteOnce`）、Namespace 隔离、`securityContext`（`runAsNonRoot`、UID/GID/fsGroup 10001、`seccompProfile: RuntimeDefault`、`allowPrivilegeEscalation: false`、`capabilities.drop: ["ALL"]`、`readOnlyRootFilesystem: true`）、CPU/内存 `requests`/`limits`、双探针。
- **本地集群验证**：`kind v0.20.0` + `kubectl v1.27.3`（已在 Linux 服务器真实建群、`kind load` 镜像、部署并验证 Pod 重建持久化）。

---

## 4. 技术框架与整体架构

### 4.1 系统分层架构

```mermaid
flowchart LR
    U[浏览器用户] --> SPA[React 18 + TypeScript 控制台]
    SPA -->|REST JSON / fetch| API[FastAPI 路由层 api/*]
    API --> SVC[TaskService 状态机与调度核心]
    SVC -->|持有 service_lock / Timer 管理| EXE[TaskExecutor 接口]
    EXE --> MOCK[MockExecutor 守护 Timer]
    EXE -.生产可替换.-> KJOB[Kubernetes Job Executor 扩展点]
    SVC --> REPO[Repository 参数化 SQL]
    REPO --> DB[(SQLite WAL 文件 / 命名卷 / PVC)]
    MOCK -->|到期回调 complete_task| SVC
    API -->|StaticFiles + 路由回退| SPA
```

### 4.2 后端代码目录与单向依赖原则

```text
backend/app/
├── main.py          # create_app 工厂、lifespan 启停、异常处理器、CORS、安全响应头、静态 SPA 托管
├── config.py        # Settings 数据类：环境变量 DATABASE_PATH / AUTO_EXECUTOR / CORS_ORIGINS / STATIC_DIR
├── models.py        # Pydantic 请求/响应模型、TaskStatus 与 SchedulePolicy 枚举、文本校验
├── api/
│   ├── tasks.py     # 任务提交、分页查询、详情、complete、cancel、任务事件路由
│   ├── cluster.py   # 集群资源查询、策略切换、节点 cordon 路由
│   └── system.py    # 存活探针 /healthz、就绪探针 /api/v1/health、全局事件流
├── service.py       # 核心业务层：状态机校验、写事务边界、调度算法、乐观锁与幂等、Timer 同步与重启恢复
├── repository.py    # 数据访问层：参数化 SQL 增删查改，不自行开启事务（事务由 Service 统一控制）
├── db.py            # 连接管理、WAL/synchronous 初始化、schema.sql 建表迁移、冷启动锁退避、锁异常识别
├── schema.sql       # 6 张表的 DDL、唯一索引与外键约束定义
├── executor.py      # TaskExecutor 协议 + MockExecutor（守护 Timer 字典、token 标识与取消）
└── errors.py        # AppError 业务异常基类与 409/422/404 等错误码定义
```

**分层设计的好处**：
- `Service` 不依赖 FastAPI 的 `Request`/`Response` 对象，可以直接在 pytest 中实例化多个 `TaskService` 指向同一个 SQLite 文件，模拟“多实例/多进程并发写同一集群账本”，而测试时又能注入 `RecordingExecutor` 替换真实 Timer，做到零 `sleep` 猜测时序的精确并发测试。
- 写事务边界集中在 `Service`：所有改配额的流程都是“先拿锁 → 开事务 → 校验并改库 → 同事务内调度补位 → 提交 → 事务外同步 Timer”，避免把数据库连接散落在路由层。

### 4.3 前端组件结构

```text
frontend/src/
├── App.tsx                        # 页面状态编排、筛选/分页/防抖搜索、串行自调度轮询、Toast 提示
├── components/
│   ├── ClusterOverview.tsx        # 集群利用率统计、node-a/node-b 卡片、逐 GPU 色块与 cordon 控制
│   ├── TaskForm.tsx               # 任务提交表单、模拟参数、一键演示任务生成
│   ├── TaskTable.tsx              # 状态徽标、队列位置/原因、分页、完成/取消操作按钮
│   ├── TaskDrawer.tsx             # 侧滑详情抽屉：当前持有卡位、历史落点、命令、版本号、任务事件链
│   ├── EventFeed.tsx              # 全局审计事件滚动流
│   └── StatusBadge.tsx            # QUEUED / RUNNING / COMPLETED / CANCELED 状态标签
├── api.ts                         # 统一 REST fetch 客户端、错误解包、超时中断、幂等头处理
├── logic.ts + logic.test.ts       # 抽离的纯逻辑函数（队列/分页/回退/幂等键等）与 Vitest 单测
├── types.ts / utils.ts            # TS 类型定义与格式化工具
└── styles.css                     # 深色控制台视觉、状态配色、响应式栅格
```

### 4.4 数据模型与 5 条核心不变量

数据库共 6 张表（其中 `schema_meta` 记录 schema 版本号用于幂等迁移）：

| 表名 | 核心字段与约束 | 作用 |
| --- | --- | --- |
| `nodes` | `name` PK、`total_gpus`、`cordoned` | 种子数据固定 `node-a`（4 卡）、`node-b`（2 卡），持久化隔离标记 |
| `settings` | `key` PK、`value` | 持久化当前调度策略 `schedule_policy` |
| `tasks` | `seq` 自增 PK（严格入队顺序）、`id` UUID 唯一、`name`、`gpu_count`、`status`、`node_name`、`duration_seconds`、`auto_complete`、`command`、`version`、`idempotency_key` 部分唯一索引、`started_at`/`finished_at`/`created_at`/`updated_at`、`message` | 任务主记录；`seq` 保证队列顺序不依赖客户端时钟精度 |
| `gpu_allocations` | `(node_name, gpu_index)` 联合 PK、`task_id` FK、`allocated_at` | 当前活跃卡位占用账本；只有活跃运行任务才有行，终态行数为 0 |
| `events` | `id` 自增 PK、`task_id` FK 可空、`event_type`、`from_status`、`to_status`、`node_name`、`message`、`created_at` | 不可篡改式追加审计日志，支持按任务或全局查询 |

始终成立的 5 条不变量：
1. **单节点不拆分**：每个任务最多只有一个 `node_name` 落点。
2. **一卡一租**：`gpu_allocations` 联合主键在数据库层物理阻止同一 `(node_name, gpu_index)` 出现两行。
3. **运行态配额一致**：`RUNNING` 任务的 `gpu_allocations` 行数严格等于 `gpu_count`。
4. **终态零占用**：`COMPLETED` / `CANCELED` 任务的占用行数必须为 0；终态保留的 `node_name` 仅代表**历史落点**，而 `gpu_indices` 一定是 `[]`（当前持有卡位）。
5. **队列确定性**：排队顺序按 `seq ASC`，任何扫描和 `queue_position` 计算都基于此稳定序号。

---

## 5. 核心亮点与实现思路（重点）

### 5.1 严格四状态状态机与幂等操作语义

系统没有用“if 状态字段随手改”的方式，而是在 `service.py` 集中定义允许的状态转移矩阵：

```mermaid
stateDiagram-v2
    [*] --> QUEUED: 提交任务
    QUEUED --> RUNNING: 调度器分配到单节点
    QUEUED --> CANCELED: 取消排队任务
    RUNNING --> COMPLETED: Timer 到期或手动完成
    RUNNING --> CANCELED: 取消并停止 Timer
    COMPLETED --> COMPLETED: 重复 complete 幂等返回
    CANCELED --> CANCELED: 重复 cancel 幂等返回
    COMPLETED --> [*]
    CANCELED --> [*]
```

设计细节：
- **幂等完成/取消**：对已是 `COMPLETED` 的任务再次 complete，直接返回当前对象（HTTP 200），不重复删卡、不重复写审计事件；同理对已是 `CANCELED` 的任务重复 cancel 也幂等成功。
- **拒绝非法跃迁**：对 `QUEUED` 任务调 complete 返回 409（排队任务没运行过，不能假装已完成）；对 `COMPLETED` 调 cancel 或反向操作均返回 409 `INVALID_STATE_TRANSITION`。
- **重复提交与重复操作区分**：网络超时重试靠 `Idempotency-Key` 保证“不会建出两个任务”；页面过期点击靠 `expected_version` 保证“不会覆盖别人的新状态”。

### 5.2 调度算法：为什么默认选 Best-Fit + 回填，同时保留严格 FIFO

把调度拆成两个正交决策：**队列怎么扫**、**节点选哪台**。

| 策略 | 队列扫描 | 队首暂时放不下 | 节点放置 |
| --- | --- | --- | --- |
| `BEST_FIT_BACKFILL`（默认） | 按 `seq` 依次扫描所有 `QUEUED` | 跳过它继续看后面的小任务（回填 Backfill） | Best-Fit 最紧放置 |
| `STRICT_FIFO` | 按 `seq` 依次扫描 | 立即 `break` 停止本轮调度（队首阻塞） | 可行节点内 Best-Fit |

**Best-Fit 数学表达**：设非隔离节点 `n` 当前物理可分配空闲卡数为 `f_n`（cordon 节点不可选），任务申请 `g` 张卡，可行节点集 `F = { n | f_n >= g }`，则选择：

$$
n^* = \arg\min_{n \in F} (f_n - g)
$$

剩余卡数相同时按节点名字典序取最小者保证确定性；在同一节点内挑编号最小的前 `g` 个空闲槽位索引。

**选择原因（答辩可直接口述的两点）**：

1. **Best-Fit 保护大卡机的完整容量，减少碎片**：
   假设简单地按节点名字典序 First-Fit，来一个 1 卡小任务会优先塞进 `node-a`（4 卡），把大卡机切碎。Best-Fit 会把 1 卡任务放进 `node-b`（2 卡剩 1），2 卡任务也优先放进 `node-b`（剩余 0），从而把 `node-a` 的大块完整容量尽量留给只能单机运行的 3–4 卡大任务——这正是“禁止跨节点拆分”约束下最值钱的资源。
2. **回填缓解队首阻塞（Head-of-Line Blocking）**：
   如果队首任务要 3 卡，而当前每台节点最多只剩 1–2 卡，严格 FIFO 会让后面所有 1 卡小任务陪着干等，即使有空闲卡也白白闲置。回填策略在保持大任务原始队列优先级（`seq` 不变）的前提下，允许后面放得下的小任务先利用碎片卡位运行。

**一个能讲清策略差异的真实例子（已写入测试）**：
`node-a` 已占 3 卡（剩 1）、`node-b` 已满（剩 0）。切到 `STRICT_FIFO` 后先交 2 卡任务 `head`、再交 1 卡任务 `tail`：两个都进 `QUEUED`，`tail` 被队首阻塞。在线切回 `BEST_FIT_BACKFILL`：`head` 依然排队（单节点不够 2 卡），`tail` 立刻落到 `node-a` 剩余的 `GPU 3`。

**工程细节**：
- `queue_position`（第几位排队）和 `queue_reason`（例如“单节点空闲不足：需求 3 卡，当前非隔离节点最大空闲 2 卡”或“严格 FIFO 队首阻塞”）直接计算并展示给前端，排队不再是一个黑盒。
- **事件驱动触发，不做后台空转轮询**：只有提交、完成、取消、策略切换、取消 cordon、启动恢复这 6 类事件才触发调度扫描。单轮时间复杂度 $O(Q \cdot N \cdot G_{\max})$（本题 `N=2`、`G_max=4`），非常轻量。

### 5.3 为什么“释放资源 + 唤醒等待任务”必须放在同一个事务里

最容易写出 bug 的调度系统写法是：先在事务 A 里把完成任务改成 `COMPLETED` 并删掉卡位提交，然后在事务 B 里查询空闲资源去启动排队任务。这有两个问题：
1. 外部查询会看到“卡已经空了、但队列还没补位”的中间撕裂状态；
2. 两个并发完成请求如果各自读快照再补位，可能同时认为有 2 张空闲卡，导致超分或重复分配。

本系统的实现方式：
- **进程内 `RLock` + SQLite `BEGIN IMMEDIATE`**：`BEGIN IMMEDIATE` 在事务一开始就申请数据库写锁（而不是等写第一条 SQL 才升级锁），让其他进程/连接无法在旧快照上做“先 SELECT 空闲再 INSERT”的竞争。
- **单事务闭环**：在同一个事务里完成“校验状态和 `expected_version` → 删除该任务卡位行 → 更新任务为 `COMPLETED` → 写事件 → 运行 `_schedule` 计算新落点并插入新卡位行和新事件”。**COMMIT 之后外部读者一次性看到“旧任务结束 + 新任务已 RUNNING”的一致结果**。
- **数据库主键兜底**：即便未来代码改错，`gpu_allocations` 的 `PRIMARY KEY(node_name, gpu_index)` 也会让重复占卡直接触发约束冲突回滚，绝不会悄悄超分。
- **事务提交后再操作 Timer**：先在提交后调用 `executor.cancel` 取消人工完成任务的残留 Timer，再为新调度的 `auto_complete` 任务启动 Timer，避免在持有数据库写锁时等待执行器内部锁。

### 5.4 模拟执行器与 Timer 竞态的精细处理

Timer 线程与用户 HTTP 请求同时触发取消/完成是典型并发雷区，本项目做了四层防护：
1. **先释放执行器内部锁再回调业务层**：Timer 线程触发时，先从 `MockExecutor` 的 `_timers` 字典移除自身并释放执行器锁，然后才调用 `service.complete_task`，避免执行器锁与服务锁交叉死锁。
2. **token 代次标识**：每次 `start` 生成唯一 token，旧 Timer 即使延迟触发也不会误删新注册的同任务 Timer。
3. **终态竞态裁决**：Timer 和用户取消同时竞争进入同一把服务锁，先进入者把任务置为终态；自动回调若是后到的，遇到用户已取消产生的 409 会在内部安静忽略（用户取消优先），不抛未捕获异常。
4. **优雅关闭与全局开关**：
   - 服务关闭时 `_closed` 标志与服务锁互斥，已触发但还没拿到服务锁的 Timer 回调看到 `_closed` 直接退出，不会在 shutdown 后继续写库或抛异常；所有 Timer 都是 daemon 线程，不阻止进程退出。
   - `AUTO_EXECUTOR=false` 是真正的全局开关：调度账本照常运转，但提交、补位、重启恢复任何路径都不会启动自动完成 Timer，便于纯手动演示调度步骤。

### 5.5 进程崩溃 / 重启后的恢复逻辑

内存 Timer 随进程死亡消失，但 SQLite 中的 `RUNNING` 状态已经持久化。`startup()` 的处理思路是用持久化时间戳反推进度：
- 计算 `elapsed = now - started_at`（使用 UTC ISO 时间）：
  - **自动模式且 `elapsed >= duration_seconds`**：该任务在停机期间其实早该跑完了 → 在同一写事务里直接置为 `COMPLETED`、释放卡位、写恢复完成事件；
  - **自动模式且未到期**：按剩余秒数 `duration_seconds - elapsed` 在事务提交后重新注册 Timer，让任务接着原来的生命周期跑，而不是从头计时；
  - **手动模式**：不需要 Timer，保持 `RUNNING` 等人工点击完成。
- 事务末尾再执行一次 `_schedule`：如果刚才补完成释放了卡位，立刻把排队的 `QUEUED` 任务调度上去。
- **冷启动并发建库保护**：多个实例首次同时初始化数据库切换到 WAL 模式时，可能出现短暂 `database is locked`；`Database.initialize()` 提供指数退避重试（单次间隔上限 0.25 秒，总预算 15 秒），配合 `schema_meta` 主键去重保证迁移只成功执行一次。

### 5.6 两个容易混淆的资源指标：`free_gpus` 与 `available_gpus`

集群接口同时返回：
- `free_gpus = total_gpus - allocated_gpus`：**物理空闲卡数**（包括 cordon 隔离节点上的空闲卡）。
- `available_gpus`：**实际可用于调度的空闲卡数**（排除 cordon 隔离节点）。

前端同时展示这两个数并支持 cordon 切换，能直观解释“为什么明明有物理空闲卡，新任务却还在排队”——这是面试中展示对运维调度理解的好细节。

### 5.7 前端交互与状态一致性工程细节

- **防重叠串行轮询**：不用 `setInterval(refresh, 2000)`（慢请求超过 2 秒时会堆积并发请求，返回顺序乱序导致旧数据覆盖新数据），而是上一轮 `await refresh()` 完成后再 `setTimeout` 安排下一轮；页面可见时 2 秒间隔，切到后台标签页（`document.visibilityState !== "visible"`）自动放宽到 5 秒降低服务端压力；组件卸载时 `AbortController` 取消未完成请求。
- **分页越界自动回退**：当用户停留在第 2 页时，最后一页任务状态变化导致当前页为空但总数未归零时，自动回退到最后一个非空页重新请求。
- **搜索防抖**：输入关键词 250ms 防抖后再触发后端查询。
- **幂等键兼容非安全上下文**：优先使用 `crypto.randomUUID()`，在 HTTP IP 访问等非 `secureContext` 环境下自动降级为合法的随机 UUID 格式，不会因浏览器 API 缺失导致提交失败。
- **SPA 与 API 路由共存**：FastAPI 将 `frontend/dist` 中的静态资源挂载并提供 `index.html` 回退支持前端路由，但显式排除 `/api` 路径（访问不存在的接口返回 JSON 404，绝不返回 HTML 页面让前端 JSON 解析崩溃）。

### 5.8 容器与 Kubernetes 设计思路

1. **为什么用多阶段构建**：前端编译需要 Node 和 99 个 npm 包，运行时根本不需要 Node。第一阶段在 `node:22-alpine` 里跑 `npm ci` + `vite build`，只把产物 `dist` 拷贝进 `python:3.12-slim` 运行镜像，减小镜像体积和攻击面。
2. **为什么容器能扛住“只读根文件系统 + 非 root”**：
   - 应用只写两个位置：`/data`（SQLite 数据文件，挂载命名卷或 PVC）和 `/tmp`（挂载 tmpfs/emptyDir）；
   - 镜像构建阶段预先创建 `/data` 并 `chown -R 10001:10001 /data`，运行期以 `UID 10001` 启动，因此根文件系统设为只读也不影响业务写入（验收脚本专门测试了在容器根目录 `touch` 文件必须失败、写 `/data` 和 `/tmp` 必须成功）。
3. **为什么 K8s 刻意单副本 + Recreate + RWO 卷**：
   - SQLite 网络文件锁不可靠且 PVC 通常是 `ReadWriteOnce`（只能挂在一个节点上）；
   - 模拟计时器存在进程内存里，如果 `RollingUpdate` 同时存在新旧两个 Pod，会出现两个进程同时持有各自内存 Timer 和各自内存锁的情况。
   - 因此采用 `replicas: 1` + `strategy: Recreate`（先停旧再启新）+ 单 Uvicorn worker，保证任意时刻只有一个写者进程，Pod 被杀重建后依靠 PVC 里的 SQLite 和启动恢复逻辑复原。
4. **平台 Pod 为什么不申请 `nvidia.com/gpu`**：管理面只负责记账、调度和展示 Web，不跑训练模型；GPU 资源应该留给真正执行训练的 Job。项目单独提供 `example-gpu-job.yaml` 演示真实 GPU Job 应该申请的 `resources.limits: {"nvidia.com/gpu": 1}`、`nodeSelector` 以及对应命名空间，并刻意不放进默认 `kustomization.yaml` 中（避免在没有 GPU 的测试集群里产生永远 Pending 的负载）。
5. **探针分工**：
   - `livenessProbe` 打 `/healthz`（只返回固定 ok，不查数据库）：进程卡死时触发重启，避免数据库短暂抖动把所有容器都重启一遍；
   - `readinessProbe` 打 `/api/v1/health`（做一次轻量数据库读取）：数据库不可用时把 Pod 从 Service 端点摘掉，不接收新流量。

---

## 6. 测试与实机验证结论

### 6.1 自动化测试矩阵

| 测试层 | 内容 | 结果 |
| --- | --- | --- |
| 后端调度与状态机单测 | 单节点不拆分、Best-Fit 紧放置、严格 FIFO 队首阻塞 vs 回填、cordon 行为、幂等完成/取消、非法状态跃迁 409 | 通过 |
| 并发与不变量测试 | 多 `TaskService` 实例、多线程共享同一 SQLite 并发提交/完成、冷启动并发建库 WAL 锁退避、800 步随机操作序列校验 5 条核心不变量 | 通过（不超分） |
| 执行器与恢复测试 | 真实 Timer 到点完成、手动完成后旧 Timer 不误触发、关闭后回调拒绝写库、重启恢复超时/未到期/手动模式、`AUTO_EXECUTOR=false` 全路径不启动 Timer | 通过 |
| API 契约测试 | FastAPI TestClient 覆盖提交/查询筛选/分页/详情/事件/策略切换/节点隔离/错误码/安全响应头/未知字段 422/SPA 路由回退边界 | 通过 |
| 前端测试与构建 | Vitest 6 项纯逻辑单测、TypeScript strict `tsc --noEmit`、Vite 生产构建 | 通过 |
| 静态与配置检查 | Ruff lint & format、ShellCheck 0 警告、K8s YAML 与 Compose YAML Python 解析断言 | 通过 |
| 总体指标 | `pytest` **29 passed**，覆盖率 **96.51%**（`--cov-fail-under=90` 门禁）；GitHub Actions CI 双 Job 配置就绪 | ✅ |

### 6.2 Docker 与 Kubernetes 实机验收（2026-12-27，已真实跑通）

在干净的 Linux x86_64 云服务器（Ubuntu 20.04，非嵌套沙箱）上使用官方 `scripts/verify_docker_k8s.sh` 完整执行两轮全量验收，均退出码 **0**、输出 `ALL REQUESTED RUNTIME CHECKS PASSED`：
- **工具链版本**：Docker Engine `20.10.17`、Compose `v2.6.0`、kind `v0.20.0`、kubectl `v1.27.3`（官方 SHA256 校验）、官方节点镜像 `kindest/node:v1.27.3`。
- **Compose 实机通过项**：原始 Dockerfile 容器内完整编译前端与安装依赖；非 root UID 10001、只读根文件系统、tmpfs 和命名卷；HTTP 调度/回填/幂等/422/取消断言；容器强制重建后 SQLite 与任务恢复。
- **K8s 实机通过项**：kind 集群 19 秒 Ready、`kind load` 本地镜像、`kubectl apply -k` 滚动部署成功、PVC `Bound`、Pod 内 UID 10001 非 root 启动、回环 `port-forward` 提交任务进入 `RUNNING`、**删除 Pod 重建后 PVC 中任务数据完整恢复**。
- **长期运行验证**：在一台 Linux 服务器上以独立 Compose 项目长期运行平台镜像，绑定回环端口 `127.0.0.1:18080`，连续运行超过 16 小时保持健康（healthy），健康检查、Web 首页与集群 API 实时请求均正常。
- **诚实边界**：上述验证中平台容器真实运行在 Docker 与 K8s 集群里，但平台内部的“GPU 计算任务”仍是模拟执行器生命周期。

---

## 7. 快速运行与复现方式

### 7.1 Windows 本地一键启动（无需 Docker）

```powershell
cd <项目根目录>
.\scripts\dev.ps1
# 自动准备 .venv、安装锁定依赖、构建前端并启动单 worker 服务
# 浏览器访问 http://127.0.0.1:8000 （接口文档 http://127.0.0.1:8000/docs）
```

测试门禁一键执行：`.\scripts\test.ps1`。

### 7.2 Linux / macOS 或手动命令

```bash
uv sync --python 3.12
cd frontend && npm ci && npm run build && cd ..
uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

### 7.3 Docker Compose

```bash
docker compose up --build -d
# 默认绑定 127.0.0.1:8000；自定义端口或回环地址：PORT=18080 docker compose up -d
# 停止并保留数据卷：docker compose down
```

### 7.4 Kubernetes（kind / minikube）

```bash
docker build -t mini-ai-computing-platform:1.0.0 .
kind load docker-image mini-ai-computing-platform:1.0.0
kubectl apply -k deploy/k8s
kubectl -n mini-compute rollout status deployment/mini-compute
kubectl -n mini-compute port-forward svc/mini-compute 8000:8000
```

一键隔离实机验收（自动验证构建、持久化、调度断言、kind PVC 与 Pod 重建恢复，并自动清理测试资源）：

```bash
./scripts/verify_docker_k8s.sh               # Compose + kind 全链路
./scripts/verify_docker_k8s.sh --skip-kind   # 只验 Compose
```

---

## 8. 已知局限与生产演进路线

项目文档和代码刻意把“当前能证明的正确性边界”写清楚，面试时这部分能体现架构判断而不是只会堆功能：

1. **从单写到多副本扩展**：
   - 存储从 SQLite 迁移到 PostgreSQL，使用 `SELECT ... FOR UPDATE SKIP LOCKED` 做并发队列消费，或将调度器与 API 网关进程解耦；
   - 用 K8s `Lease` 或数据库 advisory lock 做调度器 **leader election**，确保只有一个主动调度循环，其余 API 副本可水平扩容；
   - 跨服务事件通知采用 Transactional Outbox 避免“数据库提交成功但消息没发出去”的双写不一致。
2. **执行器替换为真实 K8s Job**：
   - `TaskExecutor` 协议已经是抽象接口，可实现 `KubernetesJobExecutor`：任务调度落点从模拟 `node-a/b` 映射为 K8s Job 的 `nvidia.com/gpu` 资源请求和 nodeSelector；
   - 平台不再依赖进程内 Timer 判断完成，而是 watch K8s Job/Pod 状态 + 周期性 reconcile 对账，平台进程自身变成无状态控制面，自然支持多副本。
3. **调度策略进阶**：
   - 回填策略的小任务插队可能导致大任务饥饿，可引入基于预计运行时长的回填窗口（Backfill Window）、队列 Aging 优先级随等待时间提升、按团队配额限制插队比例；
   - 异构算力可扩展 `gpu_type` 标签、显存/利用率多维配额、MIG 规格以及基于 NVLink/PCIe 拓扑的亲和性放置（真实场景建议分配具体 GPU UUID 并上报拓扑）。
4. **安全与生产治理**：增加 OIDC/SSO 登录鉴权、按用户/团队命名空间隔离与配额、镜像白名单与网络策略（NetworkPolicy）、Prometheus 指标暴露与 Grafana 面板。

---

## 9. 关键文件导览（评审/面试按图索骥）

| 想看的主题 | 直接打开这些文件 |
| --- | --- |
| 项目快速上手与必做核对表 | `README.md` |
| 调度核心逻辑与事务边界 | `backend/app/service.py` |
| 模拟 Timer 与竞态控制 | `backend/app/executor.py` |
| 数据库连接、WAL 初始化与恢复入口 | `backend/app/db.py` |
| 6 张表 DDL 与约束 | `backend/app/schema.sql` |
| API 路由与输入校验 | `backend/app/api/*.py`、`backend/app/models.py` |
| 前端页面与组件 | `frontend/src/App.tsx`、`frontend/src/components/*.tsx` |
| 容器与 Compose 编排 | `Dockerfile`、`docker-compose.yml` |
| K8s Kustomize 与 GPU Job 示例 | `deploy/k8s/kustomization.yaml`、`deploy/k8s/03-deployment.yaml`、`deploy/k8s/example-gpu-job.yaml` |
| 一键 Docker/K8s 实机验收脚本 | `scripts/verify_docker_k8s.sh` |
| 深入设计与调度推演 | `docs/design.md`、`docs/scheduling.md`、`docs/api.md`、`docs/testing.md`、`docs/code-review.md` |
