# AI 辅助开发过程记录

本项目允许使用 AI 辅助开发。这里如实记录 AI 参与了哪些环节、产出了什么、验证工具发现了哪些 AI 偏差，以及哪些边界必须由人工判断负责。

## 1. 使用方式与分工

本次使用具备命令执行、文件编辑和浏览器操作能力的 AI 编程助手（豆包办公/Agent 模式），工作流是「人给约束与目标 → AI 提方案与写代码 → 自动化测试和真实浏览器验证 → 修正 → 复核文档与边界」。

| 环节 | AI 参与内容 | 关键控制点 |
| --- | --- | --- |
| 架构与数据模型 | 提出 FastAPI + SQLite + React 方案、卡位表设计、事务调度流程 | 先检查工作目录与工具链；在独立目录初始化 Git 仓库，不改动工作区其他文件 |
| 后端实现 | 编写 SQL schema、Repository、Service 状态机、调度器、MockExecutor、REST 路由 | 要求写事务统一走 `BEGIN IMMEDIATE`，卡位有数据库主键，不只用内存计数器 |
| 前端实现 | 编写 React TypeScript 组件、API client 与 CSS | 要求真实可用而非静态截图：卡位可点击、支持轮询防乱序、版本冲突刷新、状态筛选与事件抽屉 |
| 测试与调试 | 编写 pytest 用例、运行 Ruff/pytest/npm build | 每个失败都区分“代码缺陷”还是“测试预期误解规则”，不靠删掉断言过关 |
| 浏览器验收 | 自动打开页面、点击演示负载、点击完成、提交表单、打开详情抽屉并截图 | 对照 API 返回核对真实数据，而非只看页面文本 |
| 容器与 K8s | 编写多阶段 Dockerfile、Compose、K8s YAML 与 GPU Job 示例 | 识别单机内 SQLite + 内存 Timer 不支持多副本滚动，强制单副本 Recreate + RWO；检测 Docker/kubectl 不存在后不伪造部署结果 |

## 2. 开发过程中 AI 出现并被纠正的典型问题

### 问题 1：测试预期误用 First-Fit 直觉

初版测试假设 `job-a` 在 `node-a` 分配 3 卡后，紧接着的 1 卡任务会按节点顺序落到 `node-b`。实际上默认 Best-Fit 优先紧凑填充，1 卡放 `node-a` 后剩 0 卡，而放 `node-b` 剩 1 卡，所以选择 `node-a`。

- 处理方式：核对调度规则定义后确认代码符合 Best-Fit 设计，是测试构造场景的方法不对。修正测试用显式 cordon 构造目标占用形态，而不是强行改成 First-Fit 迎合错误用例。

### 问题 2：测试未考虑 Best-Fit 会把 2 卡任务优先装进 node-b

多条测试提交 2 卡任务后假设第二个 2 卡任务仍在排队，忽略了 `node-b` 恰好 2 卡、Best-Fit 残余为 0，因此第二个 2 卡任务会立即落到 `node-b`。

- 处理方式：把需要排队的测试任务需求调整为 3 卡，或先占满 `node-b`，让测试意图清晰、与策略无关的部分不依赖巧合落点。

### 问题 3：并发竞态测试期望遗漏 409 合法分支

并发 complete/cancel 同一任务时，失败方操作若与最终终态相反，按状态机设计应返回 409，而初版测试未捕获该 409。

- 处理方式：明确这属于正确的领域拒绝，测试中捕获 `INVALID_STATE_TRANSITION` 并读取最终任务状态，再断言所有任务最终都到达终态、总分配不超过 6 卡且等于 RUNNING 任务需求之和。

### 问题 4：前端 TypeScript 类型与接口解包

第一次 `npm run build` 报了两处错：
- 缺少 `vite/client` 类型引用，导致 `import.meta.env` 类型不存在；
- 任务详情事件接口返回 `{items: [...]}`，调用处直接传给了 `useState<TaskEvent[]>`。

- 处理方式：补充 `src/vite-env.d.ts`，修正 `detailEvents.items` 解包，并显式检查 npm 退出码（避免 PowerShell 原生命令失败后后续脚本误继续），最终 `tsc --noEmit && vite build` 零错误通过。

### 问题 5：二次代码审查暴露初版测试未覆盖的配置与边界缺陷

在完成初版后做专项代码审查时，人工走读和额外复现脚本确认了一批“常规路径测试通过但边界真实存在”的问题：

- `AUTO_EXECUTOR=false` 在配置类中存在、也在 Compose/K8s 声明，但 `TaskService` 没有判断，导致关闭配置后仍启动模拟 Timer；
- 24 个线程在全新 SQLite 文件上并发执行初始化，在事务外的 `PRAGMA journal_mode=WAL` 阶段真实抛出 `database is locked`（此前并发测试在初始化完成后才开始）；
- 请求模型默认忽略未知字段，拼错 `auto_complete` 会静默按 `true` 执行；
- 前端固定 `setInterval` 轮询在响应耗时超过间隔时会重叠并互相丢弃结果；最后一页任务减少后分页偏移可能越界；局域网非安全上下文 `crypto.randomUUID` 不一定可用。

- 处理方式：先为每项写能失败的复现/回归测试再修改实现；共新增 8 个后端回归测试（当时 28 项全过，补充运行时验收脚本守护测试后为 29 项；覆盖率 96.51%）和 6 个 Vitest 前端单测，并做 720 次并发冷启动专项复测。同时把涉及产品范围的 `FAILED` 状态、RBAC、PostgreSQL 多副本、EASY 回填等列入 `docs/code-review.md` 的演进建议，不为炫技擅自改变题目约定。完整审查记录见 [code-review.md](code-review.md)。

## 3. 验证证据

- 后端自动化：pytest 29 项（包含多 Service 实例、多线程并发竞争、并发冷启动建库、真实 Timer、崩溃恢复、关闭后回调、800 步随机不变量、API、K8s/Compose 清单解析和运行时验收脚本守护），覆盖率 96.51%。
- 前端自动化与静态检查：Vitest 6 项纯逻辑单测、TypeScript strict 检查与 Vite 生产构建；后端 Ruff lint 与 format check。
- 浏览器实测：通过浏览器自动化真实点击提交、完成、抽屉查看，并用独立 HTTP 请求核对数据库对应 API 返回，截图落入 `docs/screenshots/`。

## 4. 交付者仍需负责的判断

- 明确 MockExecutor 不等于真实 GPU 训练，面试时不夸大为已经接入真实算力集群。
- 区分“清单解析通过”与“运行时真实部署成功”：早期受嵌套沙箱禁挂 `/proc` 与测试宿主既有 OOM 影响未能实跑时，文档明确写未实跑成功；待宿主重启恢复内存后，用 `scripts/verify_docker_k8s.sh` 真实跑通 Compose 构建/重建恢复与 kind Deployment/PVC/Pod 重建持久化（退出码 0），才同步更新 README 与测试文档口径，且仍强调 `MockExecutor` 不等于真实 GPU 训练。
- 理解并能口述事务边界、回填饥饿权衡、幂等与乐观锁区别、以及多副本扩展时为什么需要换 PostgreSQL / 外部 Job 控制器。
- 实机网络排障中的判断复核：AI 在下载工具超时后曾直接把残缺文件写到 `/usr/local/bin` 目标路径，复核后清理并改为“下载到临时路径 + 官方 SHA256 校验 + install 原子落盘”，并把这一原则反向固化进 `scripts/verify_docker_k8s.sh` 的 `INSTALL_TOOLS` 分支。
