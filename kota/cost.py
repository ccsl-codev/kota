"""The ``cost`` table: one row per release and step.

- ``wall_s``: wall time of the step.
- ``cpu_s``: user + system time of this process and of its waited-for children (and their
  children), over the step.
- ``peak_rss_mb``: ``ru_maxrss`` of RUSAGE_CHILDREN, in MiB: the largest single descendant
  process. It is a lifetime maximum of this process, so run one measured step per process
  when the steps must be told apart.
- ``disk_mb``: net growth, in MiB, of the bytes under the output dir.
"""

from __future__ import annotations

import json
import os
import resource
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


def _cpu(usage: resource.struct_rusage) -> float:
    return usage.ru_utime + usage.ru_stime


@contextmanager
def measure(cost_dir: Path, release: str, step: str, settings: dict,
            out_dir: Path | None = None) -> Iterator[dict]:
    """Time the block and write its row to ``cost_dir``. The yielded row holds the values after."""
    row: dict = {}
    disk0 = tree_bytes(out_dir)
    self0 = resource.getrusage(resource.RUSAGE_SELF)
    child0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    wall0 = time.perf_counter()
    yield row
    wall = time.perf_counter() - wall0
    self1 = resource.getrusage(resource.RUSAGE_SELF)
    child1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    row.update(
        release=release,
        step=step,
        settings=json.dumps(settings, sort_keys=True),
        wall_s=wall,
        cpu_s=(_cpu(self1) - _cpu(self0)) + (_cpu(child1) - _cpu(child0)),
        peak_rss_mb=child1.ru_maxrss / 1024,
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
            "cpu_s DOUBLE, peak_rss_mb DOUBLE, disk_mb DOUBLE)"
        )
        db.execute(
            "INSERT INTO cost VALUES (?, ?, ?, ?, ?, ?, ?)",
            [row["release"], row["step"], row["settings"], row["wall_s"], row["cpu_s"],
             row["peak_rss_mb"], row["disk_mb"]],
        )
        db.execute(f"COPY cost TO '{str(path).replace(chr(39), chr(39) * 2)}' (FORMAT parquet)")
    return path


def read_cost(cost_dir: Path) -> list[dict]:
    pattern = str(Path(cost_dir) / "cost-*.parquet")
    with duckdb.connect() as db:
        cursor = db.execute("SELECT * FROM read_parquet(?) ORDER BY release, step", [pattern])
        names = [d[0] for d in cursor.description]
        return [dict(zip(names, values)) for values in cursor.fetchall()]
