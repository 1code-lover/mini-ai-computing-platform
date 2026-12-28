#!/usr/bin/env bash
# Real Docker Compose + kind runtime acceptance for Mini AI Computing Platform.
# Intended for a normal non-nested Linux Docker host (or WSL2 with systemd/Docker).
# Usage:
#   ./scripts/verify_docker_k8s.sh                  # Compose + kind acceptance, cleans up at exit
#   ./scripts/verify_docker_k8s.sh --skip-kind      # Only Docker Compose acceptance
#   KEEP_RESOURCES=1 ./scripts/verify_docker_k8s.sh # Keep containers/kind cluster for manual inspection
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_COMPOSE=1
RUN_KIND=1
KEEP_RESOURCES="${KEEP_RESOURCES:-0}"
VERIFY_PORT="${VERIFY_PORT:-18080}"
K8S_PORT="${K8S_PORT:-18081}"
IMAGE_NAME="${IMAGE_NAME:-mini-ai-computing-platform:1.0.0}"
KIND_CLUSTER="${KIND_CLUSTER_NAME:-mini-compute-verify}"
KIND_NODE_IMAGE="${KIND_NODE_IMAGE:-}"
INSTALL_TOOLS="${INSTALL_TOOLS:-0}"
FORCE_LOW_MEM="${FORCE_LOW_MEM:-0}"
KIND_VERSION="${KIND_VERSION:-v0.20.0}"
KUBECTL_VERSION="${KUBECTL_VERSION:-v1.27.3}"
PROJECT="mini-verify-$$"

usage() {
  cat <<'EOF'
Usage: ./scripts/verify_docker_k8s.sh [--skip-kind | --skip-compose] [--keep]

Options:
  --skip-kind     Run only Docker Compose build/runtime acceptance.
  --skip-compose  Run only kind/Kubernetes acceptance (builds image if missing).
  --keep          Keep Compose service and kind cluster after tests (KEEP_RESOURCES=1).

Environment overrides:
  VERIFY_PORT=18080        Host loopback port for Compose HTTP checks.
  K8S_PORT=18081           Host loopback port for kind port-forward checks.
  KIND_NODE_IMAGE=...      Custom node image for kind (for pre-pulled mirror tags).
  INSTALL_TOOLS=1          Download missing kind/kubectl into ~/.cache/mini-verify/bin.
  FORCE_LOW_MEM=1          Skip the kind preflight warning threshold (< 900 MiB available).
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-kind) RUN_KIND=0 ;;
    --skip-compose) RUN_COMPOSE=0 ;;
    --keep) KEEP_RESOURCES=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "Please run this script on a Linux Docker host or inside WSL2 (not Git Bash on Windows)." >&2
  exit 1
fi

for cmd in docker python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "Missing required command: $cmd" >&2
    exit 1
  fi
done
if ! docker info >/dev/null 2>&1; then
  echo "Docker daemon is unreachable or current user lacks permission (add user to docker group / start dockerd)." >&2
  exit 1
fi
if [[ "${RUN_COMPOSE}" == "1" ]] && [[ ! -f "${ROOT}/frontend/dist/index.html" ]]; then
  echo "Pre-built frontend/dist/index.html not found; Dockerfile stage 1 will build it from source anyway." >&2
fi

DOCKER_COMPOSE=()
if docker compose version >/dev/null 2>&1; then
  DOCKER_COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  DOCKER_COMPOSE=(docker-compose)
fi
if [[ "${RUN_COMPOSE}" == "1" ]] && [[ ${#DOCKER_COMPOSE[@]} -eq 0 ]]; then
  echo "Docker Compose plugin or docker-compose binary is required." >&2
  exit 1
fi

MEM_AVAIL_MB="$(awk '/MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo)"
SWAP_TOTAL_MB="$(awk '/SwapTotal:/ {printf "%d", $2/1024}' /proc/meminfo)"
echo "[preflight] MemAvailable=${MEM_AVAIL_MB} MiB, SwapTotal=${SWAP_TOTAL_MB} MiB"
if [[ "${RUN_KIND}" == "1" && "${MEM_AVAIL_MB}" -lt 900 && "${FORCE_LOW_MEM}" != "1" ]]; then
  echo "Available memory is below 900 MiB. Starting a kind control plane here risks OOM killing existing workloads." >&2
  echo "Free memory on a normal host first; or set FORCE_LOW_MEM=1 to take that risk explicitly." >&2
  exit 1
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mini-runtime-verify.XXXXXX")"
COMPOSE_FILE="${TMP_DIR}/compose.yml"
STATE_FILE="${TMP_DIR}/state.json"
export KUBECONFIG="${TMP_DIR}/kubeconfig"
PF_PID=""
COMPOSE_STARTED=0
KIND_CREATED=0

stop_pf() {
  if [[ -n "${PF_PID}" ]]; then
    kill "${PF_PID}" 2>/dev/null || true
    wait "${PF_PID}" 2>/dev/null || true
    PF_PID=""
  fi
}

cleanup() {
  set +e
  stop_pf
  if [[ "${KEEP_RESOURCES}" != "1" ]]; then
    if [[ "${COMPOSE_STARTED}" == "1" ]] && [[ ${#DOCKER_COMPOSE[@]} -gt 0 ]]; then
      echo "[cleanup] Removing temporary Compose project ${PROJECT} and its test volume"
      "${DOCKER_COMPOSE[@]}" -p "${PROJECT}" -f "${COMPOSE_FILE}" down -v --remove-orphans >/dev/null 2>&1 || true
    fi
    if [[ "${KIND_CREATED}" == "1" ]]; then
      echo "[cleanup] Deleting temporary kind cluster ${KIND_CLUSTER}"
      kind delete cluster --name "${KIND_CLUSTER}" >/dev/null 2>&1 || true
    fi
  else
    echo "[keep] Resources kept. Compose project: ${PROJECT}; kind cluster: ${KIND_CLUSTER}"
    echo "[keep] Compose file kept at ${COMPOSE_FILE}; kubeconfig kept at ${KUBECONFIG}; state kept at ${STATE_FILE}"
  fi
  if [[ "${KEEP_RESOURCES}" != "1" ]]; then
    rm -rf "${TMP_DIR}"
  fi
}
trap cleanup EXIT

cat > "${COMPOSE_FILE}" <<EOF
services:
  platform:
    build: ${ROOT}
    image: ${IMAGE_NAME}
    ports:
      - "127.0.0.1:${VERIFY_PORT}:8000"
    environment:
      DATABASE_PATH: /data/minicompute.db
      AUTO_EXECUTOR: "true"
    volumes:
      - platform-data:/data
    restart: unless-stopped
    read_only: true
    tmpfs:
      - /tmp:size=64m
    security_opt:
      - no-new-privileges:true
    healthcheck:
      test:
        - CMD
        - python
        - -c
        - import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)
      interval: 5s
      timeout: 4s
      start_period: 10s
      retries: 20
volumes:
  platform-data:
EOF

cat > "${TMP_DIR}/http_check.py" <<'PY'
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def request(method, url, payload=None, headers=None, expected=(200,)):
    data = None if payload is None else json.dumps(payload).encode()
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            status = resp.status
            raw = resp.read().decode()
            resp_headers = dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read().decode(errors="replace")
        resp_headers = dict(exc.headers.items())
    assert status in expected, f"{method} {url}: expected {expected}, got {status}: {raw[:400]}"
    body = json.loads(raw) if raw.strip().startswith(("{", "[")) else {}
    return body, resp_headers, status


def post_task(base, name, gpu, run_id, suffix, expected=(201,)):
    body, _, status = request(
        "POST",
        f"{base}/api/v1/tasks",
        {"name": f"{run_id}-{name}", "gpu_count": gpu, "auto_complete": False, "duration_seconds": 3600},
        {"Idempotency-Key": f"{run_id}-{suffix}"},
        expected=expected,
    )
    return body, status


def wait_ready(base, tries=90):
    for _ in range(tries):
        try:
            body, _, _ = request("GET", f"{base}/healthz")
            if body.get("status") == "ok":
                return
        except Exception:
            pass
        time.sleep(2)
    raise SystemExit(f"Timed out waiting for {base}/healthz")


def seed_compose(base, state_path, run_id):
    wait_ready(base)
    _, headers, _ = request("GET", f"{base}/api/v1/cluster")
    lower = {k.lower(): v for k, v in headers.items()}
    assert lower.get("x-content-type-options") == "nosniff"
    assert lower.get("x-frame-options") == "DENY"

    t4, _ = post_task(base, "t4", 4, run_id, "t4")
    t2, _ = post_task(base, "t2", 2, run_id, "t2")
    t3, _ = post_task(base, "t3", 3, run_id, "t3")
    t1, code1 = post_task(base, "t1", 1, run_id, "t1")
    assert code1 == 201

    assert (t4["status"], t4["node_name"]) == ("RUNNING", "node-a")
    assert (t2["status"], t2["node_name"]) == ("RUNNING", "node-b")
    assert t3["status"] == "QUEUED" and t1["status"] == "QUEUED"

    t1_replay, code_replay = post_task(base, "t1", 1, run_id, "t1", expected=(200,))
    assert code_replay == 200 and t1_replay["id"] == t1["id"], "Idempotency-Key replay failed"

    bad_payload = {"name": f"{run_id}-typo", "gpu_count": 1, "auto_complate": True}
    request("POST", f"{base}/api/v1/tasks", bad_payload, expected=(422,))

    done2, _, _ = request(
        "POST",
        f"{base}/api/v1/tasks/{t2['id']}/complete",
        {"expected_version": t2["version"]},
        expected=(200,),
    )
    assert done2["status"] == "COMPLETED"

    t3_now, _, _ = request("GET", f"{base}/api/v1/tasks/{t3['id']}")
    t1_now, _, _ = request("GET", f"{base}/api/v1/tasks/{t1['id']}")
    assert t3_now["status"] == "QUEUED", "3-GPU task must stay queued (no cross-node split)"
    assert (t1_now["status"], t1_now["node_name"]) == ("RUNNING", "node-b"), "1-GPU backfill failed"

    extra, _ = post_task(base, "extra", 1, run_id, "extra")
    assert extra["status"] == "RUNNING"
    canceled, _, _ = request(
        "POST",
        f"{base}/api/v1/tasks/{extra['id']}/cancel",
        {"expected_version": extra["version"], "reason": "runtime verify"},
        expected=(200,),
    )
    assert canceled["status"] == "CANCELED" and canceled["gpu_indices"] == []

    Path(state_path).write_text(json.dumps({"t4": t4["id"], "t1": t1["id"], "t3": t3["id"]}))
    print("[http] Compose scheduling/backfill/idempotency/422/cancel assertions PASSED")


def verify_compose_recreated(base, state_path):
    wait_ready(base)
    state = json.loads(Path(state_path).read_text())
    t4, _, _ = request("GET", f"{base}/api/v1/tasks/{state['t4']}")
    t1, _, _ = request("GET", f"{base}/api/v1/tasks/{state['t1']}")
    t3, _, _ = request("GET", f"{base}/api/v1/tasks/{state['t3']}")
    assert (t4["status"], t4["node_name"]) == ("RUNNING", "node-a")
    assert (t1["status"], t1["node_name"]) == ("RUNNING", "node-b")
    assert t3["status"] == "QUEUED"
    print("[http] Compose container recreate + named-volume SQLite + timer recovery PASSED")


def seed_k8s(base, state_path, run_id):
    wait_ready(base)
    task, _ = post_task(base, "k8s-task", 2, run_id, "k8s")
    assert task["status"] == "RUNNING" and task["node_name"] in ("node-a", "node-b")
    Path(state_path).write_text(json.dumps({"task": task["id"]}))
    print(f"[http] K8s service submission PASSED (task={task['id']}, node={task['node_name']})")


def verify_k8s_recreated(base, state_path):
    wait_ready(base)
    state = json.loads(Path(state_path).read_text())
    task, _, _ = request("GET", f"{base}/api/v1/tasks/{state['task']}")
    assert task["status"] == "RUNNING"
    print("[http] K8s Pod deletion/recreate + PVC data persistence PASSED")


mode, base, state = sys.argv[1], sys.argv[2], sys.argv[3]
if mode == "seed-compose":
    seed_compose(base, state, sys.argv[4])
elif mode == "verify-compose":
    verify_compose_recreated(base, state)
elif mode == "seed-k8s":
    seed_k8s(base, state, sys.argv[4])
elif mode == "verify-k8s":
    verify_k8s_recreated(base, state)
else:
    raise SystemExit(f"Unknown mode: {mode}")
PY

wait_container_healthy() {
  local cid health
  cid="$("${DOCKER_COMPOSE[@]}" -p "${PROJECT}" -f "${COMPOSE_FILE}" ps -q platform)"
  if [[ -z "${cid}" ]]; then
    echo "Compose container not found" >&2
    return 1
  fi
  for _ in {1..90}; do
    health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "${cid}")"
    if [[ "${health}" == "healthy" ]]; then
      return 0
    fi
    sleep 2
  done
  "${DOCKER_COMPOSE[@]}" -p "${PROJECT}" -f "${COMPOSE_FILE}" logs --tail=80 >&2 || true
  echo "Compose container did not become healthy (last status=${health})" >&2
  return 1
}

if [[ "${RUN_COMPOSE}" == "1" ]]; then
  echo "[compose] Building project Dockerfile via Compose (project=${PROJECT})"
  (cd "${ROOT}" && "${DOCKER_COMPOSE[@]}" -p "${PROJECT}" -f "${COMPOSE_FILE}" build)
  COMPOSE_STARTED=1
  (cd "${ROOT}" && "${DOCKER_COMPOSE[@]}" -p "${PROJECT}" -f "${COMPOSE_FILE}" up -d --no-build)
  wait_container_healthy
  CID="$("${DOCKER_COMPOSE[@]}" -p "${PROJECT}" -f "${COMPOSE_FILE}" ps -q platform)"

  UID_OUT="$(docker exec "${CID}" id -u)"
  [[ "${UID_OUT}" == "10001" ]] || { echo "Expected non-root UID 10001, got ${UID_OUT}" >&2; exit 1; }
  [[ "$(docker inspect --format '{{.HostConfig.ReadonlyRootfs}}' "${CID}")" == "true" ]]
  if docker exec "${CID}" sh -c 'touch /root-fs-should-fail' >/dev/null 2>&1; then
    echo "Root filesystem is writable despite read_only: true" >&2
    exit 1
  fi
  docker exec "${CID}" sh -c 'touch /tmp/verify-ok && touch /data/verify-ok && rm -f /tmp/verify-ok /data/verify-ok'
  echo "[compose] Non-root UID, read-only rootfs, tmpfs and named volume checks PASSED"

  RUN_ID="docker-$(date +%s)"
  python3 "${TMP_DIR}/http_check.py" seed-compose "http://127.0.0.1:${VERIFY_PORT}" "${STATE_FILE}" "${RUN_ID}"
  (cd "${ROOT}" && "${DOCKER_COMPOSE[@]}" -p "${PROJECT}" -f "${COMPOSE_FILE}" up -d --force-recreate --no-build)
  wait_container_healthy
  python3 "${TMP_DIR}/http_check.py" verify-compose "http://127.0.0.1:${VERIFY_PORT}" "${STATE_FILE}"
fi

ensure_kind_tools() {
  if command -v kind >/dev/null 2>&1 && command -v kubectl >/dev/null 2>&1; then
    return 0
  fi
  if [[ "${INSTALL_TOOLS}" != "1" ]]; then
    echo "kind and kubectl are required for the kind stage. Preinstall them or rerun with INSTALL_TOOLS=1." >&2
    exit 1
  fi
  if ! command -v sha256sum >/dev/null 2>&1; then
    echo "sha256sum is required to verify downloaded kind/kubectl binaries." >&2
    exit 1
  fi
  local bin_dir="${XDG_CACHE_HOME:-$HOME/.cache}/mini-verify/bin" arch tmp_dl
  arch="$(uname -m)"
  [[ "${arch}" == "x86_64" ]] && arch=amd64
  [[ "${arch}" == "aarch64" ]] && arch=arm64
  mkdir -p "${bin_dir}"
  tmp_dl="$(mktemp -d)"
  if ! command -v kind >/dev/null 2>&1; then
    echo "[tools] Downloading kind ${KIND_VERSION} to temporary path with SHA256 verification"
    curl -fL --retry 3 --max-time 600 -o "${tmp_dl}/kind" "https://github.com/kubernetes-sigs/kind/releases/download/${KIND_VERSION}/kind-linux-${arch}"
    curl -fL --retry 3 --max-time 60 -o "${tmp_dl}/kind.sha256sum" "https://github.com/kubernetes-sigs/kind/releases/download/${KIND_VERSION}/kind-linux-${arch}.sha256sum"
    echo "$(awk '{print $1}' "${tmp_dl}/kind.sha256sum")  ${tmp_dl}/kind" | sha256sum -c -
    install -m 0755 "${tmp_dl}/kind" "${bin_dir}/kind"
  fi
  if ! command -v kubectl >/dev/null 2>&1; then
    echo "[tools] Downloading kubectl ${KUBECTL_VERSION} to temporary path with SHA256 verification"
    curl -fL --retry 3 --max-time 600 -o "${tmp_dl}/kubectl" "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${arch}/kubectl"
    curl -fL --retry 3 --max-time 60 -o "${tmp_dl}/kubectl.sha256" "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${arch}/kubectl.sha256"
    echo "$(cat "${tmp_dl}/kubectl.sha256")  ${tmp_dl}/kubectl" | sha256sum -c -
    install -m 0755 "${tmp_dl}/kubectl" "${bin_dir}/kubectl"
  fi
  rm -rf "${tmp_dl}"
  export PATH="${bin_dir}:${PATH}"
  kind version
  kubectl version --client=true
}

if [[ "${RUN_KIND}" == "1" ]]; then
  ensure_kind_tools
  echo "[kind] Creating isolated kind cluster ${KIND_CLUSTER}"
  KIND_ARGS=(create cluster --name "${KIND_CLUSTER}" --kubeconfig "${KUBECONFIG}" --wait 120s)
  if [[ -n "${KIND_NODE_IMAGE}" ]]; then
    KIND_ARGS+=(--image "${KIND_NODE_IMAGE}")
  fi
  kind "${KIND_ARGS[@]}"
  KIND_CREATED=1

  kubectl wait --for=condition=Ready nodes --all --timeout=180s

  if ! docker image inspect "${IMAGE_NAME}" >/dev/null 2>&1; then
    echo "[kind] Image ${IMAGE_NAME} missing locally, building via docker build"
    docker build -t "${IMAGE_NAME}" "${ROOT}"
  fi
  kind load docker-image "${IMAGE_NAME}" --name "${KIND_CLUSTER}"

  kubectl apply -k "${ROOT}/deploy/k8s"
  kubectl -n mini-compute rollout status deployment/mini-compute --timeout=240s

  PVC_PHASE="$(kubectl -n mini-compute get pvc mini-compute-data -o jsonpath='{.status.phase}')"
  [[ "${PVC_PHASE}" == "Bound" ]] || { echo "PVC is not Bound: ${PVC_PHASE}" >&2; exit 1; }
  POD_UID="$(kubectl -n mini-compute exec deployment/mini-compute -- id -u)"
  [[ "${POD_UID}" == "10001" ]] || { echo "K8s pod expected UID 10001, got ${POD_UID}" >&2; exit 1; }
  echo "[kind] Deployment rollout, PVC Bound and non-root UID checks PASSED"

  start_pf() {
    stop_pf
    kubectl -n mini-compute port-forward --address 127.0.0.1 svc/mini-compute "${K8S_PORT}:8000" >"${TMP_DIR}/pf.log" 2>&1 &
    PF_PID=$!
    for _ in {1..40}; do
      if python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${K8S_PORT}/healthz', timeout=2)" >/dev/null 2>&1; then
        return 0
      fi
      sleep 1
    done
    cat "${TMP_DIR}/pf.log" >&2 || true
    echo "Timed out establishing kubectl port-forward" >&2
    return 1
  }

  start_pf
  python3 "${TMP_DIR}/http_check.py" seed-k8s "http://127.0.0.1:${K8S_PORT}" "${STATE_FILE}" "k8s-$(date +%s)"
  kubectl -n mini-compute delete pod -l app=mini-compute --wait=true
  kubectl -n mini-compute rollout status deployment/mini-compute --timeout=240s
  start_pf
  python3 "${TMP_DIR}/http_check.py" verify-k8s "http://127.0.0.1:${K8S_PORT}" "${STATE_FILE}"
  stop_pf
fi

echo ""
echo "ALL REQUESTED RUNTIME CHECKS PASSED."
echo "Note: this verifies platform orchestration, security context and ledger persistence; task execution itself uses MockExecutor (not real CUDA training)."
