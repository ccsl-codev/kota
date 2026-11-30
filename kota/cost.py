"""The ``cost`` table: one row per release and step.

- ``wall_s``: wall time of the step.
- ``cpu_s``: user + system time of this process and of its waited-for children (and their
  children), over the step.
- ``peak_rss_mb``: ``ru_maxrss`` of RUSAGE_CHILDREN, in MiB: the largest single descendant
  process. It is a lifetime maximum of this process, so run one measured step per process
  when the steps must be told apart.
- ``private_mb``: peak, over samples every ``sample_s`` seconds, of the summed Private_Clean +
  Private_Dirty (``/proc/<pid>/smaps_rollup``) of this process and all its descendants, in MiB.
  Unlike ``peak_rss_mb`` it leaves out shared pages, such as git's mmap of a pack.
- ``disk_mb``: net growth, in MiB, of the bytes under the output dir.
"""

from __future__ import annotations

import json
import os
import resource
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import duckdb

MIB = 1024 * 1024


def tree_bytes(path: Path | None) -> int:
    if path is None or not Path(path).exists():
        return 0
    total = 0
    for root, _, names in os.walk(path):
        for name in names:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except FileNotFoundError:
                pass
    return total


def _private_kb(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/smaps_rollup") as handle:
            return sum(int(line.split()[1]) for line in handle
                       if line.startswith(("Private_Clean:", "Private_Dirty:")))
    except (OSError, ValueError, IndexError):
        return 0


def descendants(root: int) -> list[int]:
    children: dict[int, list[int]] = {}
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            with open(f"/proc/{entry.name}/stat") as handle:
                ppid = int(handle.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(ppid, []).append(int(entry.name))
    found, stack = [], [root]
    while stack:
        pid = stack.pop()
        found.append(pid)
        stack.extend(children.get(pid, []))
    return found


def tree_private_mb(root: int) -> float:
    return sum(_private_kb(pid) for pid in descendants(root)) / 1024


class _PrivateSampler(threading.Thread):
    def __init__(self, interval: float) -> None:
        super().__init__(daemon=True)
        self.interval, self.peak, self.done = interval, 0.0, threading.Event()

    def sample(self) -> None:
        self.peak = max(self.peak, tree_private_mb(os.getpid()))

    def run(self) -> None:
        while not self.done.wait(self.interval):
            self.sample()

    def stop(self) -> float:
        self.done.set()
        self.join()
        self.sample()
        return self.peak


def _cpu(usage: resource.struct_rusage) -> float:
    return usage.ru_utime + usage.ru_stime


@contextmanager
def measure(cost_dir: Path, release: str, step: str, settings: dict,
            out_dir: Path | None = None, sample_s: float = 5.0) -> Iterator[dict]:
    """Time the block and write its row to ``cost_dir``. The yielded row holds the values after."""
    row: dict = {}
    disk0 = tree_bytes(out_dir)
    self0 = resource.getrusage(resource.RUSAGE_SELF)
    child0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    sampler = _PrivateSampler(sample_s)
    sampler.sample()
    sampler.start()
    wall0 = time.perf_counter()
    try:
        yield row
    except BaseException:
        sampler.stop()
        raise
    wall = time.perf_counter() - wall0
    private = sampler.stop()
    self1 = resource.getrusage(resource.RUSAGE_SELF)
    child1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    row.update(
        release=release,
        step=step,
        settings=json.dumps(settings, sort_keys=True),
        wall_s=wall,
        cpu_s=(_cpu(self1) - _cpu(self0)) + (_cpu(child1) - _cpu(child0)),
        peak_rss_mb=child1.ru_maxrss / 1024,
        private_mb=private,
        disk_mb=(tree_bytes(out_dir) - disk0) / MIB,
    )
    write_cost(cost_dir, row)


def write_cost(cost_dir: Path, row: dict) -> Path:
    cost_dir = Path(cost_dir)
    cost_dir.mkdir(parents=True, exist_ok=True)
    path = cost_dir / f"cost-{time.time_ns()}-{os.getpid()}.parquet"
    with duckdb.connect() as db:
        db.execute(
            "CREATE TABLE cost (release VARCHAR, step VARCHAR, settings VARCHAR, wall_s DOUBLE, "
            "cpu_s DOUBLE, peak_rss_mb DOUBLE, private_mb DOUBLE, disk_mb DOUBLE)"
        )
        db.execute(
            "INSERT INTO cost VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [row["release"], row["step"], row["settings"], row["wall_s"], row["cpu_s"],
             row["peak_rss_mb"], row.get("private_mb"), row["disk_mb"]],
        )
        db.execute(f"COPY cost TO '{str(path).replace(chr(39), chr(39) * 2)}' (FORMAT parquet)")
    return path


def read_cost(cost_dir: Path) -> list[dict]:
    pattern = str(Path(cost_dir) / "cost-*.parquet")
    with duckdb.connect() as db:
        cursor = db.execute("SELECT * FROM read_parquet(?, union_by_name = true) ORDER BY release, step", [pattern])
        names = [d[0] for d in cursor.description]
        return [dict(zip(names, values)) for values in cursor.fetchall()]
