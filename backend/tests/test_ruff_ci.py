import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path("scripts/check_ruff.py")


def run_check(*args: str | Path, repo: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, repo / SCRIPT, *args],
        cwd=repo,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def write_file(repo: Path, name: str, content: str) -> Path:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for name in (SCRIPT, Path("backend/pyproject.toml")):
        (tmp_path / name).parent.mkdir(parents=True)
        shutil.copyfile(ROOT / name, tmp_path / name)
    git(tmp_path, "init", "-q")
    return tmp_path


def test_base_checks_added_copied_modified_and_renamed_python(repo: Path) -> None:
    legacy = write_file(repo, "backend/app/legacy.py", "legacy=1\n")
    write_file(repo, "backend/app/modified.py", "value = 1\n")
    old = write_file(repo, "backend/tests/old.py", "renamed=2\n")
    deleted = write_file(repo, "backend/tests/deleted.py", "deleted=3\n")
    git(repo, "add", ".")
    base = git(repo, "write-tree")

    write_file(repo, "backend/tests/nested/added file.py", "added=4\n")
    shutil.copyfile(legacy, repo / "backend/app/copied.py")
    old.rename(repo / "backend/tests/renamed.py")
    deleted.unlink()
    git(repo, "add", "-A")
    write_file(repo, "backend/app/modified.py", "value=2\n")

    result = run_check("--base", base, repo=repo)
    assert result.returncode == 1, result.stdout
    assert {
        Path(line.removeprefix("Would reformat: ")).as_posix()
        for line in result.stdout.splitlines()
        if line.startswith("Would reformat: ")
    } == {
        "backend/app/copied.py",
        "backend/app/modified.py",
        "backend/tests/nested/added file.py",
        "backend/tests/renamed.py",
    }


def test_empty_diff_and_exclusions(repo: Path) -> None:
    write_file(repo, "backend/app/legacy.py", "value=1\n")
    write_file(repo, "backend/tests/clean.py", "value = 2\n")
    git(repo, "add", ".")
    base = git(repo, "write-tree")
    for path in (
        "backend/app/pkg/migrations/001.py",
        "backend/tests/alembic/versions/002.py",
        "backend/alembic/versions/003.py",
        "backend/app/notes.txt",
        "scripts/unrelated.py",
    ):
        write_file(repo, path, "print(undefined_name)\n")
    git(repo, "add", ".")

    for args in (("--base", base), ("--files",)):
        changed = run_check(*args, repo=repo)
        assert changed.returncode == 0, changed.stdout
        assert "No Python files to check" in changed.stdout

    full = run_check("--all", repo=repo)
    assert full.returncode == 1, full.stdout
    assert "All checks passed!" in full.stdout
    assert "Would reformat: backend/app/legacy.py" in full.stdout.replace("\\", "/")


def test_unknown_base_returns_a_git_error(repo: Path) -> None:
    result = run_check("--base", "missing-base-ref", repo=repo)
    assert result.returncode != 0
    assert "missing-base-ref" in result.stdout


@pytest.mark.parametrize(
    ("source", "diagnostic"),
    [("value = unknown_name\n", "F821"), ("value=1\n", "Would reformat:")],
)
def test_explicit_file_reports_violation_without_writing(
    tmp_path: Path, source: str, diagnostic: str
) -> None:
    path = write_file(tmp_path, "example.py", source)
    result = run_check("--files", path)
    assert result.returncode == 1, result.stdout
    assert diagnostic in result.stdout
    assert path.read_text(encoding="utf-8") == source


def test_backend_critical_rules_pass() -> None:
    result = run_check("--critical-only")
    assert result.returncode == 0, result.stdout


def test_runner_and_its_tests_pass_strict_checks() -> None:
    result = run_check("--files", SCRIPT, "backend/tests/test_ruff_ci.py")
    assert result.returncode == 0, result.stdout
    assert "All checks passed!" in result.stdout
    assert "2 files already formatted" in result.stdout


def test_workflow_and_pre_commit_config() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/lint.yml").read_text(encoding="utf-8"))
    events = workflow["on"]
    paths = {"backend/**", SCRIPT.as_posix(), ".github/workflows/lint.yml"}
    assert set(events) == {"pull_request", "push", "workflow_dispatch"}
    assert set(events["pull_request"]["paths"]) == set(events["push"]["paths"]) == paths
    assert events["push"]["branches"] == ["master"]

    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hooks = config["repos"][0]
    assert [hook["id"] for hook in hooks["hooks"]] == ["ruff", "ruff-format"]
    steps = workflow["jobs"]["ruff"]["steps"]
    version = hooks["rev"].removeprefix("v")
    assert any(f"ruff=={version}" in step.get("run", "") for step in steps)
