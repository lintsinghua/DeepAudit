#!/usr/bin/env python3
"""Run the backend's critical or strict Ruff checks from any working directory."""

import argparse
import os
import subprocess
import sys
from collections.abc import Sequence
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIRS = ("backend/app", "backend/tests")


def changed_files(base: str) -> list[str]:
    output = subprocess.check_output(
        [
            "git",
            "diff",
            "--name-only",
            "--diff-filter=ACMR",
            "-z",
            "--end-of-options",
            base,
            "--",
            *SOURCE_DIRS,
        ],
        cwd=ROOT,
    )
    return [
        path
        for path in os.fsdecode(output).split("\0")
        if path.endswith(".py") and "/migrations/" not in path and "/alembic/versions/" not in path
    ]


def run_ruff(files: Sequence[str], *options: str) -> int:
    ruff = [sys.executable, "-m", "ruff"] if find_spec("ruff") else ["ruff"]
    return subprocess.run(
        [*ruff, *options, "--config", "backend/pyproject.toml", "--", *files], cwd=ROOT
    ).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--base", metavar="REF", help="check tracked backend Python files against REF"
    )
    mode.add_argument("--files", nargs="*", metavar="PATH", help="check the named Python files")
    mode.add_argument(
        "--all", action="store_true", help="strictly check backend/app and backend/tests"
    )
    mode.add_argument(
        "--critical-only", action="store_true", help="check both trees for critical errors"
    )
    args = parser.parse_args()

    if args.critical_only:
        return run_ruff(SOURCE_DIRS, "check", "--select", "E9,F63,F7,F82")

    files: Sequence[str] = SOURCE_DIRS
    if args.base is not None:
        files = changed_files(args.base)
    elif args.files is not None:
        files = [os.path.abspath(path) for path in args.files if path.endswith(".py")]

    if not files:
        print("No Python files to check.")
        return 0

    lint = run_ruff(files, "check")
    formatting = run_ruff(files, "format", "--check")
    return lint or formatting


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)  # Git has already printed its diagnostic.
    except OSError as exc:
        sys.exit(str(exc))
