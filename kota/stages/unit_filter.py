"""Measure a published run again on the files of some types only, without touching ``tables/``.

    python -m kota.stages.unit_filter v7.3 --filter code

First writes ``tables/filetypes.parquet`` (release, path, filetype; ``kota.filetypes``) for every
path of ``tables/files.parquet``. Then, for each attribution (default ``cregit-tokens``,
``git-blame-lines-c100``, ``history-token-lineages`` and ``history-commits``) and affiliation of
the run config, the measure stage runs with the
unit filter on every published rule (the run config's, as ``tables/`` has them) and on every
rule of ``tables/extra/`` (``kota.stages.extra_rule.build_adapter``), and writes under
``runs/<tag>/measure-extra/unit-filter-<filter>/<attribution>/<identity>/<affiliation>/``.
The parts are merged into ``tables/extra/`` with the other extra rows (``extra_rule.merge``);
there every row has a ``unit_filter`` column, ``all`` for the rows measured on every file.
The type of a path comes from its name only (``kota.filetypes``), so a path of a history
attribution that does not exist at the tag has a type too. Its subsystems come from its nearest
folder, as in the main tables (``Runner.history_subsystems``).
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import duckdb

from kota.filetypes import filetype, unit_filter
from kota.sources.token_history import HISTORY_ATTRIBUTIONS

ATTRIBUTIONS = ("cregit-tokens", "git-blame-lines-c100", *HISTORY_ATTRIBUTIONS)


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def write_filetypes(run_dir: Path, release: str, memory_limit: str) -> Path:
    """``tables/filetypes.parquet``: the type of every path of ``tables/files.parquet``."""
    tables = run_dir / "tables"
    out = tables / "filetypes.parquet"
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        paths = [r[0] for r in con.execute(
            f"SELECT DISTINCT path FROM read_parquet({_lit(tables / 'files.parquet')}) ORDER BY 1").fetchall()]
        con.execute("CREATE TEMP TABLE kota_ft AS SELECT ?::VARCHAR AS release, unnest(?::VARCHAR[]) AS path, "
                    "unnest(?::VARCHAR[]) AS filetype", [release, paths, [filetype(p) for p in paths]])
        tmp = tables / ".filetypes.parquet.tmp"
        con.execute(f"COPY kota_ft TO {_lit(tmp)} (FORMAT parquet, COMPRESSION zstd)")
        os.replace(tmp, out)
    finally:
        con.close()
    return out


def extra_rules(run_dir: Path, memory_limit: str) -> list[str]:
    path = run_dir / "tables" / "extra" / "metrics.parquet"
    if not path.exists():
        return []
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        return [r[0] for r in con.execute(
            f"SELECT DISTINCT subsystem_rule FROM read_parquet({_lit(path)}) ORDER BY 1").fetchall()]
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    from kota import cost
    from kota.runner import Runner, load_config
    from kota.stages.extra_rule import build_adapter, merge
    from kota.stages.measure import measure

    ap = argparse.ArgumentParser(prog="python -m kota.stages.unit_filter", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag")
    ap.add_argument("--filter", default="code")
    ap.add_argument("--attribution", action="append", dest="attributions")
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--memory-limit", default="1500MB")
    ap.add_argument("--min-available-gb", type=float, default=6.0)
    ap.add_argument("--merge-only", action="store_true")
    args = ap.parse_args(argv)
    uf = unit_filter(args.filter)
    if uf is None:
        ap.error("the 'all' rows are the published ones; name a filter such as 'code'")

    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    print(json.dumps({"filetypes": str(write_filetypes(runner.dir, args.tag, args.memory_limit))}), flush=True)
    name = f"unit-filter-{args.filter}"
    if not args.merge_only:
        identity_name = config["identities"][0] if isinstance(config.get("identities"), list) else "cregit-unify"
        published = runner._subsystems_for(identity_name)
        names = {a.name for a in published}
        extra = [build_adapter(r, runner.dir, args.memory_limit)
                 for r in extra_rules(runner.dir, args.memory_limit) if r not in names]
        adapters = published + extra
        print(json.dumps({"rules": [a.name for a in adapters]}), flush=True)
        identity = None
        for attr in args.attributions or list(ATTRIBUTIONS):
            for aff in args.affiliations or list(config["affiliations"]):
                while (avail := runner.system.mem_available_gb()) < args.min_available_gb:
                    print(f"MemAvailable {avail:.1f} GB < {args.min_available_gb} GB, waiting 300 s", flush=True)
                    time.sleep(300)
                identity = identity or runner._identity(identity_name)
                out = runner.dir / "measure-extra" / name / attr / identity_name / aff
                settings = {"memory_limit": args.memory_limit, "tie_break": config["tie_break"],
                            "unit_filter": args.filter, "rules": [a.name for a in adapters]}
                with cost.measure(runner.dir / "measure-extra" / "cost", args.tag,
                                  f"measure.{name}.{attr}.{identity_name}.{aff}", settings, out_dir=out) as row:
                    measure(runner._units_path(attr), release=args.tag, attribution=attr,
                            subsystems=runner.history_subsystems(attr, adapters),
                            identity=identity, affiliation=runner._affiliation(aff), out_dir=out,
                            memory_limit=args.memory_limit, tie_break=config["tie_break"], unit_filter=uf)
                print(json.dumps({"step": f"{attr}.{aff}", "wall_s": row.get("wall_s"), "out": str(out)}), flush=True)
    print(json.dumps({"merged": merge(runner.dir, name, args.memory_limit)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
