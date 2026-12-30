# Mini AI Computing Platform（迷你智算平台）

面向 GPU 计算场景的轻量级任务管理与调度系统：提供 Web 控制台、REST API、事务级 GPU 卡位调度、模拟任务生命周期、实时资源视图、审计事件，以及 Docker / Kubernetes 交付配置。

> 定位说明：默认 `MockExecutor` 只模拟任务生命周期，**不会启动真实 GPU 训练进程**。调度账本、并发约束、资源释放、故障恢复和前后端交互均真实实现并经过自动化测试。

![控制台桌面截图](docs/screenshots/dashboard.png)

---

## 1. 必做要求完成情况

| 要求 | 实现情况 |
| --- | --- |
| 固定集群 `node-a: 4`、`node-b: 2` | 初始化持久化到 `nodes` 表，前端逐卡可视化 |
| 指定名称和 GPU 数量提交任务 | Web 表单 + `POST /api/v1/tasks` |
| 每个任务只落一台节点，不跨节点拆分 | 单 `node_name` 绑定 + 节点内选卡；总空闲够但单节点不够时保持 `QUEUED` |
| 一卡同一时刻只属于一个任务 | `gpu_allocations` 表 `PRIMARY KEY (node_name, gpu_index)` 数据库硬约束 |
| 资源充足运行、不足排队 | 提交即触发调度；不满足单节点容量则 `QUEUED` 并展示原因与队列位置 |
| 完成或取消释放并尝试调度等待任务 | 删除卡位占用、更新状态、插入事件、执行队列调度均在一个事务内完成 |
| 查询任务状态与 GPU 使用情况 | REST API + 前端可配置自动刷新（上次请求完成后间隔 2 秒，慢响应不重叠） |
| 状态 `QUEUED / RUNNING / COMPLETED / CANCELED` | 严格状态机；重复完成/取消幂等返回；冲突终态转换返回 409 |
| 模拟执行或手动完成 | 支持守护线程定时自动完成（可配 10s–5min）和纯手动完成两种模式 |
| 调度算法及原因说明 | 默认 **Best-Fit 节点放置 + FIFO 队列扫描回填**，可在线切换 **严格 FIFO**；详见 [调度策略文档](docs/scheduling.md) |
| Web 完整操作链路 | 提交、筛选/分页、卡位图、完成/取消、策略切换、节点 cordon、详情与事件时间线 |

**额外工程能力**：SQLite WAL 与 `BEGIN IMMEDIATE` 并发事务、跨进程/多实例不超额分配验证、乐观锁 `version`、`Idempotency-Key` 防重复提交、服务重启恢复 `RUNNING` 计时器、节点 cordon（保留运行任务、暂停新分配）、Docker 多阶段构建、K8s 非 root/只读根文件系统/RWO 单副本清单。

---

## 2. 5 分钟启动

### 环境要求

- Python 3.11+（本机验证 Python 3.12.10）
- Node.js 18+（本机验证 Node.js 22）
- 推荐安装 [uv](https://docs.astral.sh/uv/)；也可使用标准 `python -m venv` + `pip`

### 方式 A：Windows 一键启动（本地推荐）

项目已内置 `scripts/dev.ps1`，会自动准备 `.venv`、依赖并重新构建前端产物，随后启动单进程服务。由于系统未内置登录认证，本地脚本默认只监听回环地址 `127.0.0.1`。在解压后的项目根目录（`mini-ai-computing-platform/`）中执行：

```powershell
.\scripts\dev.ps1
```

浏览器打开：

- Web 控制台：<http://localhost:8000>
- Swagger API 文档：<http://localhost:8000/docs>

如需热更新后端代码：

```powershell
.\scripts\dev.ps1 -Reload
```

如需让同一局域网设备访问演示页面（无认证环境请谨慎开放），显式指定绑定地址：

```powershell
.\scripts\dev.ps1 -BindHost 0.0.0.0
```

### 方式 B：手动命令（Windows / Linux / macOS 通用）

```bash
# 1. 安装后端依赖
uv sync --python 3.12

# 2. 构建前端（FastAPI 会直接托管 frontend/dist）
cd frontend
npm ci
npm run build
cd ..

# 3. 启动单 worker 服务（默认只绑本机回环 127.0.0.1；需开放局域网时显式改 --host 0.0.0.0，注意平台本身无登录鉴权）
uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Linux / macOS 也可执行（默认绑定 `127.0.0.1`，可用 `BIND_HOST=0.0.0.0 ./scripts/dev.sh` 显式开放局域网）：

```bash
chmod +x scripts/dev.sh
./scripts/dev.sh
```

### 方式 C：前后端分离开发模式

```bash
# 终端 1：后端（自动重载代码，不改 worker 数）
uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload

# 终端 2：Vite 开发服务器（已将 /api 与 /healthz 代理到 8000）
cd frontend
npm ci
npm run dev
# 打开 http://localhost:5173
```

### 方式 D：Docker Compose（需本机安装 Docker）

```bash
docker compose up --build -d
# 默认只绑 127.0.0.1:8000，访问 http://localhost:8000；数据持久化到命名卷 platform-data
# 自定义回环端口：PORT=18080 docker compose up --build -d
# 确需局域网访问（平台无登录鉴权，请在可信内网）：BIND_ADDRESS=0.0.0.0 docker compose up -d
docker compose logs -f platform
docker compose down
```

在**正常（非嵌套沙箱、内存充足）的 Linux 机器**上，也可以执行一键运行时验收脚本，自动验证镜像构建、非 root/只读根文件系统、命名卷持久化、容器重建后的任务恢复，以及 kind 集群 Deployment/PVC/Pod 重建后的数据持久化（默认测试完自动清理隔离资源，`--keep` 会同时保留 `compose.yml` 所在临时目录并打印路径）：

```bash
chmod +x scripts/verify_docker_k8s.sh
./scripts/verify_docker_k8s.sh --skip-kind   # 仅 Docker Compose
./scripts/verify_docker_k8s.sh               # Compose + kind（建议可用内存 ≥ 2 GiB）
```

### 运行配置环境变量

| 环境变量 | 默认值 | 作用 |
| --- | --- | --- |
| `DATABASE_PATH` | `data/minicompute.db` | SQLite 文件路径；建议每个实例使用独立本地盘路径 |
| `AUTO_EXECUTOR` | `true` | 设为 `false` 时关闭全部模拟完成 Timer（含启动恢复超时自动完成），但任务仍正常调度，需手动完成释放资源 |
| `STATIC_DIR` | `frontend/dist` | FastAPI 托管的前端构建目录 |
| `CORS_ORIGINS` | `localhost:5173`、`127.0.0.1:5173` | 逗号分隔的允许跨域 Origin 列表 |

---

## 3. 推荐演示流程（2 分钟）

1. 点击底部「生成 4 个演示任务（4/2/3/1 卡）」，或在终端执行 `python scripts/seed_demo.py`。
2. 在初始空闲集群下，前两个任务分别占满 `node-a`（4 卡）和 `node-b`（2 卡），后两个任务进入 `QUEUED`（若集群已有占用则按实时空闲调度）。
3. 对第一个运行中任务点击「完成」：
   - 释放它的卡位并在同一事务内触发下一轮调度；
   - 若释放资源仍不够队首的 3 卡任务，1 卡小任务会在默认 Best-Fit 回填策略下先补位；
   - 切换为「严格 FIFO」后可对比队首阻塞效果。
4. 点击任意任务行或已分配的 GPU 色块，打开右侧详情抽屉查看命令、版本号和完整状态流转审计。
5. 点击节点右上角「隔离节点」，观察现有任务继续运行、新任务不再分配到该节点；再点击「恢复调度」。
6. 提交「定时自动完成」的 10 秒任务，观察进度条推进并在到期后自动变为 `COMPLETED`。

---

## 4. 架构概览

```text
React 18 + TypeScript (Vite)
        │  REST / JSON，2s 可配置轮询，乐观锁 version
        ▼
FastAPI (Uvicorn, 1 worker)
        ├── TaskService        状态机、参数与版本校验、启动恢复
        ├── Scheduler          Best-Fit 节点放置 / FIFO 或回填队列策略
        ├── MockExecutor       守护 Timer；回调时按 DB 当前状态幂等完成
        └── Repository         参数化 SQL、事件审计、卡位账本
                │
                ▼
SQLite (WAL + BEGIN IMMEDIATE)
  nodes / settings / tasks / gpu_allocations(PK: node, gpu_index) / events
```

### 目录结构

```text
.
├── backend/app/            FastAPI 应用、领域模型、调度事务、模拟执行器
├── frontend/src/           React TypeScript 控制台与组件
├── tests/                  调度规则、状态机、并发竞态、重启恢复、API、清单测试
├── deploy/k8s/             Namespace / ConfigMap / PVC / Deployment / Service / GPU Job 示例
├── scripts/                一键启动、全量检查、演示数据脚本
├── docs/                   设计、调度、API、K8s、测试、答辩与 AI 使用记录
├── Dockerfile              前端构建 + Python slim 非 root 多阶段镜像
├── docker-compose.yml      本地单容器编排与数据卷持久化
└── pyproject.toml          Python 依赖、pytest 和 Ruff 配置（含 uv.lock）
```

---

## 5. 关键设计决策

- **卡位账本而非只维护计数器**：分配具体 `gpu_index`，数据库复合主键直接阻断重复卡位，页面可以精确显示 `node-b [0]` 被哪个任务占用。`tasks.node_name` 在终态后保留作为“历史落点”，当前真实占用只看 `gpu_indices` 和 `gpu_allocations`。
- **SQLite `BEGIN IMMEDIATE` + 进程内 `RLock`**：所有会改变配额的操作串行进入写事务，调度结果与卡位插入一起提交。即使多个 `TaskService` 实例共享同一 SQLite 文件，写事务仍由数据库互斥，测试已验证不超分。
- **DB 提交后再同步 Timer，但保持服务锁不释放**：避免「DB 已取消但新 Timer 才启动」的窗口；Timer 回调绝不持有执行器内部锁去抢服务锁，避免锁顺序反转。
- **幂等与并发控制分层**：`Idempotency-Key` 处理网络重试重复提交（相同参数返回原任务，不同参数返回 409）；`expected_version` 防止两个页面用旧版本互相覆盖；同一终态重复操作幂等成功，相反终态操作返回 409。
- **单活动实例边界**：SQLite 在 RWO PVC 上配合 `Recreate` + `replicas: 1`，并且模拟 Timer 是进程内状态。生产横向扩容需替换为 PostgreSQL、外部队列/执行器和 leader election，详见设计文档。

---

## 6. API 速览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/v1/tasks` | 提交任务，支持 `Idempotency-Key` 请求头 |
| `GET` | `/api/v1/tasks` | 分页查询，参数 `status`（可重复）、`node`、`q`、`limit`、`offset` |
| `GET` | `/api/v1/tasks/{id}` | 单个任务详情 |
| `POST` | `/api/v1/tasks/{id}/complete` | 完成 `RUNNING` 任务并释放、补位 |
| `POST` | `/api/v1/tasks/{id}/cancel` | 取消 `QUEUED` 或 `RUNNING` 任务，可传 `reason` |
| `GET` | `/api/v1/tasks/{id}/events` | 指定任务审计事件 |
| `GET` | `/api/v1/cluster` | 节点卡位、汇总指标和当前调度策略 |
| `PATCH` | `/api/v1/cluster/policy` | 切换 `BEST_FIT_BACKFILL` 或 `STRICT_FIFO` |
| `PATCH` | `/api/v1/nodes/{name}` | 设置 `{"cordoned": true/false}` |
| `GET` | `/api/v1/events` | 集群全局事件 |
| `GET` | `/healthz`、`/api/v1/health` | K8s 存活探针 / 含数据库读取的就绪检查 |

完整参数、返回示例和错误码见 [docs/api.md](docs/api.md)。

---

## 7. 测试与代码质量

Windows 一键检查（Ruff lint + 格式检查 + pytest 覆盖率门槛 90% + 前端 Vitest 单测 + TypeScript/Vite 构建）：

```powershell
.\scripts\test.ps1
```

手动运行：

```bash
uv run ruff check backend tests
uv run ruff format --check backend tests
uv run pytest --cov=backend.app --cov-report=term-missing
cd frontend && npm run test && npm run build
```

最近一次完整验证为 **pytest 29 项全过（覆盖率 96.51%）+ Vitest 6 项单测全过 + 前端构建通过**，且 **Docker Compose 与 kind/Kubernetes 运行时全链路已于 2026-12-27 在一台干净的 Linux x86_64 主机上真实跑通（退出码 0，`ALL REQUESTED RUNTIME CHECKS PASSED`）**：环境为 Docker Engine `20.10.17`、Compose `v2.6.0`、kind `v0.20.0`、kubectl `v1.27.3`、官方节点镜像 `kindest/node:v1.27.3`。实测覆盖原始 Dockerfile 多阶段镜像完整构建、非 root `UID=10001`、只读根文件系统/tmpfs/命名卷、调度回填与幂等/422/取消 HTTP 断言、容器强制重建后的 SQLite 与计时器恢复，以及 kind 集群创建、`kind load`、Kustomize 部署滚动完成、PVC `Bound`、Pod 非 root UID、删除 Pod 后 PVC 数据持久化。长期运行的 Compose 服务容器也已实测健康运行并返回 Web 页面与集群接口。临时测试资源由脚本 trap 自动清理，未改动宿主机全局 Docker 配置。边界不变：任务执行仍由 MockExecutor 模拟，不代表真实 NVIDIA GPU/CUDA 训练；平台在 kind 中以 `mini-compute` 命名空间单副本运行，不等于生产级多副本高可用。详见 [docs/testing.md](docs/testing.md) 与 [docs/code-review.md](docs/code-review.md)。

---

## 8. 文档索引

- [项目全景介绍（功能、技术栈、架构亮点与实现思路）](docs/project-overview.md)
- [系统设计与一致性模型](docs/design.md)
- [调度算法、示例与复杂度](docs/scheduling.md)
- [REST API 说明](docs/api.md)
- [Linux 容器、Kubernetes 与 GPU 接入认知](docs/k8s.md)
- [测试矩阵与验证边界](docs/testing.md)
- [项目答辩讲稿与高频追问](docs/interview-guide.md)
- [AI 辅助开发记录](docs/ai-usage.md)
- [二次代码审查与优化路线](docs/code-review.md)
