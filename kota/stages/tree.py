"""The tree stage: a units table to the ``tree`` table, one row per folder down to ``depth``.

The joins to the identity and affiliation adapters are those of the measure stage. A folder's
units are the units of every file below it, summed per holder; the pony factor (PF) of a
folder is the fewest holders whose summed units reach >= 50% of the folder's kept units
(Pilone et al., ICSME 2026, Eq. 1: summed over the files, not an average of file PFs).
``person_pf`` counts persons (nothing excluded); ``firm_pf`` counts firms, with ``NON_FIRMS``
out of the numerator and the denominator, as ``elephant_factor`` in the measure stage.
``firm_coverage`` is the folder's firm units over all its units.

Classes (Pilone et al. 2026, section III): Hoarded (PF 1), Transitioning (PF 2), Team (PF 3
to 5), Community (PF > 5); null when the PF is 0 (no kept units). Nodes: ``/`` (depth 0,
parent null) and every folder of depth 1 to ``depth`` that holds at least one file with units;
``parent`` is ``/`` at depth 1. A file counts in its ancestors only, never as a node.
``top_firm`` and ``top_firm_share`` name the firm with the most units and its share of the
firm units. No output holds a person id, a name or an e-mail.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import duckdb

from kota.adapters.base import AffiliationAdapter, IdentityAdapter
from kota.stages.measure import _VIEW, LAYERS, _attach_units, _lit, _map_holders

ROOT = "/"
DEPTH = 3
CLASSES = ("Hoarded", "Transitioning", "Team", "Community")
COLUMNS = ("release", "attribution", "identity", "affiliation", "node", "depth", "parent",
           "units", "person_holders", "firm_holders", "person_pf", "firm_pf", "firm_pf_class",
           "person_pf_class", "firm_coverage", "top_firm", "top_firm_share")


def pf_class(pf: int | None) -> str | None:
    """The Pilone et al. class of a pony factor; None for 0 or None."""
    if not pf:
        return None
    return CLASSES[0] if pf == 1 else CLASSES[1] if pf == 2 else CLASSES[2] if pf <= 5 else CLASSES[3]


def _class_sql(col: str) -> str:
    return (f"CASE WHEN {col} = 1 THEN '{CLASSES[0]}' WHEN {col} = 2 THEN '{CLASSES[1]}' "
            f"WHEN {col} BETWEEN 3 AND 5 THEN '{CLASSES[2]}' WHEN {col} > 5 THEN '{CLASSES[3]}' END")


def _node_holders(con, depth: int) -> None:
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE kota_nh AS
        WITH f AS (SELECT layer, holder, units, string_split(path, '/') AS parts FROM kota_fh),
             d AS (SELECT unnest(range(0, {int(depth) + 1})) AS depth)
        SELECT f.layer, d.depth,
               CASE WHEN d.depth = 0 THEN {_lit(ROOT)} ELSE array_to_string(f.parts[1:d.depth], '/') END AS node,
               f.holder, sum(f.units)::BIGINT AS units
        FROM f JOIN d ON len(f.parts) - 1 >= d.depth
        GROUP BY ALL""")


def _layer_sql(layer: str, exclude: frozenset[str]) -> str:
    kept = f"holder NOT IN ({', '.join(_lit(h) for h in sorted(exclude))})" if exclude else "TRUE"
    return f"""
        SELECT node, any_value(depth) AS depth, sum(units)::BIGINT AS units_all,
               (sum(units) FILTER (WHERE kept))::BIGINT AS units_kept,
               count(*) FILTER (WHERE kept) AS holders,
               count(*) FILTER (WHERE kept AND 2 * coalesce(before, 0) < total) AS pf,
               first(holder ORDER BY units DESC, holder) FILTER (WHERE kept) AS top,
               max(units) FILTER (WHERE kept) AS top_units
        FROM (SELECT *, sum(units) OVER w_before AS before, sum(units) OVER w_all AS total
              FROM (SELECT *, {kept} AND units > 0 AS kept
                    FROM kota_nh WHERE layer = {_lit(layer)})
              WINDOW w_before AS (PARTITION BY node, kept ORDER BY units DESC, holder
                                  ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING),
                     w_all AS (PARTITION BY node, kept))
        GROUP BY node"""


def tree(
    units: str | os.PathLike | duckdb.DuckDBPyRelation,
    *,
    release: str,
    attribution: str,
    identity: IdentityAdapter,
    affiliation: AffiliationAdapter,
    out: str | os.PathLike,
    depth: int = DEPTH,
    memory_limit: str = "1.5GB",
    con: duckdb.DuckDBPyConnection | None = None,
) -> Path:
    """Write the ``tree`` Parquet file at ``out`` and return its path.

    ``units`` is a Parquet path or a DuckDB relation, as in ``measure``; a relation needs
    ``con``. ``depth`` (>= 1) is the deepest folder level kept.
    """
    if int(depth) < 1:
        raise ValueError(f"depth must be >= 1, not {depth!r}")
    keys = {"release": release, "attribution": attribution, "identity": identity.name,
            "affiliation": affiliation.name}
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    con, own = _attach_units(units, con)
    tmp_dir = out.parent / f".{out.stem}.duckdb-tmp"
    tmp = out.parent / f".{out.name}.tmp"
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        if own:
            con.execute(f"SET temp_directory={_lit(tmp_dir)}")
        _map_holders(con, identity, affiliation)
        _node_holders(con, depth)
        key_sql = ", ".join(f"{_lit(v)} AS {k}" for k, v in keys.items())
        con.execute(f"""
            COPY (
              WITH p AS ({_layer_sql("person", LAYERS["person"])}),
                   f AS ({_layer_sql("firm", LAYERS["firm"])})
              SELECT {key_sql}, p.node, p.depth::INTEGER AS depth,
                     CASE WHEN p.depth = 0 THEN NULL WHEN p.depth = 1 THEN {_lit(ROOT)}
                          ELSE array_to_string(string_split(p.node, '/')[1:p.depth - 1], '/') END AS parent,
                     p.units_all AS units, p.holders AS person_holders,
                     coalesce(f.holders, 0) AS firm_holders,
                     p.pf AS person_pf, coalesce(f.pf, 0) AS firm_pf,
                     {_class_sql("coalesce(f.pf, 0)")} AS firm_pf_class,
                     {_class_sql("p.pf")} AS person_pf_class,
                     coalesce(f.units_kept, 0) / p.units_all AS firm_coverage,
                     f.top AS top_firm, f.top_units / f.units_kept AS top_firm_share
              FROM p LEFT JOIN f USING (node)
              WHERE p.units_all > 0
              ORDER BY depth, node
            ) TO {_lit(tmp)} (FORMAT parquet)""")
        os.replace(tmp, out)
        for t in ("kota_person", "kota_org", "kota_fh", "kota_nh"):
            con.execute(f"DROP TABLE IF EXISTS {t}")
        con.execute(f"DROP VIEW IF EXISTS {_VIEW}")
        return out
    finally:
        tmp.unlink(missing_ok=True)
        if own:
            con.close()
            shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    """Write ``runs/<tag>/tables/tree-<attribution>.<identity>.<affiliation>.parquet``.

    The adapters come from the runner, as for ``kota run``; nothing else in the run changes.
    """
    import argparse

    from kota.runner import Runner, load_config

    ap = argparse.ArgumentParser(prog="python -m kota.stages.tree", description=main.__doc__)
    ap.add_argument("tag")
    ap.add_argument("--attribution", default="cregit-tokens")
    ap.add_argument("--identity", default="cregit-unify")
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--depth", type=int, default=DEPTH)
    ap.add_argument("--memory-limit", default="1.5GB")
    args = ap.parse_args(argv)
    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    identity = runner._identity(args.identity)
    for aff in args.affiliations or list(config["affiliations"]):
        out = runner.dir / "tables" / f"tree-{args.attribution}.{args.identity}.{aff}.parquet"
        tree(runner._units_path(args.attribution), release=args.tag, attribution=args.attribution,
             identity=identity, affiliation=runner._affiliation(aff), out=out, depth=args.depth,
             memory_limit=args.memory_limit)
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
