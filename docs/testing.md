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
| `tests/test_manifests.py` | 解析全部 K8s YAML 和 Compose，断言单副本 `Recreate`、RWO PVC、readiness 路径、非特权与只读根文件系统配置，平台 Pod 不请求 GPU 而示例 Job 请求整数 GPU |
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
- `pytest`：**28 项测试全部通过**；`backend.app` 行覆盖率 **96.51%**（门槛 90%）。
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

## 5. 当前环境未做的运行时验证（诚实边界）

交付机器上未安装 `docker`、`kubectl`，所以**没有声称在本机实际执行过 `docker build` 或 `kubectl apply`**。已完成：

- Dockerfile 多阶段构建逻辑审查，生产依赖由 `requirements.lock` 固定；
- Compose 与全部 K8s YAML 的解析和关键不变量自动化测试；
- 容器非 root UID、RWO PVC、单副本与本地 SQLite 模型的一致性核对。

建议在有 Docker / kind 的环境补充验收：

```bash
docker compose up --build -d
curl -f http://localhost:8000/api/v1/health

# 使用 kind 时
kind create cluster
kind load docker-image mini-ai-computing-platform:1.0.0
kubectl apply -k deploy/k8s
kubectl -n mini-compute port-forward svc/mini-compute 8000:8000
```
