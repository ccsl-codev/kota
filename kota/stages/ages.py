"""The ages view: ownership of the surviving code at a tag, split by the author time of each unit.

Units get a person and an organization as in the measure stage (``_map_holders``). Each unit
falls in one age slice by its author time ``t``, measured back from the tag commit's committer
date ``T`` (UTC). With the default ``BOUNDARIES`` (years) the slices are ``last 1 year``
(T-1y < t <= T), ``1-2 years``, ``2-5 years``, ``5-10 years`` and ``older than 10 years``
(``GIT_START`` <= t <= T-10y). Author times before ``GIT_START`` go to ``PRE_GIT``; times after
``T`` or null go to ``BAD_DATE`` (LIMITATIONS.md, item 4). ``(all)`` holds every unit and equals
the measure stage's metrics.

One row per slice x subsystem rule x subsystem x layer, ``person`` (nothing excluded) or
``firm`` (``NON_FIRMS`` excluded), with the ``metrics.core.summary`` columns (share rule,
τ = ``EXPERT_THRESHOLD``), ``pony_factor``, ``tf_ratio`` and ``log2_ratio`` as in the measure
stage. ``subsystem_share`` is the slice's units over the subsystem's units in ``(all)``.
``top_firm`` and ``top_firm_share`` (firm rows only) name the firm with the most units and its
share of the firm units. The Lorenz curve, the removal order and every person id are left out.
"""

from __future__ import annotations

import json
import os
import shutil
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

from kota.adapters.base import (
    NON_FIRMS,
    AffiliationAdapter,
    IdentityAdapter,
    SubsystemAdapter,
)
from kota.metrics.core import EXPERT_THRESHOLD, holder_units, summary
from kota.stages.measure import (
    _VIEW,
    ALL,
    LAYERS,
    _attach_units,
    _firm_rows,
    _lit,
    _map_holders,
    _partition,
    _sql_type,
    _table,
)
from kota.stages.orgs import months_before

RULES = ("maintainers-section", "maintainers-list", "top-dir-2")
BOUNDARIES = (1, 2, 5, 10)
GIT_START = datetime(2005, 4, 1)
PRE_GIT = "pre-git or bad date"
BAD_DATE = "bad date"
ATTRIBUTIONS = ("cregit-tokens", "git-blame-lines-c100")
AFFILIATIONS = ("orgdb-4.9", "orgdb-4.9-parent")
_DROP = ("lorenz_x", "lorenz_y", "truck_factor_removed", "fold_ratio", "gdi")
_TYPES = {"slice_start": "TIMESTAMP", "slice_end": "TIMESTAMP", "slice_order": "INTEGER",
          "expert_rule": "VARCHAR", "tau": "DOUBLE", "pony_factor": "BIGINT", "tf_ratio": "DOUBLE",
          "log2_ratio": "DOUBLE", "major_density": "DOUBLE", "minor_density": "DOUBLE",
          "subsystem_share": "DOUBLE", "top_firm": "VARCHAR", "top_firm_share": "DOUBLE",
          "files": "BIGINT", "units": "BIGINT", "holders": "BIGINT", "units_all": "BIGINT",
          "units_kept": "BIGINT", "holders_all": "BIGINT", "holders_kept": "BIGINT",
          "truck_factor": "BIGINT", "elephant_factor": "BIGINT", "major_owners": "BIGINT",
          "minor_owners": "BIGINT", "coverage": "DOUBLE", "hhi": "DOUBLE",
          "effective_holders": "DOUBLE", "gini": "DOUBLE"}


def _naive(when: datetime) -> datetime:
    return when.astimezone(UTC).replace(tzinfo=None) if when.tzinfo else when


def _years(n: int) -> str:
    return f"{n} year" if n == 1 else f"{n} years"


def age_slices(tag_time: datetime, boundaries: Sequence[int] = BOUNDARIES) -> list[tuple[str, datetime | None, datetime | None]]:
    """(label, start, end) per slice in order, ``(all)`` first; a unit is in the first match.

    The dated slices hold start < t <= end (the oldest one GIT_START <= t <= end); the start is
    never before ``GIT_START``. ``PRE_GIT`` holds t < GIT_START, ``BAD_DATE`` t > T or null.
    """
    b = list(boundaries)
    if not b or any(x <= 0 for x in b) or b != sorted(set(b)):
        raise ValueError(f"boundaries must be increasing positive years, not {boundaries!r}")
    tag = _naive(tag_time)
    cut = [tag] + [_naive(months_before(tag, 12 * y)) for y in b]
    labels = [f"last {_years(b[0])}"] + [f"{lo}-{hi} years" for lo, hi in pairwise(b)]
    out: list[tuple[str, datetime | None, datetime | None]] = [(ALL, None, None)]
    for i, label in enumerate(labels):
        out.append((label, max(cut[i + 1], GIT_START), cut[i]))
    out.append((f"older than {_years(b[-1])}", GIT_START, cut[-1]))
    out += [(PRE_GIT, None, GIT_START), (BAD_DATE, tag, None)]
    return out


def _slice_sql(slices: list[tuple[str, datetime | None, datetime | None]]) -> str:
    tag = slices[-1][1]
    whens = [f"WHEN author_time IS NULL OR author_time > {_lit(tag)}::TIMESTAMP THEN {_lit(BAD_DATE)}",
             f"WHEN author_time < {_lit(GIT_START)}::TIMESTAMP THEN {_lit(PRE_GIT)}"]
    dated = slices[1:-2]
    whens += [f"WHEN author_time > {_lit(start)}::TIMESTAMP THEN {_lit(label)}" for label, start, _ in dated[:-1]]
    return "CASE " + " ".join(whens) + f" ELSE {_lit(dated[-1][0])} END"


def _slice_holders(con, slices) -> None:
    case = _slice_sql(slices)
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE kota_afh AS
        WITH u AS (SELECT *, {case} AS age_slice FROM {_VIEW})
        SELECT u.age_slice, 'person' AS layer, u.path, p.holder, sum(u."count")::BIGINT AS units
        FROM u JOIN kota_person p
          ON coalesce(u.author_name, '') = p.author_name
         AND coalesce(u.author_email, '') = p.author_email
        GROUP BY ALL
        UNION ALL
        SELECT u.age_slice, 'firm' AS layer, u.path, o.holder, sum(u."count")::BIGINT AS units
        FROM u JOIN kota_org o
          ON coalesce(u.author_email, '') = o.author_email
         AND u.author_time IS NOT DISTINCT FROM o.author_time
        GROUP BY ALL""")


def _fetch(con, label: str, layer: str) -> dict[str, dict[str, int]]:
    fh: dict[str, dict[str, int]] = defaultdict(dict)
    if label == ALL:
        cur = con.execute("SELECT path, holder, sum(units) FROM kota_afh WHERE layer = ? GROUP BY ALL", [layer])
    else:
        cur = con.execute("SELECT path, holder, units FROM kota_afh WHERE age_slice = ? AND layer = ?",
                          [label, layer])
    while batch := cur.fetchmany(200_000):
        for path, holder, units in batch:
            fh[path][holder] = units
    return fh


def _top_firm(sel: dict[str, dict[str, int]]) -> tuple[str | None, float | None]:
    totals = holder_units(sel, NON_FIRMS)
    kept = {h: v for h, v in totals.items() if v > 0}
    if not kept:
        return None, None
    top = min(kept, key=lambda h: (-kept[h], h))
    return top, kept[top] / sum(kept.values())


def _slice_rows(con, keys: dict, order: int, slice_: tuple, parts: dict, tie_break: str) -> list[dict]:
    label, start, end = slice_
    rows = []
    for layer, exclude in LAYERS.items():
        fh = _fetch(con, label, layer)
        for rule, subs in parts.items():
            for sub, files in subs.items():
                sel = {p: fh[p] for p in files if p in fh}
                row = {**keys, "age_slice": label, "slice_order": order, "slice_start": start,
                       "slice_end": end, "subsystem_rule": rule, "subsystem": sub, "layer": layer,
                       **summary(sel, exclude=exclude, tie_break=tie_break, tau=EXPERT_THRESHOLD)}
                row["top_firm"], row["top_firm_share"] = _top_firm(sel) if layer == "firm" else (None, None)
                rows.append(row)
        del fh
    _firm_rows(rows)
    for r in rows:
        for c in _DROP:
            r.pop(c, None)
    return rows


def _write(con, rows: list[dict], out: Path) -> int:
    cols = list(rows[0])
    _table(con, "kota_ages", {c: (_TYPES.get(c) or _sql_type(vals), vals)
                              for c in cols for vals in [[r[c] for r in rows]]})
    tmp = out.parent / f".{out.name}.tmp"
    try:
        con.execute(f"COPY (SELECT * FROM kota_ages ORDER BY slice_order, subsystem_rule, subsystem, layer) "
                    f"TO {_lit(tmp)} (FORMAT parquet)")
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    con.execute("DROP TABLE kota_ages")
    return len(rows)


def ages(
    units: str | os.PathLike,
    *,
    release: str,
    attribution: str,
    subsystems: Sequence[SubsystemAdapter],
    identity: IdentityAdapter,
    affiliations: Sequence[AffiliationAdapter],
    tag_time: datetime,
    out_root: str | os.PathLike,
    boundaries: Sequence[int] = BOUNDARIES,
    memory_limit: str = "1GB",
    tie_break: str = "units",
) -> dict:
    """Write ``out_root/<affiliation>/<attribution>.parquet`` per affiliation; return the row counts.

    ``units`` is a units Parquet path, as in ``measure``; ``tag_time`` is the tag commit's date
    (UTC when naive); ``boundaries`` are the slice edges in years before it.
    """
    slices = age_slices(tag_time, boundaries)
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    tmp = out_root / f".duckdb-tmp-{attribution}"
    con, _ = _attach_units(units, None)
    result: dict = {"slices": [[s, a and a.isoformat(), b and b.isoformat()] for s, a, b in slices],
                    "rows": {}, "units": {}}
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        con.execute(f"SET temp_directory={_lit(tmp)}")
        parts = None
        for aff in affiliations:
            keys = {"release": release, "attribution": attribution, "identity": identity.name,
                    "affiliation": aff.name, "tie_break": tie_break}
            _map_holders(con, identity, aff)
            if parts is None:
                parts = _partition(con, subsystems)
            _slice_holders(con, slices)
            result["units"] = dict(con.execute(
                "SELECT age_slice, sum(units)::BIGINT FROM kota_afh WHERE layer = 'person' GROUP BY 1").fetchall())
            rows: list[dict] = []
            denom: dict = {}
            for order, s in enumerate(slices):
                part = _slice_rows(con, keys, order, s, parts, tie_break)
                if s[0] == ALL:
                    denom = {(r["subsystem_rule"], r["subsystem"], r["layer"]): r["units_all"] for r in part}
                for r in part:
                    d = denom.get((r["subsystem_rule"], r["subsystem"], r["layer"]))
                    r["subsystem_share"] = r["units_all"] / d if d else None
                rows += part
            out_dir = out_root / aff.name
            out_dir.mkdir(parents=True, exist_ok=True)
            result["rows"][aff.name] = _write(con, rows, out_dir / f"{attribution}.parquet")
            for t in ("kota_person", "kota_org", "kota_fh", "kota_afh"):
                con.execute(f"DROP TABLE IF EXISTS {t}")
        return result
    finally:
        con.close()
        shutil.rmtree(tmp, ignore_errors=True)


def wait_for_memory(system, min_gb: float, sleep_s: int = 300) -> None:
    import time

    while (avail := system.mem_available_gb()) < min_gb:
        print(f"MemAvailable {avail:.1f} GB < {min_gb} GB, waiting {sleep_s} s", flush=True)
        time.sleep(sleep_s)


def main(argv: list[str] | None = None) -> int:
    """Write ``runs/<tag>/history-views/ages/<affiliation>/<attribution>.parquet``.

    The adapters come from the runner, as for ``kota run``; nothing else in the run changes.
    """
    import argparse

    from kota import cost
    from kota.runner import Runner, load_config

    ap = argparse.ArgumentParser(prog="python -m kota.stages.ages", description=main.__doc__)
    ap.add_argument("tag")
    ap.add_argument("--attribution", action="append", dest="attributions")
    ap.add_argument("--identity", default="cregit-unify")
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--boundaries", default=",".join(map(str, BOUNDARIES)),
                    help="slice edges in years before the tag, comma separated")
    ap.add_argument("--memory-limit", default="1GB")
    ap.add_argument("--min-available-gb", type=float, default=4.0)
    args = ap.parse_args(argv)
    boundaries = [int(x) for x in args.boundaries.split(",")]
    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    out_root = runner.dir / "history-views" / "ages"
    commit = runner.commit
    tag_time = datetime.fromtimestamp(int(runner._git("show", "-s", "--format=%ct", commit).strip()), UTC)
    identity = runner._identity(args.identity)
    subsystems = [a for a in runner._subsystems_for(args.identity) if a.name in RULES]
    affiliations = [runner._affiliation(a) for a in args.affiliations or AFFILIATIONS]
    stats: dict = {"commit": commit, "tag_time": tag_time.isoformat(), "boundaries": boundaries, "runs": {}}
    for attribution in args.attributions or ATTRIBUTIONS:
        wait_for_memory(runner.system, args.min_available_gb)
        settings = {"memory_limit": args.memory_limit, "attribution": attribution, "identity": args.identity,
                    "boundaries": boundaries}
        with cost.measure(out_root / "cost", args.tag, f"ages.{attribution}", settings, out_dir=out_root) as row:
            result = ages(runner._units_path(attribution), release=args.tag, attribution=attribution,
                          subsystems=subsystems, identity=identity, affiliations=affiliations,
                          tag_time=tag_time, out_root=out_root, boundaries=boundaries,
                          memory_limit=args.memory_limit)
        result.update(wall_s=row["wall_s"], private_mb=row["private_mb"], peak_child_rss_mb=row["peak_rss_mb"])
        stats["runs"][attribution] = result
        print(json.dumps({attribution: result["rows"], "wall_s": row["wall_s"],
                          "private_mb": row["private_mb"]}), flush=True)
    (out_root / "stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
