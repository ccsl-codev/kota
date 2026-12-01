"""Step 3, lines: blame every file of a revision in N processes; stream the units to Parquet.

Output: ``<out_dir>/lines-NNNNN.parquet``, one row per Unit, with the adapter name and the
revision. A file whose time limit passes falls back to plain blame and is logged as
``PLAIN-BLAME <path> after <N> s of -C100``, as the cregit fork does.

Memory guard (``max_private_mb``): when the sampled private memory of this process tree is
above the limit, no new file starts until it falls, the job count drops by one (not below 1),
and ``MEMORY-GUARD ...`` is logged. A running blame is never stopped. The CLI writes a cost row
(``kota.cost``) to ``--cost-dir``, by default ``<out_dir>/../cost``.
"""

from __future__ import annotations

import argparse
import csv
import logging
import multiprocessing
import os
import subprocess
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import duckdb

from kota import cost
from kota.adapters.attribution import PRESETS, GitBlameLines, git_dir
from kota.adapters.base import Unit

log = logging.getLogger("kota.blame")

KOTA_WORK = Path.home() / "Projects" / "kota-work"

COLUMNS = (
    "{'adapter': 'VARCHAR', 'rev': 'VARCHAR', 'path': 'VARCHAR', 'commit': 'VARCHAR', "
    "'author_name': 'VARCHAR', 'author_email': 'VARCHAR', 'author_time': 'BIGINT', 'count': 'BIGINT'}"
)


@dataclass
class BlameResult:
    files: int = 0
    rows: int = 0
    lines: int = 0
    parts: list[Path] = field(default_factory=list)
    fallbacks: list[tuple[str, str]] = field(default_factory=list)
    file_stats: list[tuple[str, int, float]] = field(default_factory=list)
    memory_stops: list[tuple[float, int]] = field(default_factory=list)


class RefusedRepo(RuntimeError):
    pass


def alternate_users(objects: Path, root: Path) -> list[Path]:
    """Repositories under ``root`` whose ``objects/info/alternates`` names ``objects``."""
    target = Path(objects).resolve()
    users = []
    for top, _, names in os.walk(root):
        info = Path(top)
        if "alternates" not in names or info.name != "info" or info.parent.name != "objects":
            continue
        try:
            lines = (info / "alternates").read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if line and not line.startswith("#") and (info.parent / line).resolve() == target:
                users.append(info.parent.parent)
                break
    return sorted(users)


def write_commit_graph(repo: Path, root: Path = KOTA_WORK) -> Path:
    """``git commit-graph write --reachable``, only on a repository under ``root`` (KOTA's own)
    that no other repository under ``root`` uses as an alternate."""
    gitdir = Path(git_dir(str(repo))).resolve()
    if not gitdir.is_relative_to(Path(root).resolve()):
        raise RefusedRepo(f"refusing to write a commit-graph in {gitdir}: not under {root}")
    users = alternate_users(gitdir / "objects", root)
    if users:
        raise RefusedRepo(f"refusing to write a commit-graph in {gitdir}: it is an alternate of "
                          + ", ".join(str(u) for u in users))
    subprocess.run(["git", "--git-dir", str(gitdir), "commit-graph", "write", "--reachable"],
                   check=True, capture_output=True)
    return gitdir / "objects" / "info" / "commit-graph"


def _quote(path: Path) -> str:
    return str(path).replace("'", "''")


def _blame_one(adapter: GitBlameLines, repo: Path, rev: str, path: str):
    started = time.monotonic()
    units, fallback = adapter.blame(repo, rev, path)
    return path, units, fallback, time.monotonic() - started


class _PartWriter:
    def __init__(self, out_dir: Path, adapter: str, rev: str, memory_limit: str, threads: int,
                 part_rows: int) -> None:
        self.out_dir, self.adapter, self.rev, self.part_rows = out_dir, adapter, rev, part_rows
        self.spool_path = out_dir / ".lines-spool.csv"
        self.spool = open(self.spool_path, "w", newline="", encoding="utf-8", errors="replace")
        self.writer = csv.writer(self.spool, quoting=csv.QUOTE_ALL)
        self.pending = 0
        self.parts: list[Path] = []
        self.db = duckdb.connect()
        self.db.execute(f"SET memory_limit = '{memory_limit}'")
        self.db.execute(f"SET threads = {int(threads)}")

    def add(self, units: Iterable[Unit]) -> None:
        for u in units:
            self.writer.writerow((self.adapter, self.rev, u.path, u.commit, u.author_name,
                                  u.author_email, int(u.author_time.timestamp()), u.count))
            self.pending += 1
        if self.pending >= self.part_rows:
            self.flush()

    def flush(self) -> None:
        self.spool.flush()
        part = self.out_dir / f"lines-{len(self.parts):05d}.parquet"
        self.db.execute(
            f"COPY (SELECT adapter, rev, path, \"commit\", author_name, author_email, "
            f"to_timestamp(author_time) AS author_time, \"count\" "
            f"FROM read_csv(?, header = false, delim = ',', quote = '\"', escape = '\"', "
            f"auto_detect = false, columns = {COLUMNS})) "
            f"TO '{_quote(part)}' (FORMAT parquet, COMPRESSION zstd)",
            [str(self.spool_path)],
        )
        self.parts.append(part)
        self.spool.seek(0)
        self.spool.truncate()
        self.pending = 0

    def close(self) -> list[Path]:
        if self.pending or not self.parts:
            self.flush()
        self.spool.close()
        self.spool_path.unlink()
        self.db.close()
        return self.parts


def run_blame(
    adapter: GitBlameLines,
    repo: Path,
    rev: str,
    out_dir: Path,
    *,
    jobs: int = 1,
    memory_limit: str = "1GB",
    threads: int = 1,
    paths: list[str] | None = None,
    part_rows: int = 1_000_000,
    commit_graph: bool = False,
    max_private_mb: float | None = None,
    sampler: Callable[[], float] | None = None,
    guard_sample_s: float = 1.0,
) -> BlameResult:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    repo = Path(repo)
    if commit_graph:
        write_commit_graph(repo)
    todo = list(adapter.files(repo, rev) if paths is None else paths)
    result = BlameResult(files=len(todo))
    writer = _PartWriter(out_dir, adapter.name, rev, memory_limit, threads, part_rows)
    allowed = max(1, jobs)
    guard = max_private_mb is not None
    sample = sampler or (lambda: cost.tree_private_mb(os.getpid()))
    last, sampled_at, paused = 0.0, None, False
    context = multiprocessing.get_context("spawn")
    try:
        with ProcessPoolExecutor(max_workers=max(1, jobs), mp_context=context) as pool:
            queue = iter(todo)
            upcoming = next(queue, None)
            running = set()
            while True:
                while upcoming is not None and len(running) < (allowed if guard else allowed * 4):
                    if guard and running:
                        now = time.monotonic()
                        if sampled_at is None or now - sampled_at >= guard_sample_s:
                            last, sampled_at = sample(), now
                        if last > max_private_mb:
                            if not paused:
                                paused, allowed = True, max(1, allowed - 1)
                                result.memory_stops.append((last, allowed))
                                log.warning("MEMORY-GUARD private %.0f MiB > %.0f MiB: no new file "
                                            "until it falls; jobs now %d", last, max_private_mb, allowed)
                            break
                        paused = False
                    running.add(pool.submit(_blame_one, adapter, repo, rev, upcoming))
                    upcoming = next(queue, None)
                if not running:
                    break
                done, running = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    path, units, fallback, seconds = future.result()
                    if fallback:
                        log.warning("PLAIN-BLAME %s %s", path, fallback)
                        result.fallbacks.append((path, fallback))
                    lines = sum(u.count for u in units)
                    result.rows += len(units)
                    result.lines += lines
                    result.file_stats.append((path, lines, seconds))
                    writer.add(units)
    finally:
        result.parts = writer.close()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kota.stages.blame")
    parser.add_argument("repo", type=Path)
    parser.add_argument("rev")
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--preset", choices=sorted(PRESETS), default="c100")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--memory-limit", default="1GB")
    parser.add_argument("--max-private-mb", type=float, default=1536,
                        help="above this private memory (MiB) of the process tree, start no new "
                             "file and run one job fewer")
    parser.add_argument("--cost-dir", type=Path, help="default: <out_dir>/../cost")
    parser.add_argument("--write-commit-graph", action="store_true",
                        help=f"write a commit-graph first; only for a repository under {KOTA_WORK}")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    adapter = PRESETS[args.preset]
    settings = {**adapter.settings(), "jobs": args.jobs, "memory_limit": args.memory_limit,
                "max_private_mb": args.max_private_mb}
    cost_dir = args.cost_dir or args.out_dir.parent / "cost"
    try:
        with cost.measure(cost_dir, args.rev, f"lines.{args.preset}", settings, out_dir=args.out_dir):
            result = run_blame(adapter, args.repo, args.rev, args.out_dir, jobs=args.jobs,
                               memory_limit=args.memory_limit, commit_graph=args.write_commit_graph,
                               max_private_mb=args.max_private_mb)
    except RefusedRepo as error:
        print(f"kota: {error}", file=sys.stderr)
        return 2
    print(f"{result.files} files, {result.lines} lines, {result.rows} rows, "
          f"{len(result.fallbacks)} fallbacks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
