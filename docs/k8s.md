# Linux、容器与 Kubernetes 基础在本项目中的落地

## 1. Linux 容器是什么

容器不是轻量级虚拟机。它直接共享宿主机 Linux 内核，通过内核能力隔离和限制进程：

- **Namespace（命名空间）**：提供“看到什么”的隔离。例如 PID namespace 让容器内进程从 PID 1 开始，Mount namespace 让容器有自己的文件系统视图，Network namespace 提供独立网卡/IP/端口命名空间。
- **cgroups（控制组）**：提供“能用多少资源”的限制与统计。CPU quota、内存上限、OOM Kill 评分主要由 cgroup v2 控制。仅设置 `resources.limits` 不会为容器虚拟出一套新内核。
- **Capability / seccomp / LSM**：进一步削减容器 root 的内核权限。本项目 Deployment 中设置：
  - `runAsNonRoot: true`、UID `10001`；
  - `allowPrivilegeEscalation: false`、`capabilities.drop: ["ALL"]`；
  - `seccompProfile: RuntimeDefault`；
  - `readOnlyRootFilesystem: true`，单独挂 `/tmp` `emptyDir` 和 `/data` PVC。

### 与 GPU 的关系

GPU 容器隔离还涉及 NVIDIA 驱动、设备节点（`/dev/nvidia*`）和 NVIDIA Container Toolkit / CDI。cgroups 的 device 控制器或运行时钩子限制容器只能访问被分配的 GPU 设备，但**只有设备插件向 K8s 上报 `nvidia.com/gpu` 可分配数量后，kube-scheduler 才知道整卡配额**。

## 2. Kubernetes 关键对象

| 对象 | 作用 | 本项目对应 |
| --- | --- | --- |
| `Pod` | 最小调度单位，共享网络命名空间的一组容器 | 平台 API 服务 Pod |
| `Deployment` | 管理无状态长期服务副本、滚动/重建升级 | `03-deployment.yaml` 管理控制台与 API |
| `Job` | 管理运行到完成即退出的离线任务 | `example-gpu-job.yaml` 演示真实 GPU 工作负载形态 |
| `Service` | 为一组匹配 label 的 Pod 提供稳定访问入口 | `ClusterIP` 8000 端口 |
| `ConfigMap` | 非机密配置注入 | 数据库路径、静态目录、自动执行开关 |
| `PVC` | 申请持久化存储 | 1Gi `ReadWriteOnce` 保存 SQLite 文件 |

### `requests` 与 `limits`

- `requests` 是调度依据：kube-scheduler 根据节点的可分配余量判断 Pod 能否放置（本项目平台容器请求 `cpu: 100m, memory: 256Mi`）。
- `limits` 是运行上限：CPU 超限会被限流（throttle），内存超限可能触发 OOM Kill；Pod 的 QoS 等级（Guaranteed / Burstable / BestEffort）也会影响节点压力时的驱逐顺序。

## 3. 平台 Pod 为什么不申请 `nvidia.com/gpu`

`nvidia.com/gpu` 是给**执行训练的 Worker Job** 申请的，不是给管理平台自己申请的。平台管理面只读写数据库和创建 Job，消耗的是普通 CPU/内存。把管理面和计算面混在同一个 GPU Pod 里会白白占用一张昂贵 GPU，并让调度职责混乱。

`example-gpu-job.yaml` 展示一个真实 Job 的核心片段：

```yaml
spec:
  backoffLimit: 0
  ttlSecondsAfterFinished: 300
  template:
    spec:
      restartPolicy: Never
      nodeSelector:
        accelerator: nvidia
      containers:
        - resources:
            requests:
              nvidia.com/gpu: 1
            limits:
              nvidia.com/gpu: 1
```

- `nvidia.com/gpu` 属于 extended resource，只能按整数分配；同一容器的 request 与 limit 对该资源必须相等（示例均设为 1）。
- `nodeSelector: accelerator: nvidia` 依赖节点预先打好标签；也可只用 `nvidia.com/gpu` 由 scheduler 结合设备插件上报节点选择 GPU 节点。
- `ttlSecondsAfterFinished` 让 Job 完成后自动清理；`backoffLimit: 0` 表示失败不盲目原地重试（训练中也可按业务策略调整）。

## 4. 双调度器问题：本平台与 kube-scheduler 如何避免打架

这是面试中很值得主动讲清楚的点。我们的 `TaskService` 维护了一套模拟集群账本（`node-a`、`node-b`），它**不会自动等于底层 K8s 集群实时状态**。如果把模拟卡位直接当成真实 Pod 调度结果，会出现两套调度决策不一致。

接入真实 K8s 时有三种清晰路线：

### 路线 A：控制面退化为任务门户 + 队列（推荐小规模起步）

用户向 MiniCompute 提交任务后，后端创建 K8s Job 并直接交给 kube-scheduler：

- 平台只维护“业务任务状态”和排队准入（例如团队配额、提交审批），把**节点选择**完全交给 kube-scheduler；
- 后端通过 K8s API `watch` Job/Pod 状态更新 `RUNNING/COMPLETED`，取消任务对应删除 Job；
- 节点隔离直接映射 K8s cordon / taint，而不是自己维护另一份 node 表。

### 路线 B：平台决定目标节点，K8s 负责在该节点绑定 GPU

如果业务确实要求 MiniCompute 决定 `node-a`：

- 用稳定业务字段标识节点（真实 K8s 节点名、自定义 label 或 NodeFeatureDiscovery 标签）；
- 创建 Job 时写入 `nodeSelector` / `nodeAffinity`（必要时 `spec.nodeName` 直接绑定，但绕过了 kube-scheduler 的常规预选逻辑，要谨慎）；
- 同时要求 `limits.nvidia.com/gpu: g`，由 kubelet 和设备插件在该节点分配具体物理卡；
- 定期执行 **reconcile**：以 K8s 真实 Job/Pod 和 Node allocatable 校准本地账本，防止平台状态漂移。

### 路线 C：采用成熟的队列/批调度组件

多机分布式训练涉及 gang scheduling（一个 Job 的全部 rank 必须凑齐才能一起启动，否则各 rank 互相等待资源造成死锁），应采用 Volcano、Kueue 或 KubeFlow Training Operator，而不是手写几十行贪心逻辑硬扛。

## 5. 为什么当前 K8s 部署是单副本 + Recreate + RWO

1. **SQLite 文件锁语义与共享网络文件系统复杂**：`ReadWriteOnce` 限制卷同一时间只挂载到单个节点，`Recreate` 保证发布时旧 Pod 先完全退出再创建新 Pod。
2. **模拟 Timer 在进程内**：两个副本同时跑虽然通过 `BEGIN IMMEDIATE` 不会超分数据库卡位，但只有持有 Timer 的实例会在计时到期时主动触发完成；另一个实例重启前不会感知 Timer。单活动实例消除这种歧义。
3. **水平扩容的正确演进**：平台 API 无状态化（多副本），调度循环通过 K8s Lease 选主，任务生命周期交给外部 K8s Job，账本换 PostgreSQL。到那一步才适合多副本滚动更新。

## 6. 应用内 cordon 与 `kubectl cordon` 的异同

- 相同点：都只是**禁止新的调度落点**，不会主动驱逐或停止现有运行工作负载。
- 不同点：`kubectl cordon` 给真实 K8s Node 标记 `spec.unschedulable=true`，由 kube-scheduler 尊重；本项目按钮只修改应用内 `nodes.cordoned`，影响自身账本。两者概念对应，但不能声称调用了真实 K8s API。

## 7. 常用运维命令（具备 Docker / kubectl 的机器）

```bash
# Docker
docker build -t mini-ai-computing-platform:1.0.0 .
docker run --rm -p 127.0.0.1:8000:8000 -v mini-data:/data mini-ai-computing-platform:1.0.0

# Kubernetes（本机 kind / minikube 需先把镜像 load 进去）
kind load docker-image mini-ai-computing-platform:1.0.0
kubectl apply -k deploy/k8s
kubectl -n mini-compute rollout status deployment/mini-compute
kubectl -n mini-compute port-forward svc/mini-compute 8000:8000

# 查看平台容器和事件；GPU Job 需在有 NVIDIA 设备插件与对应 namespace 的真实集群运行
kubectl -n mini-compute get pods,pvc
kubectl create namespace gpu-workloads --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f deploy/k8s/example-gpu-job.yaml
kubectl -n gpu-workloads logs -f job/mini-compute-example-gpu
```

### 一键自动化运行时验收（推荐）

`scripts/verify_docker_k8s.sh` 封装了隔离 Compose 构建与部署、只读根文件系统/UID/持久化断言、容器重建恢复，以及独立 kind 集群创建、`kind load`、Kustomize 部署、PVC 挂载、删除 Pod 后数据恢复与自动清理：

```bash
./scripts/verify_docker_k8s.sh --skip-kind   # 只验 Compose
./scripts/verify_docker_k8s.sh               # Compose + kind
```

若机器无法直连 Docker Hub，可先通过可达镜像代理拉取 `kindest/node` 并打成本地 tag，再用 `KIND_NODE_IMAGE=...` 传给脚本。平台 Deployment 本身不请求 GPU；`example-gpu-job.yaml` 仍需真实 NVIDIA GPU 节点和设备插件才能从 Pending 进入运行。

2026-12-27 已在 Linux x86_64 主机（Docker 20.10.17 / Compose v2.6.0 / kind v0.20.0 / kubectl v1.27.3）完整运行上述验收脚本并通过（退出码 0）：kind 集群控制面 19 秒 Ready，平台 Deployment 滚动成功，PVC `Bound`，Pod 内非 root `UID=10001`，删除 Pod 重建后任务记录从 PVC 中 SQLite 正确恢复。示例 GPU Job 因测试宿主机无 NVIDIA GPU 未执行。
