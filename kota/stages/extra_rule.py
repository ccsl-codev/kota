"""Measure one more subsystem rule for a published run, without touching ``tables/``.

    python -m kota.stages.extra_rule v7.3 --rule adaptive-dir-50k-2m

The run's published tables keep their rows. For each attribution, identity and affiliation of
the run config, the measure stage runs with this one rule and writes under
``runs/<tag>/measure-extra/<rule>/<attribution>/<identity>/<affiliation>/``; the parts are then
merged into ``runs/<tag>/tables/extra/{holders,metrics,files}.parquet`` (``union_by_name``),
with the rows of other extra rules kept. Every merged row has a ``unit_filter`` column: ``all``
unless the part was measured with a unit filter (``kota.stages.unit_filter``). When a part has a
date window (``kota.stages.date_window``), every merged row also has a ``date_window`` column:
``all`` (the whole history) unless the part was measured in a window.

``adaptive-dir-*`` rules need the size of each file: they take the ``cregit-tokens`` units of
``tables/files.parquet``, so the folders are the same for every attribution, and MAINTAINERS
comes from ``tables/sections.parquet`` (as in ``kota.adapters.adaptive_report``).
``patchflow-tree-*`` rules read ``patchflow-tree/file_trees.parquet``
(``python -m kota.stages.patchflow_tree``). For a history attribution
(``kota.sources.token_history.HISTORY_ATTRIBUTIONS``) a path that does not exist at the tag takes
the subsystems of its nearest folder, as in the main tables (``Runner.history_subsystems``).
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import duckdb

TABLES = ("holders", "metrics", "files")
ALL_UNITS = "all"
SIZE_ATTRIBUTION = "cregit-tokens"


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def build_adapter(rule: str, run_dir: Path, memory_limit: str):
    from kota.adapters.adaptive_report import load
    from kota.adapters.subsystem import make_subsystem_adapter

    if rule.startswith("adaptive-dir"):
        sizes, universe, text, _ = load(run_dir / "tables", SIZE_ATTRIBUTION, memory_limit)
        return make_subsystem_adapter(rule, sizes=sizes, text=text or None, files=universe)
    if rule.startswith("patchflow-tree"):
        return make_subsystem_adapter(rule, path=run_dir / "patchflow-tree" / "file_trees.parquet")
    return make_subsystem_adapter(rule)


def merge(run_dir: Path, rule: str, memory_limit: str) -> dict:
    """Merge every ``measure-extra/*`` part into ``tables/extra/``; return the row counts."""
    root = run_dir / "measure-extra"
    out = run_dir / "tables" / "extra"
    out.mkdir(parents=True, exist_ok=True)
    counts = {}
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        con.execute(f"SET temp_directory={_lit(out / '.duckdb-tmp')}")
        for t in TABLES:
            parts = sorted(root.glob(f"*/*/*/*/{t}.parquet"))
            if not parts:
                continue
            tmp = out / f".{t}.parquet.tmp"
            src = f"read_parquet([{', '.join(_lit(p) for p in parts)}], union_by_name = true)"
            cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()]
            repl = [f"coalesce({c}, {_lit(ALL_UNITS)}) AS {c}" for c in ("unit_filter", "date_window") if c in cols]
            sel = ("*" + (f" REPLACE ({', '.join(repl)})" if repl else "")
                   + ("" if "unit_filter" in cols else f", {_lit(ALL_UNITS)} AS unit_filter"))
            con.execute(f"COPY (SELECT {sel} FROM {src}) TO {_lit(tmp)} (FORMAT parquet, COMPRESSION zstd)")
            os.replace(tmp, out / f"{t}.parquet")
            counts[t] = con.execute(f"SELECT count(*) FROM read_parquet({_lit(out / f'{t}.parquet')})").fetchone()[0]
    finally:
        con.close()
    return counts


def main(argv: list[str] | None = None) -> int:
    from kota import cost
    from kota.runner import Runner, load_config
    from kota.stages.measure import measure

    ap = argparse.ArgumentParser(prog="python -m kota.stages.extra_rule", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag")
    ap.add_argument("--rule", required=True)
    ap.add_argument("--attribution", action="append", dest="attributions")
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--memory-limit", default="2GB")
    ap.add_argument("--min-available-gb", type=float, default=6.0)
    ap.add_argument("--merge-only", action="store_true")
    args = ap.parse_args(argv)

    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    if not args.merge_only:
        adapter = build_adapter(args.rule, runner.dir, args.memory_limit)
        identity_name = config["identities"][0] if isinstance(config.get("identities"), list) else "cregit-unify"
        identity = None
        for attr in args.attributions or list(config["attributions"]):
            for aff in args.affiliations or list(config["affiliations"]):
                while (avail := runner.system.mem_available_gb()) < args.min_available_gb:
                    print(f"MemAvailable {avail:.1f} GB < {args.min_available_gb} GB, waiting 300 s", flush=True)
                    time.sleep(300)
                identity = identity or runner._identity(identity_name)
                out = runner.dir / "measure-extra" / args.rule / attr / identity_name / aff
                settings = {"memory_limit": args.memory_limit, "tie_break": config["tie_break"],
                            "rule": args.rule}
                with cost.measure(runner.dir / "measure-extra" / "cost", args.tag,
                                  f"measure.{args.rule}.{attr}.{identity_name}.{aff}", settings,
                                  out_dir=out) as row:
                    measure(runner._units_path(attr), release=args.tag, attribution=attr,
                            subsystems=runner.history_subsystems(attr, [adapter]), identity=identity,
                            affiliation=runner._affiliation(aff), out_dir=out,
                            memory_limit=args.memory_limit, tie_break=config["tie_break"])
                print(json.dumps({"step": f"{attr}.{aff}", "wall_s": row.get("wall_s"),
                                  "out": str(out)}), flush=True)
    print(json.dumps({"merged": merge(runner.dir, args.rule, args.memory_limit)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
