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

**最终结论：Docker Compose 完整镜像构建、容器内生命周期运行与 kind/Kubernetes Pod/PVC 全链路已于 2026-12-27 在干净的 Linux x86_64 Docker 主机上实跑成功，`scripts/verify_docker_k8s.sh` 完整退出码为 `0`，输出 `ALL REQUESTED RUNTIME CHECKS PASSED`。**

### 5.1 实跑成功记录（2026-12-27）

- **宿主机与工具链**：Ubuntu 20.04 x86_64 裸 Linux Docker 主机（非嵌套容器沙箱），Docker Engine `20.10.17`（overlay2 / cgroup v1）、Compose 插件 `v2.6.0`、`kind v0.20.0`、`kubectl v1.27.3`（kubectl 已按官方 `.sha256` 校验哈希）。运行前 `MemAvailable` 约 2.9 GiB，未发生 OOM。
- **网络受限环境适配（不改全局配置）**：宿主机直连 Docker Hub 超时，因此通过国内可达镜像代理预拉 `python:3.12-slim`、`node:22-alpine` 与 `kindest/node:v1.27.3` 并打本地标准 tag；kind 节点镜像内容摘要为官方 `sha256:3966ac761ae0136263ffdb6cfd4db23ef8a83cba8a463690e98317add2c9ba72`。构建使用经典构建器（`DOCKER_BUILDKIT=0 COMPOSE_DOCKER_CLI_BUILD=1`）避免拉取 BuildKit syntax 前端镜像。kind 集群创建传入 `KIND_NODE_IMAGE=kindest/node:v1.27.3`。
- **Compose 阶段真实验证通过项**：
  - 项目原始两阶段 `Dockerfile` 完整构建成功：容器内 `npm ci` 与 `tsc --noEmit && vite build` 通过，`pip install -r requirements.lock` 安装成功，生成镜像 `mini-ai-computing-platform:1.0.0`；
  - 容器健康检查通过，容器内 `id -u` 为 `10001`，`ReadonlyRootfs=true`（写根文件系统失败），`/tmp` tmpfs 与 `/data` 命名卷可写；
  - HTTP 断言通过：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY` 响应头存在；4/2/3/1 卡顺序提交时 `t4` 落 `node-a`、`t2` 落 `node-b`、`t3` 与 `t1` 排队；`Idempotency-Key` 重放返回 200 且返回同一任务 ID；未知字段 `auto_complate` 返回 422；完成 `t2` 后 3 卡任务保持 `QUEUED`（不跨节点拆分），1 卡任务回填到 `node-b`；提交 1 卡 `extra` 任务再取消后状态为 `CANCELED` 且 `gpu_indices` 清空；
  - `docker compose up -d --force-recreate --no-build` 强制重建容器后，`RUNNING` 任务落点与占用卡位、排队任务状态均从命名卷中的 SQLite 恢复且保持正确。
- **kind / K8s 阶段真实验证通过项**：
  - `kind v0.20.0` 创建单节点集群 `mini-compute-verify`（`--kubeconfig` 指向临时目录文件），控制面 19 秒 Ready，`kubectl wait --for=condition=Ready nodes` 通过；
  - `kind load docker-image` 成功导入本地构建镜像，`kubectl apply -k deploy/k8s` 创建 Namespace/ConfigMap/Service/PVC/Deployment 并滚动完成（rollout status 成功）；
  - PVC `mini-compute-data` 状态为 `Bound`，`kubectl exec` 确认 Pod 内进程 `id -u` 为 `10001`（非 root、`allowPrivilegeEscalation: false`、只读根文件系统、seccomp RuntimeDefault 下正常启动）；
  - 通过回环地址 `kubectl port-forward` 提交 2 卡模拟任务进入 `RUNNING`；随后 `kubectl delete pod -l app=mini-compute --wait=true` 删除 Pod 触发 Deployment 重建，重新 `port-forward` 后确认该任务仍为 `RUNNING`，证明 PVC 中 SQLite 账本在 Pod 重建后持久化有效。
- **长期运行 Compose 服务实测**：另起一套独立 Compose 项目与命名卷运行镜像 `mini-ai-computing-platform:1.0.0`，只绑定宿主机回环端口（`127.0.0.1:18080:8000`），`/healthz` 返回 `{"status":"ok"}`，首页返回 Web HTML，`/api/v1/cluster` 正确返回 `node-a`（4 卡）与 `node-b`（2 卡）。
- **资源清理与业务隔离**：验收脚本默认退出 trap 已完整删除临时 Compose 容器、临时命名卷、临时网络与临时 kind 集群，删除后 `kind get clusters` 为空、`MemAvailable` 回到约 2.9 GiB；全程未改宿主机 `/etc/docker/daemon.json`、未重启宿主机或 Docker 守护进程、未触碰宿主既有服务。为便于复现，宿主机上保留了官方校验的 `kind`/`kubectl` 二进制，以及一套仅监听回环地址的长期运行 Compose 服务。

### 5.2 早期测试受阻记录（解释前因后果，非当前状态）

在最终跑通之前，曾有两处测试环境未能运行项目容器，当时的结论均如实保留在提交历史中：

1. **平台云主机嵌套沙箱**：安装 Docker `29.10.2` / Compose `v5.8.1` 后 `docker compose config` exit 0，但沙箱外层安全策略禁止子容器挂载 procfs，官方 `hello-world` 也在 OCI init 报 `operation not permitted`，属宿主内核策略限制而非项目缺陷；测试后已完整卸载清理。
2. **测试 Linux 主机重启前处于全局 OOM 风暴**：该 ECS 当时内核 Slab 约 3.45 GB（不可回收约 2.65 GB），既有 Python 服务高频崩溃重启，导致构建客户端 `docker` 在第 3 步被全局 OOM 以退出码 137 杀掉。当时立即停止测试并清理了全部测试镜像与悬空层，未擅自重启服务器或停用户业务。12 月 24 日该主机由外部重启后，内核 Slab 恢复至约 220 MB 正常水平，本次（12 月 27 日）在同一硬件上一次性跑通全部 Compose 与 kind 验收，反向印证了当初的失败源于宿主内存状态与嵌套沙箱限制。

### 5.3 仍未做的验证（保持边界诚实）

- 所有任务执行均为 `MockExecutor` 模拟生命周期，**未在真实 NVIDIA GPU 上执行 CUDA 训练**；
- `deploy/k8s/example-gpu-job.yaml` 只通过静态清单测试，**未在配置 NVIDIA 设备插件的真实 GPU 节点上运行过**；平台 Pod 本身按设计也不申请 `nvidia.com/gpu`；
- 未验证多副本生产高可用（SQLite + RWO 卷 + 进程内 Timer 刻意限制 `replicas: 1`、单 worker）。

### 5.4 一键复现方式

在干净、非嵌套、可用内存充足的 Linux Docker 机器（或 WSL2）上运行：

```bash
chmod +x scripts/verify_docker_k8s.sh

# 仅 Docker Compose 验收
./scripts/verify_docker_k8s.sh --skip-kind

# Docker Compose + kind K8s 全链路验收
./scripts/verify_docker_k8s.sh

# 保留容器/kind 现场与 compose.yml、kubeconfig 所在临时目录以便手动检查
./scripts/verify_docker_k8s.sh --keep
```

脚本特性与安全保护：
- 只使用隔离 Compose project 名与测试数据卷、宿主机回环端口 `127.0.0.1:18080`（Compose 测试）与 `18081`（port-forward）、独立 kubeconfig 临时文件与专用 kind 集群名，**不污染默认 kubeconfig 或既有容器**；
- 默认跑完自动清理本次创建的资源；`--keep` 时同时保留 `${TMP_DIR}` 中的 `compose.yml`、`state.json` 与 kubeconfig 并在退出时打印路径，方便后续 `docker compose -p <project> -f <compose.yml> down -v` 手动清理；
- `INSTALL_TOOLS=1` 自动安装缺失工具时，先下载到 `mktemp` 临时目录、核对官方 `.sha256sum` / `.sha256` 后才 `install -m 0755` 到缓存 bin 目录，避免超时断流把残缺二进制写进可执行路径；
- kind 阶段默认在可用内存低于 900 MiB 时拒绝启动保护宿主；可用 `FORCE_LOW_MEM=1` 显式跳过。
