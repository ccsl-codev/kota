import argparse
import subprocess
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kota")
    parser.add_argument("--version", action="store_true")
    commands = parser.add_subparsers(dest="command")
    key = commands.add_parser("pseudonym-key", help="manage the secret key of the person pseudonyms")
    key.add_argument("action", choices=["init"])
    key.add_argument("--path", help="key file (default ~/.config/kota/pseudonym.key)")
    run = commands.add_parser("run", help="advance one release: tokens, units, blame, measure, publish")
    run.add_argument("--tag", required=True)
    run.add_argument("--config", type=Path, help="JSON or TOML file over the default config")
    run.add_argument("--dry-run", action="store_true", help="print the steps and what would run")
    status = commands.add_parser("status", help="print the index of runs")
    queue = commands.add_parser("queue", help="print the releases with no complete run")
    queue.add_argument("--start-next", action="store_true",
                       help="advance the next release if no long job is active and memory allows "
                            "(exit 3 when not started)")
    queue.add_argument("--source", help="repository or URL for git ls-remote (default the mirror)")
    queue.add_argument("--limit", type=int, default=10)
    queue.add_argument("--config", type=Path)
    for p in (run, status, queue):
        p.add_argument("--work-root", type=Path, default=None)
        p.add_argument("--mirror", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.version:
        from kota import __version__

        print(__version__)
        return 0
    if args.command == "pseudonym-key":
        from kota.adapters.identity import PseudonymKeyError, init_key

        try:
            path = init_key(args.path)
        except PseudonymKeyError as error:
            print(f"kota: {error}", file=sys.stderr)
            return 1
        print(f"wrote {path}")
        return 0
    if args.command in ("run", "status", "queue"):
        return _runs(args)
    parser.print_help()
    return 0


def _table(rows: list[dict], columns: list[str]) -> str:
    cells = [[("" if r.get(c) is None else str(r.get(c))) for c in columns] for r in rows]
    widths = [max([len(c)] + [len(row[i]) for row in cells]) for i, c in enumerate(columns)]
    lines = ["  ".join(c.ljust(w) for c, w in zip(columns, widths))]
    lines += ["  ".join(v.ljust(w) for v, w in zip(row, widths)) for row in cells]
    return "\n".join(line.rstrip() for line in lines)


def _runs(args) -> int:
    from kota import releases, runner
    from kota.stages import tokens

    work_root = args.work_root or runner.WORK_ROOT
    mirror = args.mirror or tokens.MIRROR
    if args.command == "status":
        rows = runner.read_index(work_root)
        for r in rows:
            r["hash"] = (r["hash"] or "")[:12]
        print(_table(rows, list(runner.INDEX_COLUMNS)) if rows else "no runs")
        return 0
    try:
        config = runner.load_config(args.config)
    except (runner.RunnerError, tokens.TokenStageError, OSError, ValueError) as error:
        print(f"kota: {error}", file=sys.stderr)
        return 1
    system = runner.System()

    def make(tag: str) -> runner.Runner:
        return runner.Runner(tag, config, work_root=work_root, mirror=mirror, system=system)

    if args.command == "run":
        r = make(args.tag)
        result = r.dry_run() if args.dry_run else r.run()
        if args.dry_run:
            print(_table([{"step": s, "state": st, "detail": d} for s, st, d in result.plan],
                         ["step", "state", "detail"]))
        print(f"{result.tag}: {result.status} at {result.step}"
              + (f" ({result.detail})" if result.detail else ""))
        return 1 if result.status == "failed" and not args.dry_run else 0
    try:
        tags = releases.list_releases(args.source or str(mirror))
    except subprocess.CalledProcessError as error:
        print(f"kota: git ls-remote failed: {error.stderr.strip()}", file=sys.stderr)
        return 1
    if args.start_next:
        code, message = runner.start_next(work_root, tags, make, system)
        print(message)
        return code
    todo = runner.queue(work_root, tags)
    rows = [{"tag": rel.tag, "hash": rel.commit[:12], "status": (row or {}).get("status", "new"),
             "step": (row or {}).get("step", "")} for rel, row in todo[:args.limit]]
    print(f"{len(tags)} releases, {len(tags) - len(todo)} complete, {len(todo)} to run")
    if rows:
        print(_table(rows, ["tag", "hash", "status", "step"]))
    return 0
