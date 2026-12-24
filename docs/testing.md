# 测试策略、验证结果与边界

## 1. 测试设计思路

针对调度系统最容易出事故的四个地方重点测试：

1. **约束正确性**：跨节点总空闲够也不能拆；GPU 槽位不能重复；超过最大单节点容量的申请必须显式报错。
2. **状态与并发竞态**：完成/取消触发补位；多线程、多 Service 实例、多 SQLite 连接并发写不超分；Timer 回调和人工操作竞争幂等。
3. **进程生命周期**：模拟崩溃重启后，已到期运行任务释放资源，未到期任务恢复剩余 Timer，等待队列补位。
4. **外部契约**：REST 状态码与错误结构、查询筛选分页、幂等请求头、前端 SPA fallback、K8s/Docker 清单关键不变量。

## 2. 测试文件覆盖内容

| 文件 | 代表用例 |
| --- | --- |
| `tests/test_scheduler.py` | 初始拓扑；单节点不拆分；Best-Fit 紧放置；严格 FIFO 阻塞 vs 回填；完成/取消自动补位；终态幂等与乐观锁；cordon；Idempotency-Key；执行器回调 |
| `tests/test_concurrency.py` | 4 个独立 `TaskService` 实例共享同一 SQLite 文件、16 线程并发提交 40 个 2 卡任务：必须恰好 3 个 `RUNNING`、37 个 `QUEUED`、占用 6 卡；并发 complete/cancel 竞态；真实 1 秒 Timer 到期自动补位 |
| `tests/test_recovery.py` | 重启恢复：过期 `RUNNING` 标记完成并释放，未到期的恢复约 20s 剩余计时器，队列任务被调度 |
| `tests/test_api.py` | 422/404/409 错误结构、过滤分页、版本冲突、事件审计、策略和 cordon 接口、静态资源与 SPA 路由回退 |
| `tests/test_manifests.py` | 解析全部 K8s YAML 和 Compose，断言单副本 `Recreate`、RWO PVC、readiness 路径、非特权与只读根文件系统配置，平台 Pod 不请求 GPU 而示例 Job 请求整数 GPU；额外守护一键运行时验收脚本的 Bash 严格模式、LF 换行与隔离 kubeconfig/回环端口约束 |
| `tests/test_audit_regressions.py` | 二次审查回归：`AUTO_EXECUTOR=false` 与关闭后回调边界；5 轮 × 24 线程并发冷启动建库与旧 `schema_meta` 迁移；未知 JSON 字段拒绝；锁错误与内部错误分类、`/api` 根路径、安全响应头；大队列位置查询；800 步固定种子随机不变量压测 |
| `frontend/src/logic.test.ts`（Vitest） | 分页偏移在总数缩小时收敛到最后非空页；非安全上下文/无 `randomUUID` 时幂等键回退格式与唯一性 |

## 3. 执行命令与实测结果

运行全量检查：

```powershell
.\scripts\test.ps1
```

或在 Linux/macOS：

```bash
make test
```

最近一次完整验证（Python 3.12.10，Windows 本地）：

- `ruff check backend tests`：通过（0 error）。
- `ruff format --check backend tests`：通过。
- `pytest`：**29 项测试全部通过**（含一键运行时验收脚本的静态守护测试）；`backend.app` 行覆盖率 **96.51%**（门槛 90%）。
- 并发冷启动专项重复压测：回归用例之外的连续 5 次 pytest 运行（每次 5 轮 × 24 线程）均通过，累计 720 次并发新库初始化无 `database is locked` 逃逸、无重复元数据行。
- `npm run test`（Vitest）：**6 项前端纯逻辑单测全部通过**。
- `npm run build`（`tsc --noEmit && vite build`）：通过，生产产物输出到 `frontend/dist/`。

## 4. 浏览器真实端到端验证

除了后端自动化测试，已启动构建后的 FastAPI 静态站点并在 Chromium 浏览器中实际点击验证：

1. 打开首页，确认“服务在线”，拓扑 `node-a ×4 / node-b ×2` 加载成功。
2. 点击「生成 4 个演示任务」：
   - `pretrain` 4 卡落 `node-a [0,1,2,3]`；
   - `lora-sft` 2 卡落 `node-b [0,1]`；
   - 3 卡和 1 卡两个任务进入 `QUEUED`，排队原因正确显示。
3. 点击 `node-b` 运行任务的「完成」：
   - 该任务变为 `COMPLETED`，历史落点保留但卡位清空；
   - 3 卡任务因最大单节点剩余仅 2 卡继续 `QUEUED`；
   - 1 卡任务回填到 `node-b [0]`，集群分配数变为 5/6，可调度空闲 1 卡，验证回填规则。
4. 在表单输入 `ui-e2e-smoke`、选择 1 卡提交：剩余 `node-b [1]` 被分配，卡位图出现新色块。
5. 点击已分配 GPU 色块：右侧详情抽屉正确打开，显示当前卡位 `GPU 0、GPU 1、GPU 2、GPU 3`、命令、版本号和 `TASK_SUBMITTED / TASK_SCHEDULED` 审计链。

上述浏览器端到端截图拍摄于初版交付时；二次审查修复主要涉及轮询时序、分页越界回退、非安全上下文幂等键与提示文案，页面布局与交互入口保持一致，最新产物已通过 `tsc`、Vitest 和 Vite 构建。

对应截图保存在：

- `docs/screenshots/dashboard.png`（1440px 宽屏桌面视图）
- `docs/screenshots/task-drawer.png`（详情抽屉视图）

## 5. 容器与 K8s 运行时验证记录（诚实边界）

**结论：官方 Compose `config` 解析已实测通过；项目完整容器镜像构建、容器内生命周期运行与 kind Pod 部署仍未成功实跑，不声称已实跑成功。**

1. **交付 Windows 本机**：未安装 `docker`、`kubectl` 或 `kind`。已完成 K8s YAML 和 Compose 的 Python 解析断言、`docker compose config` 之外的结构与一致性静态测试。
2. **临时 Linux 云沙箱实测**（测试后已卸载临时包、删除镜像与临时文件，并恢复修改过的系统权限配置）：
   - 安装官方 Docker Engine `29.10.2` + Compose `v5.8.1`、`kubectl v1.32.2`、`kind v0.27.0`；
   - `docker compose -f docker-compose.yml config` **exit 0**，确认 `read_only`、`tmpfs`、`no-new-privileges:true`、healthcheck 和命名卷被官方 Compose 正确解析；
   - 客户端二进制版本查询正常，但无法启动任何容器：平台云主机本身是嵌套沙箱，外层安全策略禁止子容器挂载 procfs。官方 `hello-world` 镜像拉取成功，但在 OCI init 阶段失败：`mount "proc" to rootfs at "/proc": ... operation not permitted`（即使指定 `--network=none` 也一样），外层网络命名空间同时禁止创建 bridge/NAT 规则。这是测试宿主内核策略，与项目 Dockerfile 无关。
3. **另一台测试用真实 KVM ECS（Docker 20.10.17，Ubuntu 20.04）实测**：
   - 该机器已有其他业务运行，且**在测试前就处于全局 OOM 状态**：内核 Slab 约 `3.45 GB`（其中不可回收 `SUnreclaim` 约 `2.65 GB`）、无 Swap，某个既有 Python 服务被 OOM 杀死并经 systemd `Restart=always` 重启超过 1.65 万次，频繁连累同机容器被全局 OOM 杀掉。
   - 通过国内镜像代理预拉 `python:3.12-slim` 和 `node:22-alpine` 成功（Docker Hub 直连超时，代理与 PyPI/npm 官方仓库可达），随后用经典构建器执行项目原始 `Dockerfile` 两阶段构建；构建在第 3 步被内核 OOM 发送 SIGKILL，客户端退出码 **137**（内核日志确认 `constraint=CONSTRAINT_NONE` 全局 OOM 选中了该构建 `docker` 进程）。
   - 随后最小 `docker run --network=none python:3.12-slim` 在 30 秒内未能完成启动（超时退出 124），内核持续高频 OOM。出于保护该机现有业务的考虑，立即终止测试，并 100% 清理了本次拉取的镜像、悬空构建层和临时目录；未重启服务器、未改 Docker daemon 配置、未停止用户既有服务。kind 未在该机创建，因为剩余可用内存不足 800 MiB 且无 Swap，运行控制面会显著加剧现有业务 OOM。
4. **后续一键复现**：在干净、非嵌套、可用内存充足的 Linux Docker 机器（或 WSL2）上运行：

```bash
chmod +x scripts/verify_docker_k8s.sh

# 仅 Docker Compose 验收（构建、非 root UID、只读根文件系统、tmpfs、持久化、调度/回填/幂等/422、容器重建恢复）
./scripts/verify_docker_k8s.sh --skip-kind

# Docker Compose + kind K8s 全链路验收（Deployment、PVC Bound、Pod 非 root、删除 Pod 后 PVC 数据持久化）
./scripts/verify_docker_k8s.sh

# 需要保留现场手动查看时加 --keep（或 KEEP_RESOURCES=1）
./scripts/verify_docker_k8s.sh --keep
```

脚本特性：
- 只使用隔离 Compose project 名与随机隔离测试数据卷、宿主机回环端口 `127.0.0.1:18080`、独立 kubeconfig 临时文件与专用 kind 集群名，**不污染默认 kubeconfig 或既有容器**；
- 默认跑完自动清理本次创建的资源（`--keep` 可保留）；
- kind 阶段默认在可用内存低于 900 MiB 时拒绝启动保护宿主，防止在其他高负载机器上重演 OOM；如缺 kind/kubectl 可传 `INSTALL_TOOLS=1` 下载到用户缓存目录，而非全局修改系统；
- 若服务器无法直连 Docker Hub，可自行先通过可达镜像代理拉取并本地打 tag（`node:22-alpine`、`python:3.12-slim` 以及 kind 节点镜像），再用 `DOCKER_BUILDKIT=0` 或 `KIND_NODE_IMAGE=kindest/node:v...` 运行脚本。
