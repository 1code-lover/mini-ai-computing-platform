from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_kubernetes_manifests_preserve_single_writer_and_rwo_storage():
    deploy_dir = ROOT / "deploy" / "k8s"
    documents = []
    for manifest in sorted(deploy_dir.glob("*.yaml")):
        with manifest.open(encoding="utf-8") as handle:
            documents.extend(doc for doc in yaml.safe_load_all(handle) if doc)

    deployment = next(doc for doc in documents if doc.get("kind") == "Deployment")
    pvc = next(doc for doc in documents if doc.get("kind") == "PersistentVolumeClaim")
    container = deployment["spec"]["template"]["spec"]["containers"][0]

    assert deployment["spec"]["replicas"] == 1
    assert deployment["spec"]["strategy"]["type"] == "Recreate"
    assert pvc["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert container["readinessProbe"]["httpGet"]["path"] == "/api/v1/health"
    assert container["securityContext"]["allowPrivilegeEscalation"] is False


def test_compose_and_dockerfile_are_consistent():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    service = compose["services"]["platform"]
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert service["ports"] == ["${BIND_ADDRESS:-127.0.0.1}:${PORT:-8000}:8000"]
    assert "platform-data:/data" in service["volumes"]
    assert service["read_only"] is True
    assert "no-new-privileges:true" in service["security_opt"]
    assert '"--workers", "1"' in dockerfile


def test_example_gpu_job_requests_extended_resource_on_workload_not_platform():
    job = yaml.safe_load((ROOT / "deploy" / "k8s" / "example-gpu-job.yaml").read_text(encoding="utf-8"))
    worker = job["spec"]["template"]["spec"]["containers"][0]
    platform = yaml.safe_load((ROOT / "deploy" / "k8s" / "03-deployment.yaml").read_text(encoding="utf-8"))
    platform_container = platform["spec"]["template"]["spec"]["containers"][0]

    assert worker["resources"]["limits"]["nvidia.com/gpu"] == 1
    assert "nvidia.com/gpu" not in platform_container["resources"].get("limits", {})


def test_runtime_verify_script_is_bash_safe_and_lf_only():
    raw = (ROOT / "scripts" / "verify_docker_k8s.sh").read_bytes()

    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in raw
    assert raw.startswith(b"#!/usr/bin/env bash\n")
    text = raw.decode("utf-8")
    assert "set -euo pipefail" in text
    assert 'export KUBECONFIG="${TMP_DIR}/kubeconfig"' in text
    assert "127.0.0.1:${VERIFY_PORT}:8000" in text
    assert "Expected non-root UID 10001" in text
    assert "sha256sum -c -" in text
    assert 'if [[ "${KEEP_RESOURCES}" != "1" ]]; then' in text
