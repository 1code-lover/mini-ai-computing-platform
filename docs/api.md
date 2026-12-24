# REST API 参考

基础地址：`http://localhost:8000`  
交互式文档：`GET /docs`（Swagger UI），OpenAPI JSON：`GET /openapi.json`

## 统一约定

- 所有业务时间均为 UTC ISO 8601 字符串（例如 `2026-12-24T07:38:14.123456+00:00`）。
- 业务错误统一返回：

```json
{
  "error": {
    "code": "INVALID_STATE_TRANSITION",
    "message": "只有 RUNNING 状态的任务可以完成，当前状态为 QUEUED。",
    "details": null
  }
}
```

- 所有写请求体启用 `extra="forbid"`：出现未定义的字段（例如把 `auto_complete` 拼成 `auto_complate`）会返回 `422 VALIDATION_ERROR`，不会静默使用默认值。
- 常见状态码：
  - `400/422`：字段格式、未知字段或业务参数不合法（例如 `gpu_count=5` 超过最大单节点 4 卡）。
  - `404`：任务或节点不存在，或访问不存在的 `/api...` 路径（`/api` 也不会回退到前端 HTML）。
  - `409`：非法状态转换、乐观锁版本冲突或 Idempotency-Key 参数冲突。
  - `503`：SQLite 锁/忙（`locked` 或 `busy`）导致写事务超时，错误码 `DATABASE_BUSY`。
  - `500`：非锁类数据库异常（`DATABASE_ERROR`）或未预期内部异常（`INTERNAL_ERROR`），统一返回 JSON 错误结构且不向客户端泄露内部异常文本。

## 任务对象字段说明

| 字段 | 含义 |
| --- | --- |
| `id` | UUID 字符串 |
| `name`, `gpu_count`, `command` | 提交参数 |
| `status` | `QUEUED` / `RUNNING` / `COMPLETED` / `CANCELED` |
| `node_name` | 当前执行节点；进入终态后保留作为历史落点 |
| `gpu_indices` | **当前实际持有**的卡位索引；未运行或已结束必为 `[]` |
| `auto_complete`, `duration_seconds` | 是否定时自动完成及模拟秒数（1–86400） |
| `created_at`, `started_at`, `finished_at`, `updated_at` | 生命周期时间戳 |
| `version` | 每次状态变化加 1，可用于乐观锁 |
| `message` | 最近一次状态变化的描述 |
| `queue_position` | 仅 `QUEUED` 时有值，按入队 `seq` 计算 1-based 位置 |
| `queue_reason` | 仅 `QUEUED` 时有值，解释单节点容量缺口或 FIFO 阻塞 |

## 1. 提交任务

`POST /api/v1/tasks`

请求头：

- `Idempotency-Key`（可选，1–128 位可打印非空白字符）：相同 Key 和相同参数返回已存在任务（HTTP 200）；相同 Key 不同参数返回 409 `IDEMPOTENCY_CONFLICT`。

请求体：

```json
{
  "name": "llm-sft-exp-01",
  "gpu_count": 2,
  "auto_complete": false,
  "duration_seconds": 60,
  "command": "torchrun --nproc_per_node=2 train.py"
}
```

- `auto_complete=true` 时，在全局 `AUTO_EXECUTOR=true`（默认）下到点自动触发完成；默认时长 30 秒。若服务配置 `AUTO_EXECUTOR=false`，全局关闭模拟 Timer（含重启后超时任务的自动完成），仍需手动调用 complete 释放资源。
- `auto_complete=false` 时，`duration_seconds` 仅作为元数据，不启动 Timer。
- `gpu_count > 4` 返回 HTTP 422 `GPU_COUNT_EXCEEDS_NODE_CAPACITY`，因为不支持跨节点拆分，避免任务永久无意义排队。

```bash
curl -X POST http://localhost:8000/api/v1/tasks \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: order-20261224-001" \
  -d '{"name":"llm-sft-exp-01","gpu_count":2,"auto_complete":false,"command":"torchrun train.py"}'
```

首次成功返回 HTTP `201`；幂等命中返回 HTTP `200`。

## 2. 查询任务列表

`GET /api/v1/tasks`

查询参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `status` | 全部 | 可重复传，例如 `?status=RUNNING&status=QUEUED` |
| `node` | 全部 | 按 `node_name` 精确筛选（含历史落点） |
| `q` | 空 | 任务名称或 ID 模糊匹配，最长 80 字符 |
| `limit` | 50 | 1–200 |
| `offset` | 0 | 偏移量 ≥0 |

排序规则：先按活跃程度（`RUNNING`、`QUEUED`、终态），同组内按入队序号倒序（最新在前）。队列先后顺序请看 `queue_position`。

返回结构：

```json
{
  "items": [],
  "total": 0,
  "limit": 50,
  "offset": 0
}
```

## 3. 查询单任务与事件

- `GET /api/v1/tasks/{task_id}` → `TaskOut`，不存在返回 404。
- `GET /api/v1/tasks/{task_id}/events?limit=100` → `{"items": [...]}`，按事件 `id` 倒序（最新在前）。任务不存在同样返回 404。

## 4. 完成任务

`POST /api/v1/tasks/{task_id}/complete`

请求体可省略；推荐带当前页面看到的 `version`：

```json
{"expected_version": 2}
```

- 成功：`RUNNING -> COMPLETED`，释放卡位并触发下一轮调度，返回最新 `TaskOut`。
- 已是 `COMPLETED`：幂等返回 200。
- `QUEUED` / `CANCELED`：返回 409。
- 版本不一致：返回 409 `VERSION_CONFLICT`。

```bash
curl -X POST http://localhost:8000/api/v1/tasks/<task_id>/complete \
  -H "Content-Type: application/json" -d '{"expected_version":2}'
```

## 5. 取消任务

`POST /api/v1/tasks/{task_id}/cancel`

请求体可省略：

```json
{"expected_version": 2, "reason": "实验参数配置错误"}
```

- `QUEUED` 取消：仅改状态和事件，不释放卡位（本来就没有）。
- `RUNNING` 取消：删除卡位、取消 Timer、触发补位。
- 已是 `CANCELED`：幂等返回 200；`COMPLETED` 返回 409。

## 6. 查询集群资源

`GET /api/v1/cluster`

```json
{
  "nodes": [
    {
      "name": "node-a",
      "total_gpus": 4,
      "allocated_gpus": 4,
      "free_gpus": 0,
      "available_gpus": 0,
      "cordoned": false,
      "slots": [
        {"index": 0, "allocated": true, "task_id": "...", "task_name": "pretrain"}
      ]
    }
  ],
  "summary": {
    "total_gpus": 6,
    "allocated_gpus": 6,
    "free_gpus": 0,
    "available_gpus": 0,
    "cordoned_gpus": 0,
    "utilization": 1.0,
    "queued_tasks": 2,
    "running_tasks": 2,
    "completed_tasks": 0,
    "canceled_tasks": 0
  },
  "policy": "BEST_FIT_BACKFILL",
  "policies": [],
  "updated_at": "..."
}
```

字段区分：

- `free_gpus = total_gpus - allocated_gpus`：物理空闲，包含 cordoned 节点上的空闲卡。
- `available_gpus`：非 cordoned 节点上的可分配空闲卡，是调度器真正可用的容量。

## 7. 切换调度策略与节点隔离

- `PATCH /api/v1/cluster/policy`

  ```json
  {"policy": "STRICT_FIFO"}
  ```

  可选值 `STRICT_FIFO`、`BEST_FIT_BACKFILL`。返回最新 `ClusterResponse`。

- `PATCH /api/v1/nodes/{node_name}`

  ```json
  {"cordoned": true}
  ```

  `cordoned=true`：现有 `RUNNING` 任务不受影响，节点空闲槽位保留但不接受新分配。返回最新 `ClusterResponse`。

## 8. 全局事件与健康检查

- `GET /api/v1/events?limit=50`：集群所有任务与策略/节点事件（最多 500 条）。
- `GET /healthz`：不依赖数据库查询的存活探针（liveness），固定轻量返回 `{"status":"ok",...}`。
- `GET /api/v1/health`：执行一次轻量数据库读取的就绪探针（readiness），数据库异常时返回 503。
