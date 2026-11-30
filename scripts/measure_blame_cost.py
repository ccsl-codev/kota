"""Measure git-blame-lines on a seeded sample of files at a release; estimate the kernel-wide cost.

Each preset runs in its own process, so the ``ru_maxrss`` of one does not leak into the other.
The estimate is (sample seconds / sample lines) x (lines of the preset's files at the release).
Unit Parquet (it holds author names) stays under --out and is deleted at the end.
Output: ``<out>/cost/*.parquet`` and ``<out>/summary.json``, with no names or e-mails.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from kota.adapters.attribution import PRESETS, git_dir, pilone_keeps, preset
from kota.cost import measure, read_cost

DEFAULT_REPO = Path.home() / "Projects/cregit-workspace/corpus-files/torvalds__linux/torvalds__linux-original.git"
ORDER = ("c100", "plain")


def regular_blobs(repo: Path, rev: str) -> dict[str, str]:
    done = subprocess.run(["git", "--git-dir", git_dir(str(repo)), "ls-tree", "-r", "-z", "--full-tree", rev],
                          capture_output=True, check=True)
    blobs = {}
    for entry in done.stdout.split(b"\0"):
        if entry:
            meta, _, path = entry.partition(b"\t")
            mode, _, oid = meta.split(b" ")
            if mode in (b"100644", b"100755"):
                blobs[path.decode("utf-8", "surrogateescape")] = oid.decode()
    return blobs


def line_counts(repo: Path, blobs: dict[str, str]) -> dict[str, int]:
    """Lines as git blame counts them: one per newline, plus an unterminated last line."""
    oids = sorted(set(blobs.values()))
    proc = subprocess.Popen(["git", "--git-dir", git_dir(str(repo)), "cat-file", "--batch", "--buffer"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def feed() -> None:
        for oid in oids:
            proc.stdin.write(oid.encode() + b"\n")
        proc.stdin.close()

    feeder = threading.Thread(target=feed)
    feeder.start()
    lines = {}
    for _ in oids:
        oid, _, size = proc.stdout.readline().split()
        data = proc.stdout.read(int(size))
        proc.stdout.read(1)
        lines[oid.decode()] = data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)
    feeder.join()
    if proc.wait() != 0:
        raise RuntimeError("git cat-file failed")
    return {path: lines[oid] for path, oid in blobs.items()}


def layout(repo: Path) -> dict:
    gitdir = Path(git_dir(str(repo)))
    version = subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip()
    bare = subprocess.run(["git", "-C", str(repo), "rev-parse", "--is-bare-repository"],
                          capture_output=True, text=True).stdout.strip()
    return {
        "bare": bare == "true",
        "packs": len(list((gitdir / "objects" / "pack").glob("*.pack"))),
        "commit_graph": (gitdir / "objects" / "info" / "commit-graph").exists()
        or (gitdir / "objects" / "info" / "commit-graphs").exists(),
        "git": version,
    }


def tree_anon_mb(root: int) -> float:
    """Sum of RssAnon over ``root`` and its descendants: private memory, without pack mmap."""
    children: dict[int, list[int]] = {}
    anon: dict[int, int] = {}
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            with open(f"/proc/{entry.name}/status") as handle:
                fields = dict(line.split(":", 1) for line in handle if ":" in line)
        except OSError:
            continue
        pid = int(entry.name)
        children.setdefault(int(fields["PPid"]), []).append(pid)
        anon[pid] = int(fields.get("RssAnon", "0 kB").split()[0])
    total, stack = 0, [root]
    while stack:
        pid = stack.pop()
        total += anon.get(pid, 0)
        stack.extend(children.get(pid, []))
    return total / 1024


def run_sampled(command: list[str]) -> float:
    proc = subprocess.Popen(command)
    peak = 0.0
    while proc.poll() is None:
        peak = max(peak, tree_anon_mb(proc.pid))
        time.sleep(0.5)
    if proc.returncode != 0:
        raise subprocess.CalledProcessError(proc.returncode, command)
    return peak


def worker(args) -> int:
    from kota.stages.blame import run_blame

    adapter = preset(args.worker, time_limit=args.time_limit)
    paths = json.loads(Path(args.paths_file).read_text())
    out = Path(args.out) / f"lines-{args.worker}"
    settings = {**adapter.settings(), "jobs": args.jobs, "memory_limit": args.memory_limit,
                "sample_files": len(paths), "seed": args.seed, "rev": args.rev, "repo": layout(args.repo)}
    with measure(Path(args.out) / "cost", args.rev, f"lines-sample-{args.worker}", settings, out_dir=out):
        result = run_blame(adapter, args.repo, args.rev, out, jobs=args.jobs,
                           memory_limit=args.memory_limit, threads=1, paths=paths)
    stats = {"rows": result.rows, "lines": result.lines, "files": result.files,
             "fallbacks": result.fallbacks, "file_stats": result.file_stats}
    (Path(args.out) / f"stats-{args.worker}.json").write_text(json.dumps(stats))
    return 0


def interval(file_stats: list, reps: int = 2000, seed: int = 7) -> tuple[float, float]:
    """95% bootstrap interval over files of (busy seconds / line), relative to the point value."""
    rng = random.Random(seed)
    point = sum(s for _, _, s in file_stats) / max(1, sum(n for _, n, _ in file_stats))
    ratios = []
    for _ in range(reps):
        draw = [file_stats[rng.randrange(len(file_stats))] for _ in file_stats]
        ratios.append(sum(s for _, _, s in draw) / max(1, sum(n for _, n, _ in draw)))
    ratios.sort()
    return ratios[int(0.025 * reps)] / point, ratios[int(0.975 * reps) - 1] / point


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO)
    parser.add_argument("--rev", default="v6.18")
    parser.add_argument("--files", type=int, default=300)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--memory-limit", default="512MB")
    parser.add_argument("--time-limit", type=float, default=3600)
    parser.add_argument("--out", type=Path, default=Path("/tmp/kota-blame-cost"))
    parser.add_argument("--worker", choices=ORDER, help=argparse.SUPPRESS)
    parser.add_argument("--paths-file", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker:
        return worker(args)

    args.out.mkdir(parents=True, exist_ok=True)
    blobs = regular_blobs(args.repo, args.rev)
    lines = line_counts(args.repo, blobs)
    sets = {name: sorted(p for p in blobs if name == "c100" or pilone_keeps(p)) for name in ORDER}
    population = sorted(set(sets["c100"]) & set(sets["plain"]))
    sample = sorted(random.Random(args.seed).sample(population, args.files))
    paths_file = args.out / "sample-paths.json"
    paths_file.write_text(json.dumps(sample))

    anon_peak = {}
    for name in ORDER:
        anon_peak[name] = run_sampled([sys.executable, __file__, "--worker", name, "--paths-file", str(paths_file),
                        "--repo", str(args.repo), "--rev", args.rev, "--jobs", str(args.jobs),
                        "--seed", str(args.seed), "--memory-limit", args.memory_limit,
                        "--time-limit", str(args.time_limit), "--out", str(args.out)])

    costs = {row["step"].removeprefix("lines-sample-"): row for row in read_cost(args.out / "cost")
             if row["release"] == args.rev}
    sample_lines = sum(lines[p] for p in sample)
    summary = {"rev": args.rev, "sample_files": len(sample), "seed": args.seed, "jobs": args.jobs,
               "sample_lines_cat_file": sample_lines, "repo": layout(args.repo),
               "largest_file_lines_in_tree": max(lines.values()),
               "largest_file_lines_in_sample": max(lines[p] for p in sample), "presets": {}}
    for name in ORDER:
        stats = json.loads((args.out / f"stats-{name}.json").read_text())
        cost = costs[name]
        total = sum(lines[p] for p in sets[name])
        scale = total / stats["lines"]
        low, high = interval([tuple(s) for s in stats["file_stats"]])
        wall_h = cost["wall_s"] * scale / 3600
        cpu_h = cost["cpu_s"] * scale / 3600
        summary["presets"][PRESETS[name].name] = {
            "files_at_rev": len(sets[name]),
            "lines_at_rev": total,
            "sample": {k: cost[k] for k in ("wall_s", "cpu_s", "peak_rss_mb", "disk_mb")}
            | {"anon_peak_mb_tree": anon_peak[name], "lines": stats["lines"], "rows": stats["rows"],
               "fallbacks": stats["fallbacks"]},
            "estimate": {
                "wall_h_at_jobs": wall_h,
                "wall_h_interval": [wall_h * low, wall_h * high],
                "cpu_h": cpu_h,
                "cpu_h_interval": [cpu_h * low, cpu_h * high],
                "disk_mb": cost["disk_mb"] * scale,
                "peak_rss_mb_sample_only": cost["peak_rss_mb"],
            },
        }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2))
    for name in ORDER:
        shutil.rmtree(args.out / f"lines-{name}", ignore_errors=True)
        (args.out / f"stats-{name}.json").unlink(missing_ok=True)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
