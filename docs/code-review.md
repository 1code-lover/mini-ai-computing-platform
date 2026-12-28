# 二次代码审查报告：缺陷修复、工程权衡与演进路线

本报告记录对 Mini AI Computing Platform 的一次独立复核。审查原则是把问题分成三类：

1. **高置信度缺陷**：已经能通过代码路径、复现脚本或边界测试确认，补回归测试后直接修复；
2. **刻意的工程权衡**：在当前题目约束（6 张卡、单活动实例、4 个状态）下合理，不应为了“显得高级”盲目推翻；
3. **面向生产的演进项**：涉及认证、多副本、失败语义或真实执行器等范围变化，给出优先级与实现路径，本次不擅自改动题目约定的状态机和接口语义。

## 1. 审查方法与已验证结论

- **人工静态走读**：覆盖事务边界、锁顺序、Timer 生命周期、SQLite PRAGMA、HTTP 异常映射、Pydantic 契约、前端轮询时序、分页、幂等键生成、启动脚本、Compose 与 K8s 配置。
- **随机状态机压测**：
  - 审查过程中在独立临时数据库跑了 3000 步随机操作（提交、完成、取消、Timer 回调、切换策略、切换 cordon）；
  - 另将固定随机种子（`20261224`）的 800 步不变量测试固化进 `tests/test_audit_regressions.py`，后续每次测试自动执行；
  - 每一步直接查 SQLite 校验：非 `RUNNING` 零卡位、`(node_name, gpu_index)` 无重复、每个 `RUNNING` 在其 `node_name` 下卡位数等于 `gpu_count`、每节点占用不超过总卡数。
- **冷启动并发专项**：
  - 修复前：24 个并发初始化线程首次切换 WAL 时复现 `sqlite3.OperationalError: database is locked`；
  - 修复后：回归测试每次执行 5 轮 × 24 线程并发初始化新库，额外连续重复 5 次测试共累计 **720 次并发冷启动初始化**全部成功，且 `schema_meta` 始终只有 1 行、`synchronous=FULL`。
- **最终全量门禁**：
  - Ruff lint + format check 通过；
  - `pytest`：**28 passed**（补充运行时验收脚本守护测试后最新为 **29 passed**），`backend.app` 总覆盖率 **96.51%**（门槛 90%）；
  - `vitest run`：**6 passed**（前端纯逻辑单测）；
  - `tsc --noEmit && vite build`：通过。

核心调度账本（卡位表主键、`BEGIN IMMEDIATE`、释放与补位同事务、Timer 回调按最新 DB 状态处理）在压测与并发测试中未出现超分或卡位泄漏。

---

## 2. 已确认并修复的缺陷

### 2.1 多实例首次冷启动并发建库会触发 `database is locked`（高优先级）

- **原因**：`Database.initialize()` 在显式写事务之外直接执行 `PRAGMA journal_mode = WAL` 和 `executescript(...)`。SQLite 切换 journal 模式和 `executescript` 隐式提交不受随后 `BEGIN IMMEDIATE` 的保护；多个进程在全新数据库首次启动时会互相打断锁切换。
- **附加问题**：`schema_meta(version)` 原来没有主键，初始化去重依赖 `WHERE NOT EXISTS`；一旦在事务外并发插入，可能写入两行版本记录。
- **修复**：
  - `initialize()` 对锁/忙类 `OperationalError` 做有上限（15 秒总预算）的指数退避重试；
  - `schema_meta.version` 设为主键，并加上旧版无主键表的 `BEGIN IMMEDIATE` 内原地迁移；
  - 去掉只在初始化连接设置的 `synchronous=NORMAL`，统一使用 SQLite 默认的每连接 `synchronous=FULL`（对资源账本更稳妥）。

### 2.2 `AUTO_EXECUTOR=false` 配置不生效（高置信度功能缺陷）

- **复现证据**：以 `Settings(auto_executor=False)` 创建 `auto_complete=True` 任务，修复前注入的执行器仍记录到 1 次 Timer 启动。Docker Compose 与 K8s ConfigMap 都暴露了这个环境变量，属于“配置写了但代码不读”。
- **修复后语义**：
  - `auto_executor=False` 时调度器与账本照常工作，但不为任何自动完成任务注册模拟 Timer，启动恢复也不自动完成已超时的模拟任务，统一由用户手动完成释放资源；
  - 仅关闭 `TaskService` 或单个任务的 `auto_complete=false` 都不影响队列自动调度。

### 2.3 服务关闭瞬间已从 Timer 字典弹出的回调仍能改库（边界竞态）

- **原因**：`MockExecutor` 在触发回调前会释放内部锁并移除 Timer；`shutdown()` 只能取消尚未弹出的 Timer。若回调已取出但正在等待服务锁，`shutdown()` 完成后它仍可能执行 `complete_task`。
- **修复**：`_handle_auto_complete` 在持有服务 `RLock` 时检查 `_closed`，关闭后直接忽略；`TaskService` 关闭后不允许用原实例重复 `startup()`（防止绕过已关闭的 `MockExecutor`）。

### 2.4 请求体未知字段被静默忽略（API 安全与易用性）

- **复现证据**：提交 `{"name":"typo","gpu_count":1,"auto_complate":false}`（把 `auto_complete` 拼错）原来返回 `201`，且任务按默认值 `auto_complete=True` 自动运行。
- **修复**：所有写请求模型继承 `RequestModel(ConfigDict(extra="forbid"))`。字段拼写错误返回 `422 VALIDATION_ERROR`，不会落库。

### 2.5 HTTP 错误契约存在三处不一致

- **原因与修复**：
  1. 原先把所有 `sqlite3.OperationalError` 一律映射为 `503 DATABASE_BUSY`，连 `no such table` 这类服务端 schema 故障也被误导成“锁繁忙”。现在只把包含 `locked`/`busy` 的错误映射为 `503 DATABASE_BUSY`，其余记异常日志并返回 `500 DATABASE_ERROR`。
  2. 未预期异常原先生成 Starlette 纯文本 `Internal Server Error`。现在增加兜底 `Exception` handler，统一返回 `{"error":{"code":"INTERNAL_ERROR","message":"...","details":null}}`，同时避免把内部异常文本泄露给客户端。
  3. 构建产物存在时，精确请求 `/api` 原来会被 SPA fallback 返回 `index.html`（HTTP 200 HTML）。现在 `/api` 和 `/api/` 前缀一样返回 404 JSON。
- **附加加固**：HTTP 响应增加 `X-Content-Type-Options: nosniff` 和 `X-Frame-Options: DENY`。

### 2.6 前端固定间隔轮询在慢响应下会“自我饿死”（高价值前端缺陷）

- **原因**：原先用 `setInterval(2000)` 触发请求，而 `refresh` 只应用“最新一次请求序号”的响应。如果后端持续响应耗时大于 2 秒，每个请求返回时后面都已经发出了更新序号的请求，所有响应都会被丢弃；同时请求没有超时上限。
- **修复**：
  - 改成**上一次刷新完成后才调度下一次**的自调度 `setTimeout`，慢响应只降低刷新频率、绝不并发堆积；页面隐藏时退避到 5 秒间隔；
  - `fetch` 增加 8 秒 `AbortController` 超时，超时与断网提示明确；
  - 收到 HTTP 4xx/5xx 响应说明 HTTP 服务可达，不再误把页面顶部状态切成“连接断开”。

### 2.7 筛选分页最后一页缩小后会停在越界空页

- **原因**：用户位于 `offset=50` 的第 2 页时，后台自动完成使该筛选结果从 60 条降到 40 条，下一次查询返回 `items=[]`、`total=40`，页面误显示“当前筛选条件下没有任务”。
- **修复**：纯函数 `validPageOffset(offset, total, pageSize)` 将偏移收敛到最后一个非空页并触发重取；`total=0` 时归 0。已用 Vitest 覆盖边界值。

### 2.8 局域网 HTTP 访问时 `crypto.randomUUID()` 可能不可用

- **原因**：`crypto.randomUUID` 仅在安全上下文（HTTPS 或 localhost）保证存在。若用户用 `http://192.168.x.x:8000` 打开无认证演示页，表单初始渲染和演示按钮可能抛错。
- **修复**：封装 `makeIdempotencyKey()`：优先原生 `randomUUID`；不可用或抛异常时用 `getRandomValues` 构造 UUID v4；Web Crypto 完全不可用时退化为时间戳加随机串（满足后端 1–128 位可打印字符约束）。

### 2.9 每次序列化任务都加载整张等待队列表（扩展性浪费）

- **原因**：`_serialize_many` 为算 `queue_position`，在每次列表轮询和详情请求中都调用 `repo.list_queued()` 读取全部排队任务的整行字段。队列积压到数万条时，每次轮询会把所有行拉成 Python Row。
- **修复**：新增 `queue_positions_for(conn, task_ids)`，用 SQLite 窗口函数 `ROW_NUMBER() OVER (ORDER BY seq)` 配合 CTE 只返回当前请求涉及任务的 `id/position` 映射，不再把全队列整行拉进应用内存。补充大队列分页位置回归测试。

### 2.10 本地开发默认监听全网卡与前端旧构建缓存

- **原因**：项目没有登录认证，而 `scripts/dev.ps1`、`dev.sh` 默认绑定 `0.0.0.0`，局域网内其他人可直接提交/取消任务或切换策略；另外旧脚本只在 `dist` 不存在时构建前端，更新源码后容易继续运行旧的 `dist`。
- **修复**：
  - 本地脚本默认绑定 `127.0.0.1`，需要局域网访问时显式传 `-BindHost 0.0.0.0` 或 `BIND_HOST=0.0.0.0`（Docker/K8s 容器内部仍按要求监听 `0.0.0.0`）；
  - 启动脚本每次运行 `npm run build`（缺 `node_modules` 时先 `npm ci`），避免旧产物；
  - Compose 同步增加 `read_only: true`、`/tmp` tmpfs 和 `no-new-privileges:true`；
  - 前端 GPU 选择上限从硬编码 `[1,2,3,4]` 改为根据集群最大单节点卡数生成，演示说明补充“初始空闲集群”前提。

---

## 3. 审查后确认属于“合理权衡”、不应误报为缺陷的点

1. **每个 `RUNNING` 任务一个守护 Timer 会不会线程爆炸？**
   在本题拓扑下，一任务至少占 1 卡且不能跨节点，全集群同时最多 6 张卡，因此同时运行的任务最多 6 个、Timer 最多 6 个。把它夸大为当前线程爆炸风险不准确。只有当未来放开更大拓扑时，才值得改成单调度循环（最小堆 + `Condition` 或 `asyncio`）。
2. **为什么不用多 worker 和 `replicas: 3`？**
   SQLite 文件锁 + 进程内 Timer 明确属于单活动实例架构。当前 Uvicorn `--workers 1`、Deployment `replicas: 1`、`Recreate`、PVC `ReadWriteOnce` 四者相互一致，是主动边界声明而非漏配。
3. **终态任务保留 `node_name` 是否表示还占资源？**
   不是。`node_name` 是历史落点，当前占用只由 `gpu_indices` / `gpu_allocations` 决定；测试中强制断言非 `RUNNING` 的 allocation 行数为 0。
4. **没有 `FAILED`、重试、优先级是否是漏做必做需求？**
   作业明确只要求 `QUEUED/RUNNING/COMPLETED/CANCELED`，这四项均已实现。`FAILED` 与重试属于生产增强，实施时应显式演进状态机和迁移脚本，而不是偷改现有状态语义。

---

## 4. 面向真实智算平台的优化路线（按优先级，不在本次强行改语义）

### P0：多用户开放前必须具备的安全边界

1. **认证、RBAC 与团队配额**：接入公司 SSO/OIDC；区分 Viewer（只读）、Engineer（提交/取消自己的任务）、Admin（切策略、cordon 任意节点）；按团队限制同时在跑 GPU 数与排队任务数，并把幂等键唯一约束调整为 `(tenant_id, idempotency_key)`。
2. **不可信训练代码隔离**：真实提交 `command` 不能在宿主机执行，必须放进 K8s Job/Pod，配套非 root、seccomp/AppArmor、NetworkPolicy（默认拒绝东西向与元数据服务访问）、镜像仓库白名单、资源 request/limit、PVC 配额与最小权限 ServiceAccount；平台无状态 API 不应持有集群级 `cluster-admin`。
3. **接口防滥用**：反向代理限流、请求体大小上限、JWT/OIDC 校验、严格 Origin 白名单；当前审计事件 `actor` 字段也应从认证身份写入，而非只靠人工 reason。

### P1：真实执行器与失败语义

1. **增加 `FAILED` 状态与失败原因分类**：覆盖镜像拉取失败、OOMKilled、节点 NotReady/驱逐、用户进程非零退出、调度超时、平台主动抢占；区分“平台故障可自动重试”和“代码错误不重试”。
2. **实现真正的 `KubernetesExecutor`**：
   - 为每次调度生成唯一 `execution_attempt` / K8s Job UID 关联键，避免旧 Pod 迟到退出事件误改新尝试状态；
   - 提交 Job 时使用确定性命名（含 attempt ID）和幂等 Create，处理“API 超时但 Job 实际已创建”的不确定结果；
   - 控制器采用 `watch` + 周期 `reconcile` 对齐 DB 与 K8s Job/Pod 状态；平台重启后以 K8s 实际状态重建账本，而不是依赖内存 Timer；
   - **重试/重调度前必须确认旧 Job 与 GPU 进程已终止**，否则会出现“数据库释放了卡、旧训练进程还在占用卡”的脑裂超分。
3. **事务 Outbox**：若未来状态变化需要发 Kafka/飞书通知，在本地事务写 outbox 表，独立 relay 投递，避免“DB 已改但消息没发”。

### P1：调度算法向 HPC / 大模型训练演进

1. **带运行时长预估的 EASY Backfill + Aging**：
   - 当前回填只看“现在能不能放下”，无法阻止源源不断的小任务让大任务长期饥饿；
   - EASY（Slurm 等生产调度器采用的思路）用队列长度和任务预计运行时长估算队首大任务何时能拿到足够卡，并预留该未来时间窗；回填小任务只有在不会推迟该预留启动时刻时才能插队；
   - 叠加 Aging（等待时长随时间提升有效优先级）降低饥饿概率。
2. **优先级、配额与公平共享**：多团队共用集群时可引入优先级抢占（仅限低优先级可抢占任务，默认关闭以防数据损坏）或 Dominant Resource Fairness（DRF）按团队 dominant share 分配。
3. **资源与拓扑建模**：视频生成训练不仅看整卡数，还要看 GPU 型号（H800/A800/H20 等）、单卡显存、CPU/内存、节点标签，以及 NVLink/IB 拓扑亲和性。
4. **多机 Gang Scheduling**：本题明确要求单任务不跨节点，所以当前刻意不支持；真实多机分布式训练要么所有节点 Pod 一起调度（all-or-nothing，否则部分 Pod 占卡空等形成死锁），要么引入 Kueue / Volcano 等成熟批调度器，自研平台把上层配额和队列映射给它们。

### P2：高可用、水平扩容与数据推送

1. **PostgreSQL + 无状态 API + 单 Leader 调度循环**：API worker 无状态多副本；调度器通过 K8s Lease 或 PG advisory lock 选主，写事务按队列批次处理；数据库迁移工具（Alembic）替代手写单版 DDL 迁移。
2. **SSE / WebSocket 替代固定轮询**：小团队 6 卡场景 2 秒轮询简单可靠；多用户、多面板并发时改为服务端推送增量事件（带断线重连最后事件 ID 与降级轮询），减少 QPS 和空查询。
3. **游标分页与事件保留策略**：当前 `offset` 分页在数据持续插入时深翻页成本上升且顺序可能漂移；游标（`after_seq`）更稳定。`events` 表应按保留天数/条数定期归档清理。

### P2：可观测性与软件供应链

1. **Prometheus `/metrics` 与 SLO**：建议暴露 `queue_wait_seconds`（P50/P95）、`schedule_duration_seconds`、`backfill_success_total`、`executor_callback_failure_total`、`db_busy_total`；比单纯 CPU/内存监控更能解释“为什么任务一直排队”。
2. **启动不变量自检与只读诊断**：启动恢复时可执行一次只读审计（是否存在 RUNNING 缺卡、孤儿 allocation、超额卡位），发现异常时 readiness 置失败并报警，不静默带病服务。当前探针语义也有讨论空间：`/healthz` 浅检查进程存活，`/api/v1/health` 检查 DB 读取，但两者都不直接证明写事务锁未卡死；生产可用独立 watchdog 监控调度循环心跳时间。
3. **依赖与镜像哈希固定**：当前 `requirements.lock` 已固定版本但未生成 `--hashes`，Docker 基础镜像 tag 未 pin digest；生产可在 `uv export` 时启用哈希校验、锁定基础镜像 digest，并在 CI 增加镜像漏洞扫描（Trivy）与构建后容器冒烟测试（本机仍需在有 Docker 的环境执行）。

---

## 5. 后续工程验收建议

运行时验证进展与后续待办：

1. （已完成，2026-12-27）`docker compose` 完整构建与 HTTP 冒烟、容器强制重建后挂载卷内 SQLite 与 `RUNNING` 计时器恢复验证均已实跑通过；
2. （部分完成）平台 Deployment 已在 kind 上真实部署并验证 Pod 删除重建后的 PVC 数据持久化；示例 GPU Job 尚未在带 NVIDIA 设备插件的真实 GPU 节点运行；
3. 使用 `pytest` 接入 Testcontainers PostgreSQL 跑同一组调度不变量测试，作为从 SQLite 迁移到 PostgreSQL 时的回归基线。

---

## 6. 容器 / K8s 运行时验证补充记录（实跑结论与边界）

二次审查后，我们先补齐了 `scripts/verify_docker_k8s.sh` 一键验收脚本，并于 2026-12-27 在干净的 Linux x86_64 Docker 主机上将其完整跑通：

- **实跑通过的环境与结果**：Docker Engine `20.10.17`、Compose `v2.6.0`（经典构建器 `DOCKER_BUILDKIT=0`）、kind `v0.20.0`、kubectl `v1.27.3`、官方节点镜像 `kindest/node:v1.27.3`。完整执行 `./scripts/verify_docker_k8s.sh` 退出码为 **0**，输出 `ALL REQUESTED RUNTIME CHECKS PASSED`。详细逐项断言见 [testing.md 第 5 节](testing.md)。
- **Docker Compose 实跑验证范围**：原始两阶段 Dockerfile 在容器内完成 `npm ci`、`vite build` 与 `pip install`；运行容器满足非 root UID `10001`、只读根文件系统、tmpfs 与命名卷挂载；调度/回填/幂等重放/422 拒绝/取消 HTTP 断言通过；容器强制重建后 SQLite 账本与 `RUNNING` 任务恢复正确。
- **K8s 实跑验证范围**：kind 集群 19 秒 Ready，`kind load` 导入镜像后 `kubectl apply -k deploy/k8s` 滚动成功，PVC `Bound`，Pod 内非 root UID `10001` 启动成功，删除 Pod 触发重建后数据仍完整保留在 PVC 中。长期运行的独立 Compose 服务也已在回环端口实测健康运行。
- **早期受阻与根因定位**：此前在平台嵌套云沙箱中因子容器挂载 `/proc` 被外层内核策略拒绝（`operation not permitted`）无法起容器；在另一台测试 ECS 上首次构建时，该宿主正处于严重全局 OOM（Slab 约 3.45 GB、不可回收约 2.65 GB）导致构建客户端被内核杀掉（退出码 137）。当时停止测试并完整清理测试产物，没有擅自重启机器或停用户业务；该 ECS 后续经外部重启恢复内存后，本次一次性实跑通过，说明项目容器与 K8s 清单本身可用。
- **测试环境网络适配经验（有工程复用价值）**：
  - 宿主机直连 Docker Hub 超时，通过预拉镜像代理镜像并打本地标准 tag 解决，不修改全局 `daemon.json`；
  - 宿主机直连 `dl.k8s.io` 下载 47 MB kubectl 被限速至约 15 KB/s 且超时重试会丢弃已下字节，改为从可达链路下载二进制 + **直接核对 `dl.k8s.io` 官方 `.sha256`** 完成安装，兼顾速度与密码学完整性；
  - 上述踩坑也反向推动了验收脚本自身两处加固：`INSTALL_TOOLS=1` 增加临时路径下载 + 官方 SHA256 校验后才落盘，以及修复 `--keep` 模式误删 `compose.yml` 所在临时目录的问题。
- **仍然保留的边界**：
  - 容器与 K8s 平台部署已实跑成功，但任务本身仍是 `MockExecutor` 模拟，不等于真实 GPU 训练；
  - `example-gpu-job.yaml` 未在真实 GPU 节点与 NVIDIA 设备插件下运行；未做真实多副本 HA（单副本 + RWO SQLite 是刻意约束）；
  - Testcontainers PostgreSQL 多实例一致性测试仍是后续演进方向（当前已通过 pytest 多 Service/多线程共享 SQLite 写事务验证不超分）。
