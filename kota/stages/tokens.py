"""Step 2, tokens: one cregit-token-pipeline (ctp) run of the kernel at one release tag.

ctp cannot pin a revision: its manifest has five fixed fields and no commit. cregit tokenizes
every ref of the cloned repository and blames the working clone's checkout, which is the
default branch of the bare clone. So KOTA pins from outside ctp:

- a **pin** repository, ``<work>/pins/<tag>.git``: bare, no objects of its own (alternates to
  the KOTA mirror), one ref ``refs/heads/master`` at the tag's commit, ``HEAD`` on it. The
  manifest URL is the pin, so a clone gives the release and nothing else.
- a **ctp snapshot**, ``<run>/ctp``: ``git archive`` of the ctp repository at one commit, with
  its own ``pipeline.cfg``. ctp reads its config and writes ``metrics.tsv``,
  ``resources.tsv`` and ``state/`` beside its own file, so each run keeps its ledgers next to
  its output and the shared ctp checkout is never touched.

**Cache reuse** (``seed``). blobExec resumes from an existing ``cregit.git`` and blob map:
commits in ``commit_map`` are skipped and blobs in ``blob_map`` are not tokenized again. The
seed is the work directory of an earlier run (for the first release, the ICSME paper run).
It is never written: its ``cregit.git`` objects and its blob map are copied with
``cp --reflink=always``, which on XFS shares the data blocks (no disk) but gives new inodes,
so nothing this run does can reach the seed's files. The run then starts at step 2.
blobExec refuses a blob map whose ``command`` or ``mask`` differ from this run's, so
:func:`check_blobmap_meta` checks both on the copy before launch.
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

HOME = Path.home()
WORK_ROOT = HOME / "Projects" / "kota-work"
MIRROR = WORK_ROOT / "linux.git"
CTP_REPO = HOME / "Projects" / "cregit-token-pipeline"
# cregit at 759f8be, the commit of the ICSME paper run, with the paper's srcml2token and
# rust_tokenizer binaries: its tokenizer identity equals the one in the paper's blob map.
CREGIT_DIR = WORK_ROOT / "cregit-759f8be"
PAPER_WORK = HOME / "Projects" / "cregit-workspace" / "corpus-files" / "torvalds__linux"
CSTART = HOME / ".local" / "bin" / "cstart"
UPSTREAM_URL = "https://github.com/torvalds/linux"
NAME = "torvalds__linux"
MASK = r"(?i)\.(c|c\+\+|cc|cp|cpp|cxx|h|h\+\+|hh|hpp|hxx|java|rs|tcc)$"
PIN_BRANCH = "refs/heads/master"
TOKENIZER = Path("tokenizeByBlobId") / "tokenBySha.pl"

# vX.Y from v3.0 on; v2.6.N before. No -rc, no v2.6.11-tree.
RELEASE_TAG = re.compile(r"^v(?:[3-9]|[1-9]\d+)\.\d+$|^v2\.6\.\d+$")

# Part B of PILONE-MEIRELLES-METHOD.md: step 10 settles at about 1.4 x --memory-limit
# (ctp's SETTLE_RATIO), and token blame peaked at 11.4 GB with 8 jobs, 5.1 GB with 4.
SETTLE_RATIO = 1.4
BLAME_GB_PER_JOB = 1.4


class TokenStageError(RuntimeError):
    pass


@dataclass(frozen=True)
class TokenSettings:
    blame_jobs: int = 6
    memory_limit: str = "6GB"
    duckdb_threads: int = 4
    retries: int = 0
    firm_map: bool = True
    # None: "none" on a step-2 run (only the new objects are loose; a full repack of the
    # kernel's cregit.git failed in Part B), the runner's default ("plain") on a cold run.
    gc: str | None = None

    def expected_peak_gb(self) -> float:
        """Larger of the step-10 settle (1.4 x limit, plus 1 GB of process base) and blame."""
        return round(max(SETTLE_RATIO * size_gb(self.memory_limit) + 1.0,
                         BLAME_GB_PER_JOB * self.blame_jobs), 1)


@dataclass
class TokenPlan:
    tag: str
    commit: str
    name: str
    url: str
    mask: str
    run_dir: str
    ctp_dir: str
    out_dir: str
    work_dir: str
    manifest: str
    sidecar: str
    pin: str
    from_step: int
    seed: str | None
    ctp_commit: str
    cregit_dir: str
    cregit_commit: str
    settings: dict
    expected_peak_gb: float
    command: list[str] = field(default_factory=list)

    def shell(self) -> str:
        return shlex.join(self.command)


def size_gb(text: str) -> float:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(KB|MB|GB|TB|KiB|MiB|GiB|TiB)\s*", text, re.I)
    if not m:
        raise TokenStageError(f"cannot read {text!r} as a memory size, for example 6GB")
    scale = {"kb": 1e-6, "mb": 1e-3, "gb": 1.0, "tb": 1e3,
             "kib": 2**10 / 1e9, "mib": 2**20 / 1e9, "gib": 2**30 / 1e9, "tib": 2**40 / 1e9}
    return float(m.group(1)) * scale[m.group(2).lower()]


def is_release_tag(tag: str) -> bool:
    return bool(RELEASE_TAG.match(tag))


def _git(*args: str, cwd: Path | None = None) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return out.stdout.strip()


def resolve_commit(mirror: Path, tag: str) -> str:
    try:
        return _git("--git-dir", str(mirror), "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
    except subprocess.CalledProcessError as exc:
        raise TokenStageError(f"{tag} is not a tag of {mirror}: {exc.stderr.strip()}") from exc


def make_pin(mirror: Path, pin: Path, commit: str) -> Path:
    """A bare repository with no objects of its own and one branch, master, at ``commit``."""
    objects = (Path(mirror) / "objects").resolve()
    if pin.exists():
        have = _git("--git-dir", str(pin), "rev-parse", "--verify", PIN_BRANCH)
        if have != commit:
            raise TokenStageError(f"{pin} pins {have}, not {commit}")
        return pin
    pin.parent.mkdir(parents=True, exist_ok=True)
    _git("init", "--bare", "--quiet", str(pin))
    (pin / "objects" / "info" / "alternates").write_text(f"{objects}\n")
    _git("--git-dir", str(pin), "update-ref", PIN_BRANCH, commit)
    _git("--git-dir", str(pin), "symbolic-ref", "HEAD", PIN_BRANCH)
    return pin


def snapshot_ctp(ctp_repo: Path, ctp_dir: Path, rev: str = "HEAD") -> str:
    """Extract ctp at ``rev`` into ``ctp_dir``. Return the commit. Keep an existing snapshot."""
    commit = _git("-C", str(ctp_repo), "rev-parse", "--verify", f"{rev}^{{commit}}")
    stamp = ctp_dir / ".ctp-commit"
    if stamp.exists():
        return stamp.read_text().strip()
    ctp_dir.mkdir(parents=True, exist_ok=True)
    archive = subprocess.Popen(["git", "-C", str(ctp_repo), "archive", "--format=tar", commit],
                               stdout=subprocess.PIPE)
    subprocess.run(["tar", "-x", "-C", str(ctp_dir)], stdin=archive.stdout, check=True)
    archive.stdout.close()
    if archive.wait() != 0:
        raise TokenStageError(f"git archive of {ctp_repo} at {commit} failed")
    stamp.write_text(commit + "\n")
    return commit


def write_pipeline_cfg(ctp_dir: Path, cregit_dir: Path, out_dir: Path) -> Path:
    path = ctp_dir / "pipeline.cfg"
    path.write_text("# Written by kota.stages.tokens for this run only.\n[paths]\n"
                    f"cregit_dir = {cregit_dir}\noutput_dir = {out_dir}\n")
    return path


def write_manifest(path: Path, name: str, url: str, mask: str, size_class: str = "L") -> Path:
    path.write_text("# name\turl\tcategory\tfile_filter\tsize_class\n"
                    f"{name}\t{url}\tkota-release\t{mask}\t{size_class}\n")
    return path


def read_meta_fields(validate_schema: Path) -> tuple[str, ...]:
    """META_FIELDS of ctp's validate_schema.py, read without importing it."""
    tree = ast.parse(Path(validate_schema).read_text())
    for node in tree.body:
        targets = [node.target] if isinstance(node, ast.AnnAssign) else getattr(node, "targets", [])
        if any(isinstance(t, ast.Name) and t.id == "META_FIELDS" for t in targets):
            return tuple(ast.literal_eval(node.value))
    raise TokenStageError(f"no META_FIELDS in {validate_schema}")


def write_sidecar(path: Path, name: str, fields: tuple[str, ...], values: dict) -> Path:
    unknown = set(values) - set(fields)
    if unknown:
        raise TokenStageError(f"not sidecar fields: {sorted(unknown)}")
    path.write_text(json.dumps({name: {f: str(values.get(f, "")) for f in fields}}, indent=1) + "\n")
    return path


def reflink_copy(src: Path, dst: Path, mode: str = "always") -> None:
    """Copy to new inodes. ``always`` shares the data blocks (XFS, Btrfs) and fails elsewhere
    rather than make a full copy in silence; ``auto`` falls back to a full copy."""
    if mode not in ("always", "auto"):
        raise TokenStageError(f"reflink mode is always or auto, not {mode!r}")
    out = subprocess.run(["cp", "-a", f"--reflink={mode}", str(src), str(dst)],
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise TokenStageError(f"copy {src} -> {dst} (--reflink={mode}) failed: {out.stderr.strip()}")


def _same_bytes(a: str, b: str) -> bool:
    try:
        return Path(a).read_bytes() == Path(b).read_bytes()
    except OSError:
        return False


def check_blobmap_meta(db: Path, command: str, mask: str) -> dict:
    """Check a blob map COPY against this run's ``command`` and ``mask``, the two meta keys
    blobExec refuses a resume over. A ``command`` at another path is rewritten in the copy only
    when the script there has the same bytes as this run's; blobExec still checks the
    tokenizer identity of every extension itself."""
    con = sqlite3.connect(db)
    try:
        meta = dict(con.execute("SELECT key, value FROM meta"))
        info = {"commit_map_rows": con.execute("SELECT COUNT(*) FROM commit_map").fetchone()[0],
                "mask": meta.get("mask"), "command": meta.get("command")}
        if meta.get("mask") not in (None, mask):
            raise TokenStageError(f"seed blob map mask is {meta['mask']!r}, this run uses "
                                  f"{mask!r}; blobExec would refuse the resume")
        stored = meta.get("command")
        if stored not in (None, command):
            if not _same_bytes(stored, command):
                raise TokenStageError(f"seed blob map command is {stored!r}, which is missing or "
                                      f"differs from this run's {command!r}")
            con.execute("UPDATE meta SET value = ? WHERE key = 'command'", (command,))
            con.commit()
            info.update(command=command, command_rebased_from=stored)
    finally:
        con.close()
    return info


def seed_work_dir(work_dir: Path, pin: Path, seed: Path, name: str, command: str, mask: str,
                  reflink: str = "always") -> dict:
    """Build a step-2 work directory: original.git cloned from the pin, cregit.git and the blob
    map copied from the seed. Reads the seed only. Built beside ``work_dir``, then renamed, so a
    failure leaves no work directory that a later prepare would take for a resume."""
    seed_git, seed_db = seed / f"{name}-cregit.git", seed / f"{name}-blobmap.db"
    for p in (seed_git / "objects", seed_db):
        if not p.exists():
            raise TokenStageError(f"seed has no {p}")
    tmp = work_dir.with_name(work_dir.name + ".seeding")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        db = tmp / f"{name}-blobmap.db"
        reflink_copy(seed_db, db, reflink)
        wal = Path(f"{seed_db}-wal")
        if wal.exists() and wal.stat().st_size > 0:
            reflink_copy(wal, Path(f"{db}-wal"), reflink)
        info = check_blobmap_meta(db, command, mask)
        _git("clone", "--bare", "--quiet", str(pin), str(tmp / f"{name}-original.git"))
        dst = tmp / f"{name}-cregit.git"
        _git("init", "--bare", "--quiet", str(dst))
        _git("--git-dir", str(dst), "symbolic-ref", "HEAD", PIN_BRANCH)
        shutil.rmtree(dst / "objects")
        reflink_copy(seed_git / "objects", dst / "objects", reflink)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    tmp.rename(work_dir)
    return info


def launch_command(ctp_dir: Path, manifest: Path, sidecar: Path, from_step: int,
                   settings: TokenSettings, cstart: Path = CSTART) -> list[str]:
    """cstart starts ``./ctp.py run`` in CTP_DIR with setsid. Later flags override its defaults."""
    cmd = ["env", f"CTP_DIR={ctp_dir}", f"CTP_MANIFEST={manifest}", str(cstart),
           "--jobs", "1", "--retries", str(settings.retries),
           "--blame-jobs", str(settings.blame_jobs),
           "--memory-limit", settings.memory_limit,
           "--duckdb-threads", str(settings.duckdb_threads),
           "--project-meta", str(sidecar)]
    if settings.firm_map:
        cmd += ["--firm-map", str(ctp_dir / "data" / "affiliation.merged.csv"),
                "--firm-canonical", str(ctp_dir / "data" / "firm_canonical.csv")]
    else:
        cmd += ["--allow-empty-provenance"]
    gc = settings.gc or ("none" if from_step > 1 else None)
    if gc:
        cmd += ["--gc", gc]
    if from_step > 1:
        cmd += ["--from-step", str(from_step)]
    return cmd


def prepare(tag: str, *, mirror: Path = MIRROR, work_root: Path = WORK_ROOT,
            ctp_repo: Path = CTP_REPO, cregit_dir: Path = CREGIT_DIR, seed: Path | None = None,
            settings: TokenSettings = TokenSettings(), name: str = NAME, mask: str = MASK,
            cstart: Path = CSTART, release_only: bool = True,
            reflink: str = "always") -> TokenPlan:
    """Write everything one run needs and return the plan with its launch command."""
    if release_only and not is_release_tag(tag):
        raise TokenStageError(f"{tag} is not a vX.Y release tag")
    mirror, work_root = Path(mirror).resolve(), Path(work_root).resolve()
    cregit_dir = Path(cregit_dir).resolve()
    commit = resolve_commit(mirror, tag)
    run_dir = work_root / "runs" / tag / "tokens"
    ctp_dir, out_dir = run_dir / "ctp", run_dir / "out"
    work_dir = out_dir / name
    pin = make_pin(mirror, work_root / "pins" / f"{tag}.git", commit)
    out_dir.mkdir(parents=True, exist_ok=True)
    ctp_commit = snapshot_ctp(Path(ctp_repo), ctp_dir)
    write_pipeline_cfg(ctp_dir, cregit_dir, out_dir)
    manifest = write_manifest(run_dir / "manifest.tsv", name, str(pin), mask)
    sidecar = write_sidecar(run_dir / "sidecar.json", name,
                            read_meta_fields(ctp_dir / "validate_schema.py"),
                            {"clone_url": UPSTREAM_URL, "owner": "torvalds", "repo": "linux",
                             "source": "kota", "manifest_category": "kota-release",
                             "file_mask": mask})
    command_path = str(cregit_dir / TOKENIZER)
    seed_info = None
    if work_dir.exists():
        from_step = 2
    elif seed is not None:
        seed_info = seed_work_dir(work_dir, pin, Path(seed).resolve(), name, command_path, mask,
                                  reflink)
        from_step = 2
    else:
        from_step = 1
    plan = TokenPlan(
        tag=tag, commit=commit, name=name, url=str(pin), mask=mask, run_dir=str(run_dir),
        ctp_dir=str(ctp_dir), out_dir=str(out_dir), work_dir=str(work_dir),
        manifest=str(manifest), sidecar=str(sidecar), pin=str(pin), from_step=from_step,
        seed=str(Path(seed).resolve()) if seed is not None else None, ctp_commit=ctp_commit,
        cregit_dir=str(cregit_dir), cregit_commit=_git("-C", str(cregit_dir), "rev-parse", "HEAD"),
        settings=asdict(settings), expected_peak_gb=settings.expected_peak_gb(),
        command=launch_command(ctp_dir, manifest, sidecar, from_step, settings, cstart))
    if seed_info:
        plan.settings["seed_blobmap"] = seed_info
    (run_dir / "kota-tokens.json").write_text(json.dumps(asdict(plan), indent=1) + "\n")
    (run_dir / "launch.sh").write_text("#!/usr/bin/env bash\nset -euo pipefail\n"
                                       f"exec {plan.shell()}\n")
    for link, target in (("resources.tsv", "ctp/resources.tsv"), ("metrics.tsv", "ctp/metrics.tsv"),
                         ("ctp.log", "ctp/corpus-phase1-sm.log")):
        if not (run_dir / link).is_symlink():
            (run_dir / link).symlink_to(target)
    return plan


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


STEP_HEAD = re.compile(r"^\s*Step (\d+) — (.+?)\s*$")
STEP_DONE = re.compile(r"^\s*✓ completed in (\d+)s\s*$")


def step_times(log: Path) -> list[tuple[int, str, int]]:
    """(number, title, seconds) of each finished cregit step in a pipeline log."""
    out, head = [], None
    for line in Path(log).read_text(errors="replace").splitlines():
        if m := STEP_HEAD.match(line):
            head = (int(m.group(1)), m.group(2))
        elif (m := STEP_DONE.match(line)) and head:
            out.append((*head, int(m.group(1))))
            head = None
    return out


def _window(samples: list[dict], start: float, end: float, ncpu: int) -> tuple[float, float]:
    """Peak tree RSS (MiB) and CPU seconds of the samples with elapsed in [start, end).
    CPU is machine-wide (/proc/stat), so it is an upper bound for the run's own CPU."""
    peak, cpu, prev = 0.0, 0.0, None
    for s in samples:
        t = float(s["elapsed_s"])
        if prev is not None and start <= t < end:
            peak = max(peak, float(s["tree_rss_mb"]))
            cpu += float(s["cpu_pct"]) / 100 * ncpu * (t - prev)
        prev = t
    return peak, cpu


def read_cost(run_dir: Path, release: str, name: str = NAME, ncpu: int | None = None) -> list[dict]:
    """Cost rows of the last pipeline attempt: one ``tokens`` row and one per cregit step.

    Wall time from ``metrics.tsv`` and the step lines of the log; peak memory (process tree
    RSS) and CPU from ``resources.tsv``, cut by the cumulative step times. Same keys as
    ``kota.cost`` rows. Disk is machine-wide free space lost, as in Part B."""
    ctp_dir = Path(run_dir) / "ctp"
    ncpu = ncpu or os.cpu_count() or 1
    attempts = [r for r in _rows(ctp_dir / "metrics.tsv")
                if r["project"] == name and r["phase"] == "pipeline"]
    if not attempts:
        return []
    last = attempts[-1]
    samples = [s for s in _rows(ctp_dir / "resources.tsv")
               if s["project"] == name and s["phase"] == "pipeline"]
    starts = [i for i, s in enumerate(samples) if float(s["elapsed_s"]) == 0]
    samples = samples[starts[-1]:] if starts else samples
    settings = {"rc": int(last["rc"]), "ncpu": ncpu, "cpu": "machine-wide /proc/stat",
                "rss": "process tree, 15 s samples"}

    def row(step: str, wall: float, start: float, end: float) -> dict:
        peak, cpu = _window(samples, start, end, ncpu)
        free = [float(s["disk_free_gb"]) for s in samples if start <= float(s["elapsed_s"]) < end]
        disk = (free[0] - min(free)) * 1024 if free else None
        return {"release": release, "step": step, "settings": json.dumps(settings, sort_keys=True),
                "wall_s": float(wall), "cpu_s": cpu, "peak_rss_mb": peak, "disk_mb": disk}

    rows = [row("tokens", float(last["duration_s"]), 0, float("inf"))]
    log = Path(last["log"])
    t = 0.0
    for num, title, secs in (step_times(log) if log.exists() else []):
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
        rows.append(row(f"tokens.{num:02d}-{slug}", secs, t, t + secs))
        t += secs
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kota.stages.tokens", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="write the run directory and print the launch command")
    p.add_argument("--tag", required=True)
    p.add_argument("--mirror", type=Path, default=MIRROR)
    p.add_argument("--work-root", type=Path, default=WORK_ROOT)
    p.add_argument("--ctp-repo", type=Path, default=CTP_REPO)
    p.add_argument("--cregit-dir", type=Path, default=CREGIT_DIR)
    p.add_argument("--seed", type=Path, default=None,
                   help=f"work directory of an earlier run to reuse, read only (e.g. {PAPER_WORK})")
    p.add_argument("--name", default=NAME)
    p.add_argument("--any-tag", action="store_true", help="allow a tag that is not vX.Y (tests)")
    p.add_argument("--blame-jobs", type=int, default=TokenSettings.blame_jobs)
    p.add_argument("--memory-limit", default=TokenSettings.memory_limit)
    p.add_argument("--duckdb-threads", type=int, default=TokenSettings.duckdb_threads)
    p.add_argument("--retries", type=int, default=TokenSettings.retries)
    p.add_argument("--no-firm-map", action="store_true")
    p.add_argument("--gc", choices=("none", "plain", "aggressive"), default=None,
                   help="pack cregit.git after step 2 (default: none on a step-2 run)")
    p.add_argument("--cstart", type=Path, default=CSTART)
    p.add_argument("--reflink", choices=("always", "auto"), default="always",
                   help="seed copy: always = shared blocks or fail; auto = may copy in full")
    c = sub.add_parser("cost", help="print the cost rows of a finished run as JSON lines")
    c.add_argument("--run-dir", type=Path, required=True)
    c.add_argument("--release", required=True)
    c.add_argument("--name", default=NAME)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "cost":
            for r in read_cost(args.run_dir, args.release, args.name):
                print(json.dumps(r))
            return 0
        settings = TokenSettings(blame_jobs=args.blame_jobs, memory_limit=args.memory_limit,
                                 duckdb_threads=args.duckdb_threads, retries=args.retries,
                                 firm_map=not args.no_firm_map, gc=args.gc)
        size_gb(settings.memory_limit)
        plan = prepare(args.tag, mirror=args.mirror, work_root=args.work_root,
                       ctp_repo=args.ctp_repo, cregit_dir=args.cregit_dir, seed=args.seed,
                       settings=settings, name=args.name, cstart=args.cstart,
                       release_only=not args.any_tag, reflink=args.reflink)
    except TokenStageError as exc:
        print(f"tokens: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"run_dir": plan.run_dir, "launch": str(Path(plan.run_dir) / "launch.sh"),
                      "from_step": plan.from_step, "expected_peak_gb": plan.expected_peak_gb,
                      "command": plan.shell()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
