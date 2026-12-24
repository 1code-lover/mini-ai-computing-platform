"""Seed a reproducible queue scenario via the public REST API (stdlib only)."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

BASE_URL = os.getenv("PLATFORM_URL", "http://127.0.0.1:8000").rstrip("/")


def post(path: str, body: dict) -> dict:
    request = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    tag = str(int(time.time()))[-5:]
    specs = [
        ("pretrain-gpt", 4, "torchrun --nproc_per_node=4 pretrain.py"),
        ("lora-sft", 2, "torchrun --nproc_per_node=2 sft.py"),
        ("eval-multimodal", 3, "python eval_multimodal.py"),
        ("inference-probe", 1, "python probe.py"),
    ]
    print(f"Submitting to {BASE_URL} ...")
    for name, gpu_count, command in specs:
        task = post(
            "/api/v1/tasks",
            {
                "name": f"{name}-{tag}",
                "gpu_count": gpu_count,
                "auto_complete": False,
                "duration_seconds": 120,
                "command": command,
            },
        )
        print(f"  {task['name']:<26} -> {task['status']:<8} node={task['node_name']} gpus={task['gpu_indices']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
