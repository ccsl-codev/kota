"""Expert-rule sweep of one release: the share rule at each τ and the DOA rule of Avelino 2016.

The default τ list (``TAUS``) is the one of "Recommendation for KOTA" in
``2027.1-knowledge-concentration-mapping-and-maintainance/AUTHORSHIP-THRESHOLDS.md``
(ellians-master), each value with its sources:

- 0.05: Bird et al. 2011; Thongtanunam & Tantithamthavorn 2024; Foucault et al. 2014
  (minor-contributor cut; the KOTA default).
- 0.10: Nagappan et al. 2008 (OIF, more than 10% of the edits); the top of Bird's 2%-10%
  check; the 90% abandonment rule of Rigby et al. 2016 and Nassif & Robillard 2017.
- 0.20: Greiler et al. 2015 ("minimals", below 20%); Koana et al. 2024 (tested 20%).
- 0.50: Greiler et al. 2015 (major, at least 50%); Pony and Elephant Factor (50%);
  Pilone & Meirelles 2026 (major owner, more than 50%); Koana et al. 2024.
- 0.75: Nagappan et al. 2008 (DMO, more than 75% of the edits).

Each expert setting is (rule, τ, fallback) (``EXPERT_SETTINGS``); ``fallback`` is
``fallback_largest`` of ``kota.metrics.core``: a file where no holder reaches τ gets its largest
holder as expert. Author decision of 2026-12-06, "off above 0.20": the fallback is on at τ 0.05,
0.10 and 0.20, for continuity with the published (ICSME) numbers, and off at τ 0.50 and 0.75,
so that those rules mean a real majority (or 75%) holder and a file without one has no expert.
DOA has no fallback (null). Every metrics row has a ``fallback`` column after ``tau``.

DOA (``doa-avelino-2016``): Avelino et al. 2016 (``kota.metrics.doa``). Its authors come from the
file history up to the tag (``sweep/history/history.parquet``, ``kota.stages.history``), so they
do not depend on the attribution; only the set of measured files does.

Each step is one measure of one attribution, unit filter and affiliation, with every subsystem
rule and every expert rule of ``SWEEP``. It writes under ``runs/<tag>/sweep/`` only:

- ``history/history.parquet``: the git-log change history (once per release);
- ``measure/<attribution>/<identity>/<affiliation>/``: all files;
- ``measure-extra/unit-filter-<filter>/<attribution>/<identity>/<affiliation>/``: the files that
  the unit filter keeps (``kota.filetypes.unit_filter``), laid out as ``kota.stages.unit_filter``
  lays out its rows;
- ``metrics.parquet``: every step, with a ``unit_filter`` column (``all`` for all files);
- ``kernel.csv``: subsystem ``(all)`` (unit_filter, attribution, affiliation, expert_rule, tau,
  fallback, layer, truck_factor, files);
- ``cost/``: the time and peak private memory of each step.

A step whose ``done.json`` holds the same settings is not measured again (``--redo`` does).

The history attributions (``kota.sources.token_history.HISTORY_ATTRIBUTIONS``) are refused with
an error: the DOA rule does not apply to them (``kota.stages.measure``).
``adaptive-dir-*`` and ``patchflow-tree-*`` rules are built as ``kota.stages.extra_rule``
builds them, the other rules as ``kota run`` does. ``SWEEP`` can be changed here, with
``--attribution`` and ``--unit-filter``, or with the ``sweep`` table of a KOTA config file
(``--config``).

``--tau`` measures again only the expert settings at those τ, in every step that is measured in
full already, and replaces their rows in its ``metrics.parquet``; the other rows are kept. The
rows that were measured before the ``fallback`` column existed get it (true for ``share``, the
only behaviour then; null for DOA). ``done.json`` then holds the full settings.

    python scripts/sweep.py v7.3 [--config kota.toml] [--tau 0.5 --tau 0.75]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

import duckdb

from kota import cost
from kota.filetypes import unit_filter
from kota.metrics.core import SHARE_RULE
from kota.metrics.doa import DOA_RULE
from kota.runner import Runner, System, load_config
from kota.sources.token_history import HISTORY_ATTRIBUTIONS
from kota.stages.extra_rule import build_adapter
from kota.stages.history import history
from kota.stages.measure import ALL, _lit, measure

TAUS = [0.05, 0.10, 0.20, 0.50, 0.75]
FALLBACK_MAX_TAU = 0.20
EXPERT_SETTINGS = [(SHARE_RULE, t, t <= FALLBACK_MAX_TAU) for t in TAUS] + [(DOA_RULE, None, None)]
ALL_UNITS = "all"
EXTRA_PREFIXES = ("adaptive-dir", "patchflow-tree")

SWEEP = {
    "expert_settings": EXPERT_SETTINGS,
    "subsystem_rules": ["maintainers-section", "maintainers-list", "adaptive-dir-50k-2m",
                        "patchflow-tree-top-2y", "patchflow-tree-leaf-2y"],
    "attributions": ["cregit-tokens", "git-blame-lines-c100", "git-blame-lines-plain"],
    "unit_filters": [ALL_UNITS, "code"],
    "affiliations": ["orgdb-4.9", "orgdb-4.9-parent"],
    "identity": "cregit-unify",
    "tie_break": "units",
    "memory_limit": "1500MB",
    "min_available_gb": 5.0,
}


def wait_for_memory(system: System, min_gb: float, step: str) -> None:
    while (avail := system.mem_available_gb()) < min_gb:
        print(f"{step}: MemAvailable {avail:.1f} GB < {min_gb} GB, waiting", file=sys.stderr, flush=True)
        time.sleep(60)


def expert_rules(sweep: dict) -> list[tuple[str, float | None, bool | None]]:
    """The (rule, τ, fallback) settings of ``sweep``; a share setting needs its fallback."""
    rules = []
    for rule, tau, fallback in sweep["expert_settings"]:
        if rule == SHARE_RULE and not isinstance(fallback, bool):
            raise ValueError(f"share at tau {tau} needs fallback true or false, not {fallback!r}")
        rules.append((rule, None if tau is None else float(tau), fallback))
    return rules


def replace_rows(old: Path, new: Path, out: Path, rules: list[tuple], taus: set[float], memory_limit: str) -> None:
    """Write ``out``: the rows of ``old`` at the τ not in ``taus``, then all the rows of ``new``."""
    with duckdb.connect() as con:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet({_lit(old)})").fetchall()]
        src = f"read_parquet({_lit(old)})"
        if "fallback" not in cols:
            at = cols.index("tau") + 1
            fb = f"CASE WHEN expert_rule = {_lit(SHARE_RULE)} THEN true END AS fallback"
            src = f"(SELECT {', '.join(cols[:at] + [fb] + cols[at:])} FROM {src})"
        keep = f"SELECT * FROM {src} WHERE tau IS NULL OR tau NOT IN ({', '.join(repr(float(t)) for t in sorted(taus))})"
        kept = {(r, t, f) for r, t, f in con.execute(f"SELECT DISTINCT expert_rule, tau, fallback FROM ({keep})").fetchall()}
        want = {r for r in rules if r[1] not in taus}
        if kept != want:
            raise SystemExit(f"{old}: kept settings {sorted(kept, key=str)} are not {sorted(want, key=str)}")
        tmp = out.with_name(f".{out.name}.tmp")
        con.execute(f"COPY ({keep} UNION ALL BY NAME SELECT * FROM read_parquet({_lit(new)})) "
                    f"TO {_lit(tmp)} (FORMAT parquet)")
        os.replace(tmp, out)


def step_dir(out: Path, attribution: str, identity: str, affiliation: str, uf: str) -> Path:
    base = out / "measure" if uf == ALL_UNITS else out / "measure-extra" / f"unit-filter-{uf}"
    return base / attribution / identity / affiliation


def combine(out: Path, parts: list[Path], memory_limit: str) -> None:
    """Write ``metrics.parquet`` and ``kernel.csv`` from the step folders."""
    with duckdb.connect() as con:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        raw = f"read_parquet([{', '.join(_lit(p) for p in parts)}], union_by_name = true)"
        cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {raw}").fetchall()}
        sel = (f"* REPLACE (coalesce(unit_filter, {_lit(ALL_UNITS)}) AS unit_filter)" if "unit_filter" in cols
               else f"*, {_lit(ALL_UNITS)} AS unit_filter")
        tmp = out / ".metrics.parquet.tmp"
        con.execute(f"COPY (SELECT {sel} FROM {raw}) TO {_lit(tmp)} (FORMAT parquet, COMPRESSION zstd)")
        os.replace(tmp, out / "metrics.parquet")
        src = f"read_parquet({_lit(out / 'metrics.parquet')})"
        group = "unit_filter, attribution, affiliation, expert_rule, tau, fallback, layer"
        spread = con.execute(f"""
            SELECT count(*) FROM (SELECT {group} FROM {src} WHERE subsystem = {_lit(ALL)}
            GROUP BY ALL HAVING count(DISTINCT truck_factor) > 1)""").fetchone()[0]
        if spread:
            raise SystemExit(f"{spread} kernel-wide rows differ between subsystem rules")
        con.execute(f"""
            COPY (SELECT * FROM (
                    SELECT {group}, any_value(truck_factor) AS truck_factor, any_value(files) AS files
                    FROM {src} WHERE subsystem = {_lit(ALL)} GROUP BY ALL)
                  ORDER BY unit_filter, attribution, affiliation, expert_rule = {_lit(DOA_RULE)}, tau, layer DESC)
            TO {_lit(out / 'kernel.csv')} (HEADER, DELIMITER ',')""")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag")
    ap.add_argument("--config")
    ap.add_argument("--tau", type=float, action="append", dest="taus")
    ap.add_argument("--attribution", action="append", dest="attributions")
    ap.add_argument("--unit-filter", action="append", dest="unit_filters")
    ap.add_argument("--redo-history", action="store_true")
    ap.add_argument("--redo", action="store_true", help="measure the steps that are done again")
    ap.add_argument("--combine-only", action="store_true",
                    help="rebuild metrics.parquet and kernel.csv from the step folders")
    args = ap.parse_args(argv)

    config = load_config(args.config)
    sweep = {**SWEEP, **config.get("sweep", {})}
    if {"taus", "doa"} & set(sweep):
        raise SystemExit("sweep: taus and doa are now expert_settings, a list of (rule, tau, fallback)")
    for key in ("attributions", "unit_filters"):
        if getattr(args, key):
            sweep[key] = getattr(args, key)
    if history_values := [a for a in sweep["attributions"] if a in HISTORY_ATTRIBUTIONS]:
        raise SystemExit(f"sweep: {', '.join(history_values)}: the sweep does not apply to the history "
                         "attributions (the DOA rule does not apply to them)")
    sub_rules = list(sweep["subsystem_rules"])
    config["subsystem_rules"] = [r for r in sub_rules if not r.startswith(EXTRA_PREFIXES)]
    config["memory_limit"] = sweep["memory_limit"]
    runner = Runner(args.tag, config)
    out = runner.dir / "sweep"
    out.mkdir(parents=True, exist_ok=True)
    costs = out / "cost"
    rules = expert_rules(sweep)
    redo_taus = {float(t) for t in args.taus or ()}
    if redo_taus - {t for _, t, _ in rules}:
        raise SystemExit(f"--tau {sorted(redo_taus)}: not all in the expert settings")
    measured = [r for r in rules if r[1] in redo_taus] if redo_taus else rules
    doa = any(r == DOA_RULE for r, *_ in measured)
    mem = sweep["memory_limit"]
    ident = sweep["identity"]

    hist = out / "history" / "history.parquet"
    if doa and not args.combine_only and (args.redo_history or not hist.is_file()):
        wait_for_memory(runner.system, sweep["min_available_gb"], "history")
        with cost.measure(costs, args.tag, "sweep.history", {"memory_limit": mem}, out_dir=hist.parent) as row:
            stats = history(runner.mirror, runner.commit, hist, memory_limit=mem,
                            stderr=hist.parent / "git-log.stderr")
        stats.update(wall_s=row["wall_s"], private_mb=row["private_mb"], peak_child_rss_mb=row["peak_rss_mb"])
        (hist.parent / "stats.json").write_text(json.dumps(stats, indent=1) + "\n")
        print("history", json.dumps(stats), flush=True)

    adapters = None
    parts = []
    for attr in sweep["attributions"]:
        for uf in sweep["unit_filters"]:
            for aff in sweep["affiliations"]:
                mdir = step_dir(out, attr, ident, aff, uf)
                parts.append(mdir / "metrics.parquet")
                if args.combine_only:
                    continue
                settings = json.loads(json.dumps(
                    {"memory_limit": mem, "tie_break": sweep["tie_break"], "unit_filter": uf,
                     "expert_rules": rules, "subsystem_rules": sub_rules}))
                done = mdir / "done.json"
                if (not args.redo and done.is_file() and (mdir / "metrics.parquet").is_file()
                        and json.loads(done.read_text()).get("settings") == settings):
                    print(f"measure {attr} {uf} {aff}: done, skipped", flush=True)
                    continue
                if redo_taus and not (mdir / "metrics.parquet").is_file():
                    raise SystemExit(f"--tau: {mdir} is not measured yet; measure it in full first")
                if adapters is None:
                    adapters = runner._subsystems() + [build_adapter(r, runner.dir, mem) for r in sub_rules
                                                       if r.startswith(EXTRA_PREFIXES)]
                    adapters.sort(key=lambda a: sub_rules.index(a.name))
                step = f"sweep.measure.{attr}.{ident}.{aff}.{uf}"
                mout = mdir
                if redo_taus:
                    step += ".tau-" + "-".join(f"{t:g}" for t in sorted(redo_taus))
                    mout = mdir / ".redo-tau"
                    shutil.rmtree(mout, ignore_errors=True)
                wait_for_memory(runner.system, sweep["min_available_gb"], step)
                with cost.measure(costs, args.tag, step, {**settings, "expert_rules": measured},
                                  out_dir=mout) as row:
                    measure(runner._units_path(attr), release=args.tag, attribution=attr,
                            subsystems=adapters, identity=runner._identity(ident),
                            affiliation=runner._affiliation(aff), out_dir=mout, memory_limit=mem,
                            tie_break=sweep["tie_break"], files=False, expert_rules=measured,
                            history=hist if doa else None, unit_filter=unit_filter(uf))
                if redo_taus:
                    replace_rows(mdir / "metrics.parquet", mout / "metrics.parquet", mdir / "metrics.parquet",
                                 rules, redo_taus, mem)
                    shutil.rmtree(mout)
                info = {"step": step, "wall_s": round(row["wall_s"], 1), "private_mb": round(row["private_mb"]),
                        "peak_rss_mb": round(row["peak_rss_mb"])}
                done.write_text(json.dumps({"settings": settings, **info}, indent=1) + "\n")
                print(json.dumps(info), flush=True)

    combine(out, parts, mem)
    print(out / "metrics.parquet")
    print(out / "kernel.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
