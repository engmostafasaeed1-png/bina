"""The worker's heartbeat file: written at the start of every worker round.

A container health check (laptop/docker-compose.laptop.yml) reads the file's age: a worker whose
loop has stopped going round, or that died, turns unhealthy. Standard library only, so the
check itself stays cheap.
"""

import os
import time
from pathlib import Path


def write_heartbeat(path: Path, now: float | None = None) -> None:
    """Create or touch ``path``; its modification time is the heartbeat."""
    stamp = time.time() if now is None else now
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    os.utime(path, (stamp, stamp))


def heartbeat_age(path: Path, now: float | None = None) -> float | None:
    """Seconds since the last heartbeat, or None when there has been none."""
    try:
        beat = path.stat().st_mtime
    except FileNotFoundError:
        return None
    return (time.time() if now is None else now) - beat
