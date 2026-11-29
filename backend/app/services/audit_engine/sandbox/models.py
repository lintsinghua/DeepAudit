from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class SandboxProfile(StrEnum):
    BASE = "base"
    JVM_GO = "jvm-go"
    NATIVE = "native"
    DEEP = "deep"

    @property
    def image(self) -> str:
        return f"deepaudit/sandbox-{self.value}:latest"


class SandboxSpec(BaseModel):
    task_id: str = Field(min_length=1)
    profile: SandboxProfile = SandboxProfile.BASE
    image: str = Field(default_factory=lambda data: data["profile"].image)
    memory_limit: str = "1g"
    cpu_limit: float = Field(default=2.0, gt=0, allow_inf_nan=False)
    pids_limit: int = Field(default=256, gt=0)
    network_mode: Literal["none"] = "none"
    read_only_root: bool = False
    labels: dict[str, str] = Field(default_factory=dict)
    exclude_patterns: list[str] = Field(default_factory=list)
    # When the backend already sees the named volume, mount only project_root's
    # subdirectory of workspace_volume_root into this task's container.
    workspace_volume: str | None = None
    workspace_volume_root: Path | None = None


class ExecResult(BaseModel):
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool
    truncated: bool
