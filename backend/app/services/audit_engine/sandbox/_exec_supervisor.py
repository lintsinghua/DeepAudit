"""Run inside the Linux sandbox. Closing Docker exec's stdin cancels this command."""

import ctypes
import os
import select
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path


def stop_children() -> None:
    # As a subreaper we inherit orphaned grandchildren, including children that
    # started a new session. Each wait adopts the next generation before we rescan.
    children = Path(f"/proc/self/task/{os.getpid()}/children")
    while pids := children.read_text().split():
        for pid in pids:
            with suppress(ProcessLookupError):
                os.kill(int(pid), signal.SIGKILL)
        os.waitpid(-1, 0)


def run(timeout: float, argv: list[str]) -> int:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) < 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), "Could not supervise sandbox descendants")
    poller = select.poll()
    poller.register(0, select.POLLIN)
    if poller.poll(0):
        return 124
    try:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 127 if isinstance(exc, FileNotFoundError) else 126
    deadline = time.monotonic() + timeout
    pidfd = None
    try:
        # Older kernels can use a bounded poll interval instead of a pidfd.
        with suppress(OSError):
            pidfd = os.pidfd_open(child.pid)
            poller.register(pidfd, select.POLLIN)
        while (status := child.poll()) is None:
            remaining = deadline - time.monotonic()
            wait = remaining if pidfd is not None else min(remaining, 0.05)
            if remaining <= 0 or any(fd == 0 for fd, _ in poller.poll(max(1, int(wait * 1000)))):
                stop_children()
                return 124
        return 128 - status if status < 0 else status
    finally:
        if pidfd is not None:
            os.close(pidfd)


if __name__ == "__main__":
    sys.exit(run(float(sys.argv[1]), sys.argv[2:]))
