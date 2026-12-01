"""Expert-rule sweep of one release: the share rule at each τ and the DOA rule of Avelino 2016.

Writes under ``runs/<tag>/sweep/`` only: ``history/history.parquet`` (the git-log change
history, once), ``measure/<attribution>/<identity>/<affiliation>/`` per affiliation,
``metrics.parquet`` (all of them) and ``kernel.csv`` (subsystem ``(all)``: affiliation,
expert_rule, tau, layer, truck_factor, files), and its own ``cost/``. The units, identity,
affiliation and subsystem adapters are built as ``kota run`` builds them.

The τ list and the rest of ``SWEEP`` can be changed here, with ``--tau``, or with the
``sweep`` table of a KOTA config file (``--config``).

    python scripts/sweep.py v7.3 [--config kota.toml] [--tau 0.05 --tau 0.1 ...]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import duckdb

from kota import cost
from kota.metrics.core import SHARE_RULE
from kota.metrics.doa import DOA_RULE
from kota.runner import Runner, System, load_config
from kota.stages.history import history
from kota.stages.measure import ALL, _lit, measure

SWEEP = {
    "taus": [0.05, 0.10, 0.20, 0.25, 0.30, 0.40, 0.50],
    "doa": True,
    "subsystem_rules": ["maintainers-list", "maintainers-section", "top-dir-2"],
    "affiliations": ["orgdb-4.9", "orgdb-4.9-parent"],
    "attribution": "cregit-tokens",
    "identity": "cregit-unify",
    "tie_break": "units",
    "memory_limit": "2GB",
    "min_available_gb": 4.0,
}


def wait_for_memory(system: System, min_gb: float, step: str) -> None:
    while (avail := system.mem_available_gb()) < min_gb:
        print(f"{step}: MemAvailable {avail:.1f} GB < {min_gb} GB, waiting", file=sys.stderr, flush=True)
        time.sleep(60)


def expert_rules(sweep: dict) -> list[tuple[str, float | None]]:
    rules = [(SHARE_RULE, float(t)) for t in sweep["taus"]]
    return rules + ([(DOA_RULE, None)] if sweep["doa"] else [])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag")
    ap.add_argument("--config")
    ap.add_argument("--tau", type=float, action="append", dest="taus")
    ap.add_argument("--redo-history", action="store_true")
    ap.add_argument("--combine-only", action="store_true",
                    help="rebuild metrics.parquet and kernel.csv from the measure folders")
    args = ap.parse_args(argv)

    config = load_config(args.config)
    sweep = {**SWEEP, **config.get("sweep", {})}
    if args.taus:
        sweep["taus"] = args.taus
    config["subsystem_rules"] = list(sweep["subsystem_rules"])
    config["memory_limit"] = sweep["memory_limit"]
    runner = Runner(args.tag, config)
    out = runner.dir / "sweep"
    out.mkdir(parents=True, exist_ok=True)
    costs = out / "cost"
    rules = expert_rules(sweep)
    mem = sweep["memory_limit"]

    hist = out / "history" / "history.parquet"
    if sweep["doa"] and not args.combine_only and (args.redo_history or not hist.is_file()):
        wait_for_memory(runner.system, sweep["min_available_gb"], "history")
        with cost.measure(costs, args.tag, "sweep.history", {"memory_limit": mem}, out_dir=hist.parent) as row:
            stats = history(runner.mirror, runner.commit, hist, memory_limit=mem,
                            stderr=hist.parent / "git-log.stderr")
        stats.update(wall_s=row["wall_s"], private_mb=row["private_mb"], peak_child_rss_mb=row["peak_rss_mb"])
        (hist.parent / "stats.json").write_text(json.dumps(stats, indent=1) + "\n")
        print("history", json.dumps(stats), flush=True)

    parts = []
    for aff in sweep["affiliations"]:
        mdir = out / "measure" / sweep["attribution"] / sweep["identity"] / aff
        parts.append(str(mdir / "metrics.parquet"))
        if args.combine_only:
            continue
        wait_for_memory(runner.system, sweep["min_available_gb"], f"measure {aff}")
        settings = {"memory_limit": mem, "tie_break": sweep["tie_break"], "expert_rules": rules}
        with cost.measure(costs, args.tag, f"sweep.measure.{aff}", settings, out_dir=mdir) as row:
            measure(runner._units_path(sweep["attribution"]), release=args.tag,
                    attribution=sweep["attribution"], subsystems=runner._subsystems(),
                    identity=runner._identity(sweep["identity"]),
                    affiliation=runner._affiliation(aff), out_dir=mdir, memory_limit=mem,
                    tie_break=sweep["tie_break"], files=False, expert_rules=rules,
                    history=hist if sweep["doa"] else None)
        print(f"measure {aff}: {row['wall_s']:.0f} s, {row['private_mb']:.0f} MB private", flush=True)

    with duckdb.connect() as con:
        con.execute(f"SET memory_limit={_lit(mem)}")
        src = f"read_parquet([{', '.join(map(_lit, parts))}], union_by_name = true)"
        tmp = out / ".metrics.parquet.tmp"
        con.execute(f"COPY (SELECT * FROM {src}) TO {_lit(tmp)} (FORMAT parquet)")
        os.replace(tmp, out / "metrics.parquet")
        spread = con.execute(f"""
            SELECT count(*) FROM (SELECT affiliation, expert_rule, tau, layer FROM {src}
            WHERE subsystem = {_lit(ALL)} GROUP BY ALL HAVING count(DISTINCT truck_factor) > 1)""").fetchone()[0]
        if spread:
            raise SystemExit(f"{spread} kernel-wide rows differ between subsystem rules")
        con.execute(f"""
            COPY (SELECT affiliation, expert_rule, tau, layer, any_value(truck_factor) AS truck_factor,
                         any_value(files) AS files
                  FROM {src} WHERE subsystem = {_lit(ALL)} GROUP BY ALL
                  ORDER BY affiliation, expert_rule DESC, tau, layer DESC)
            TO {_lit(out / 'kernel.csv')} (HEADER, DELIMITER ',')""")
    print(out / "metrics.parquet")
    print(out / "kernel.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
