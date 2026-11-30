import asyncio
import os
import re
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from uuid import uuid4

MAX_INLINE_CHARS = 12_000
MAX_INLINE_LINES = 240


@dataclass(frozen=True)
class ArtifactResult:
    preview: str
    total_chars: int
    total_lines: int
    artifact_id: str | None = None


class ArtifactStore:
    def __init__(self, task_dir: Path):
        self.directory = Path(task_dir) / ".audit_artifacts"
        self.checkpoint_outputs: dict[str, str] | None = None

    def referenced_outputs(self, context: dict) -> dict[str, str]:
        """Retain shared file handles used by this conversation across workspace teardown."""
        if not self.checkpoint_outputs:
            return {}
        texts = (m.get("content") or "" for m in context["messages"])
        handles = {key for text in (*texts, *context["artifacts"].values()) if "artifact_id" in text
                   for key in re.findall(r"\b[a-f0-9]{32}\b", text)}
        return {key: self.checkpoint_outputs[key] for key in handles if key in self.checkpoint_outputs}

    @contextmanager
    def _directory_fd(self, *, create: bool = False):
        if create:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            yield fd
        finally:
            os.close(fd)

    async def store_output(self, output: str) -> ArtifactResult:
        def store() -> ArtifactResult:
            # Match universal newline iteration without allocating a list of all lines.
            breaks = output.count("\n") + output.count("\r") - output.count("\r\n")
            lines = breaks + int(bool(output) and not output.endswith(("\n", "\r")))
            if len(output) <= MAX_INLINE_CHARS and lines <= MAX_INLINE_LINES:
                return ArtifactResult(output, len(output), lines)
            artifact_id = uuid4().hex
            name = f"{artifact_id}.txt"
            with self._directory_fd(create=True) as directory:
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="") as file:
                        file.write(output)
                except BaseException:
                    os.unlink(name, dir_fd=directory)
                    raise
            preview = "".join(output[:1000].splitlines(keepends=True)[:12])
            return ArtifactResult(preview, len(output), lines, artifact_id)

        result = await asyncio.to_thread(store)
        if result.artifact_id and self.checkpoint_outputs is not None:
            self.checkpoint_outputs[result.artifact_id] = output
        return result

    async def read_artifact(
        self, artifact_id: str, offset_lines: int = 0, limit_lines: int = 200
    ) -> str:
        """Return at most limit_lines starting at a zero-based line offset."""
        if not re.fullmatch(r"[a-f0-9]{32}", artifact_id):
            raise ValueError("Invalid artifact ID")
        if offset_lines < 0 or limit_lines < 0:
            raise ValueError("Artifact offsets and limits must be nonnegative")
        if self.checkpoint_outputs and artifact_id in self.checkpoint_outputs:
            return "".join(self.checkpoint_outputs[artifact_id].splitlines(keepends=True)[offset_lines:offset_lines + limit_lines])

        def read() -> str:
            with self._directory_fd() as directory:
                fd = os.open(
                    f"{artifact_id}.txt",
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                    dir_fd=directory,
                )
                with os.fdopen(fd, encoding="utf-8", newline="") as file:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise ValueError("Expected a regular task artifact")
                    return "".join(islice(file, offset_lines, offset_lines + limit_lines))

        return await asyncio.to_thread(read)
