"""The measure stage: a units table to the ``holders`` and ``metrics`` tables.

DuckDB joins the units to the identity and affiliation adapters and groups them per file and
holder; the metrics run in Python, per subsystem rule, subsystem and layer. Each rule also
gets a kernel-wide row, subsystem ``(all)``. Layers: ``person`` (holder = person id, nothing
excluded) and ``firm`` (holder = organization id, ``NON_FIRMS`` excluded from the metrics).
The holders table keeps every holder, ``NON_FIRMS`` too; ``share`` is of all the units of
the subsystem at that layer, ``share_firm`` of its firm units only (null for the pseudo ids
and on the person layer). Every row names the identity and affiliation adapters and the
tie-break rule. No output holds a name or an e-mail.
"""

from __future__ import annotations

import os
import shutil
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

import duckdb

from kota.adapters.base import NON_FIRMS, AffiliationAdapter, IdentityAdapter, SubsystemAdapter
from kota.metrics.core import TIE_BREAKS, summary

ALL = "(all)"
LAYERS = {"person": frozenset(), "firm": NON_FIRMS}
KEYS = ("release", "attribution", "identity", "affiliation", "tie_break", "subsystem_rule",
        "subsystem", "layer")
_VIEW = "kota_units"
_BATCH = 200_000


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _sql_type(values: Sequence) -> str:
    vals = [v for v in values if v is not None]
    if not vals:
        return "VARCHAR"
    if all(isinstance(v, (list, tuple)) for v in vals):
        return _sql_type([x for v in vals for x in v]) + "[]"
    if all(isinstance(v, bool) for v in vals):
        return "BOOLEAN"
    if all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
        return "BIGINT"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
        return "DOUBLE"
    return "VARCHAR"


def _table(con: duckdb.DuckDBPyConnection, name: str, columns: dict[str, tuple[str, list]]) -> None:
    sel = ", ".join(f"unnest(?::{t}[]) AS {c}" for c, (t, _) in columns.items())
    con.execute(f"CREATE OR REPLACE TEMP TABLE {name} AS SELECT {sel}",
                [vals for _, vals in columns.values()])


def _attach_units(units, con: duckdb.DuckDBPyConnection | None) -> tuple[duckdb.DuckDBPyConnection, bool]:
    if isinstance(units, duckdb.DuckDBPyRelation):
        if con is None:
            raise ValueError("a DuckDB relation needs the connection that made it: pass con")
        units.create_view(_VIEW, replace=True)
        return con, False
    own = con is None
    con = duckdb.connect() if own else con
    con.execute(f"CREATE OR REPLACE TEMP VIEW {_VIEW} AS SELECT * FROM read_parquet({_lit(Path(units))})")
    return con, own


def _map_holders(con, identity: IdentityAdapter, affiliation: AffiliationAdapter) -> None:
    pairs = con.execute(f"""
        SELECT DISTINCT coalesce(author_name, ''), coalesce(author_email, '') FROM {_VIEW}""").fetchall()
    _table(con, "kota_person", {
        "author_name": ("VARCHAR", [n for n, _ in pairs]),
        "author_email": ("VARCHAR", [e for _, e in pairs]),
        "holder": ("VARCHAR", [identity.person(n, e) for n, e in pairs]),
    })
    dated = con.execute(f"""
        SELECT DISTINCT coalesce(author_email, ''), author_time FROM {_VIEW}""").fetchall()
    _table(con, "kota_org", {
        "author_email": ("VARCHAR", [e for e, _ in dated]),
        "author_time": ("TIMESTAMP", [t for _, t in dated]),
        "holder": ("VARCHAR", [affiliation.organization(e, t) for e, t in dated]),
    })
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE kota_fh AS
        SELECT 'person' AS layer, u.path, p.holder, sum(u."count")::BIGINT AS units
        FROM {_VIEW} u JOIN kota_person p
          ON coalesce(u.author_name, '') = p.author_name
         AND coalesce(u.author_email, '') = p.author_email
        GROUP BY ALL
        UNION ALL
        SELECT 'firm' AS layer, u.path, o.holder, sum(u."count")::BIGINT AS units
        FROM {_VIEW} u JOIN kota_org o
          ON coalesce(u.author_email, '') = o.author_email
         AND u.author_time IS NOT DISTINCT FROM o.author_time
        GROUP BY ALL""")


def _partition(con, subsystems: Sequence[SubsystemAdapter]) -> dict[str, dict[str, list[str]]]:
    paths = [r[0] for r in con.execute("SELECT DISTINCT path FROM kota_fh ORDER BY 1").fetchall()]
    parts: dict[str, dict[str, list[str]]] = {}
    for adapter in subsystems:
        subs: dict[str, list[str]] = defaultdict(list)
        for p in paths:
            for s in adapter.subsystems(p):
                subs[s].append(p)
        parts[adapter.name] = {ALL: paths, **dict(sorted(subs.items()))}
    rows = [(rule, s, p) for rule, subs in parts.items() for s, ps in subs.items() for p in ps]
    _table(con, "kota_part", {
        "rule": ("VARCHAR", [r for r, _, _ in rows]),
        "subsystem": ("VARCHAR", [s for _, s, _ in rows]),
        "path": ("VARCHAR", [p for _, _, p in rows]),
    })
    return parts


def _file_holders(con) -> dict[str, dict[str, dict[str, int]]]:
    fh: dict[str, dict[str, dict[str, int]]] = {layer: defaultdict(dict) for layer in LAYERS}
    cur = con.execute("SELECT layer, path, holder, units FROM kota_fh")
    while batch := cur.fetchmany(_BATCH):
        for layer, path, holder, units in batch:
            fh[layer][path][holder] = units
    return fh


def _write_holders(con, keys: dict[str, str], out: Path) -> None:
    consts = ", ".join(f"{_lit(v)} AS {k}" for k, v in keys.items())
    non_firms = ", ".join(_lit(h) for h in sorted(NON_FIRMS))
    con.execute(f"""
        COPY (
            WITH g AS (
                SELECT s.rule AS subsystem_rule, s.subsystem, f.layer, f.holder,
                       sum(f.units)::BIGINT AS units,
                       f.layer = 'firm' AND f.holder NOT IN ({non_firms}) AS is_firm
                FROM kota_fh f JOIN kota_part s USING (path)
                GROUP BY ALL
            )
            SELECT {consts}, subsystem_rule, subsystem, layer, holder, units,
                   (units / sum(units) OVER w)::DOUBLE AS share,
                   CASE WHEN is_firm THEN
                       (units / sum(units) FILTER (WHERE is_firm) OVER w)::DOUBLE END AS share_firm
            FROM g
            WINDOW w AS (PARTITION BY subsystem_rule, subsystem, layer)
            ORDER BY subsystem_rule, subsystem, layer, units DESC, holder
        ) TO {_lit(out)} (FORMAT parquet)""")


def _write_metrics(con, rows: list[dict], out: Path) -> None:
    cols = list(rows[0])
    _table(con, "kota_metrics", {
        c: (_sql_type(vals), vals) for c in cols for vals in [[r[c] for r in rows]]
    })
    con.execute(f"COPY kota_metrics TO {_lit(out)} (FORMAT parquet)")


def measure(
    units: str | os.PathLike | duckdb.DuckDBPyRelation,
    *,
    release: str,
    attribution: str,
    subsystems: Sequence[SubsystemAdapter],
    identity: IdentityAdapter,
    affiliation: AffiliationAdapter,
    out_dir: str | os.PathLike,
    memory_limit: str = "2GB",
    tie_break: str = "units",
    con: duckdb.DuckDBPyConnection | None = None,
) -> dict[str, Path]:
    """Write ``holders.parquet`` and ``metrics.parquet`` under ``out_dir``; return their paths.

    ``units`` is a Parquet path or a DuckDB relation with the columns path, commit,
    author_name, author_email, author_time and count; a relation needs ``con``, the
    connection that made it. ``tie_break`` goes to ``metrics.summary``.
    """
    if tie_break not in TIE_BREAKS:
        raise ValueError(f"tie_break must be one of {TIE_BREAKS}, not {tie_break!r}")
    keys = {"release": release, "attribution": attribution, "identity": identity.name,
            "affiliation": affiliation.name, "tie_break": tie_break}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    con, own = _attach_units(units, con)
    tmp = out_dir / ".duckdb-tmp"
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        if own:
            con.execute(f"SET temp_directory={_lit(tmp)}")
        _map_holders(con, identity, affiliation)
        parts = _partition(con, subsystems)
        paths = {"holders": out_dir / "holders.parquet", "metrics": out_dir / "metrics.parquet"}
        _write_holders(con, keys, paths["holders"])
        fh = _file_holders(con)
        rows = []
        for rule, subs in parts.items():
            for sub, files in subs.items():
                for layer, exclude in LAYERS.items():
                    sel = {p: fh[layer][p] for p in files if p in fh[layer]}
                    rows.append({**keys, "subsystem_rule": rule, "subsystem": sub, "layer": layer,
                                 **summary(sel, exclude=exclude, tie_break=tie_break)})
        _write_metrics(con, rows, paths["metrics"])
        for t in ("kota_person", "kota_org", "kota_fh", "kota_part", "kota_metrics"):
            con.execute(f"DROP TABLE IF EXISTS {t}")
        con.execute(f"DROP VIEW IF EXISTS {_VIEW}")
        return paths
    finally:
        if own:
            con.close()
            shutil.rmtree(tmp, ignore_errors=True)
