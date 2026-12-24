from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    database_path: str = str(PROJECT_ROOT / "data" / "minicompute.db")
    auto_executor: bool = True
    cors_origins: tuple[str, ...] = (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    )
    static_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "frontend" / "dist")

    @classmethod
    def from_env(cls) -> Settings:
        origins_raw = os.getenv("CORS_ORIGINS")
        origins = (
            tuple(item.strip() for item in origins_raw.split(",") if item.strip())
            if origins_raw
            else cls.cors_origins
        )
        static_raw = os.getenv("STATIC_DIR")
        return cls(
            database_path=os.getenv("DATABASE_PATH", str(PROJECT_ROOT / "data" / "minicompute.db")),
            auto_executor=os.getenv("AUTO_EXECUTOR", "true").lower() not in {"0", "false", "no"},
            cors_origins=origins,
            static_dir=Path(static_raw) if static_raw else PROJECT_ROOT / "frontend" / "dist",
        )
