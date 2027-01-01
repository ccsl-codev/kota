"""The measure stage: a units table to the ``holders``, ``metrics`` and ``files`` tables.

DuckDB joins the units to the identity and affiliation adapters and groups them per file and
holder; the metrics run in Python, per subsystem rule, subsystem and layer. Each rule also
gets a kernel-wide row, subsystem ``(all)``. Layers: ``person`` (holder = person id, nothing
excluded) and ``firm`` (holder = organization id, ``NON_FIRMS`` excluded from the metrics).
The holders table keeps every holder, ``NON_FIRMS`` too; ``share`` is of all the units of
the subsystem at that layer, ``share_firm`` of its firm units only (null for the pseudo ids
and on the person layer). Every row names the identity and affiliation adapters and the
tie-break rule. No output holds a name or an e-mail.

Metrics: ``elephant_factor`` (fewest holders with >= 50% of the kept units) is on every row;
``pony_factor`` repeats it on the person rows and is null on the firm rows. ``major_owners``
is the strict > 50% count of Pilone & Meirelles, so it can exceed ``pony_factor`` by one on an
exact half. ``tf_ratio`` (the ratio person-TF / firm-TF of the same rule and subsystem) and
``log2_ratio`` (its log2) are on the firm rows only. A subsystem is reversed when firm-TF is
above person-TF (``tf_ratio`` < 1, ``log2_ratio`` < 0). Deprecated: ``fold_ratio`` and ``gdi``
repeat ``tf_ratio`` and ``log2_ratio`` with the same values, for readers of older tables; they
go away in the next version.

Expert rules: every metrics row opens its metrics with ``expert_rule``, ``tau`` and
``fallback``. ``expert_rules`` lists the (rule, τ) or (rule, τ, fallback) settings to measure;
the default is the share rule at τ = 0.05 alone. ``fallback`` is ``fallback_largest`` of
``kota.metrics.core`` (a file with no holder at τ gets its largest holder as expert); it is true
when left out and null for ``doa-avelino-2016``. ``doa-avelino-2016`` (τ null) needs the
``history`` table (``kota.stages.history``); its experts are the DOA authors of each file, over
the same files.

Unit filter: ``unit_filter`` = (name, keep) measures only the files whose path ``keep``
accepts (``kota.filetypes.unit_filter``, e.g. ``code``); every row then has a ``unit_filter``
column after ``tie_break``. Without it (all files) the column is left out, as in the tables
published before it existed; readers take a missing column as ``all``.

Date window: ``date_window`` (``kota.datewindow.date_window``) measures only the units whose
author time is inside the window; every row then has a ``date_window`` column after
``unit_filter`` (or after ``tie_break``). Without it (the whole history) the column is left out;
readers take a missing column as ``all``. Only the history attributions take a date window: the
other attributions count the surviving code at the tag, one snapshot.

Files: one row per file and subsystem rule; ``subsystems`` lists the rule's subsystems of the
file, sorted, ``[]`` when none (``(all)`` is left out). ``person_top_share`` is of the file's
units, ``firm_units``/``firm_holders``/``firm_top_share`` count firms only (``NON_FIRMS``
out). ``first_author_time``/``last_author_time``/``commits`` cover the units of the table: the
surviving units, or for the history attributions every unit of the history; the git-log creation
date, last change and commit count of Pilone & Meirelles section 5, and ``wc -l`` for token
units, are not here.

History attributions (``kota.sources.token_history.HISTORY_ATTRIBUTIONS``): the units of
``history-token-lineages`` and ``history-commits`` count the whole history, deleted code too, so
they measure contribution concentration; the other attributions count the surviving code at the
tag (authorship concentration). The same code computes every measure for all of them. The
``doa-avelino-2016`` rule does not apply to the history attributions: its history covers the
files of the tag only, so a deleted file would have no expert. ``measure`` refuses the pair.
"""

from __future__ import annotations

import os
import shutil
from collections import defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path

import duckdb

from kota.adapters.base import NON_FIRMS, AffiliationAdapter, IdentityAdapter, SubsystemAdapter
from kota.datewindow import DateWindow
from kota.metrics.core import EXPERT_THRESHOLD, SHARE_RULE, TIE_BREAKS, log2_ratio, summary, tf_ratio
from kota.metrics.doa import DOA_RULE
from kota.sources.token_history import HISTORY_ATTRIBUTIONS

ALL = "(all)"
LAYERS = {"person": frozenset(), "firm": NON_FIRMS}
KEYS = ("release", "attribution", "identity", "affiliation", "tie_break", "subsystem_rule",
        "subsystem", "layer")
_VIEW = "kota_units"
_BATCH = 200_000
EXPERT_RULES = ((SHARE_RULE, EXPERT_THRESHOLD),)
_TYPES = {"expert_rule": "VARCHAR", "tau": "DOUBLE", "fallback": "BOOLEAN", "pony_factor": "BIGINT", "tf_ratio": "DOUBLE",
          "log2_ratio": "DOUBLE", "fold_ratio": "DOUBLE", "gdi": "DOUBLE",
          "major_density": "DOUBLE", "minor_density": "DOUBLE"}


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


def _attach_units(units, con: duckdb.DuckDBPyConnection | None,
                  where: str | None = None) -> tuple[duckdb.DuckDBPyConnection, bool]:
    if isinstance(units, duckdb.DuckDBPyRelation):
        if con is None:
            raise ValueError("a DuckDB relation needs the connection that made it: pass con")
        (units.filter(where) if where else units).create_view(_VIEW, replace=True)
        return con, False
    own = con is None
    con = duckdb.connect() if own else con
    con.execute(f"CREATE OR REPLACE TEMP VIEW {_VIEW} AS SELECT * FROM read_parquet({_lit(Path(units))})"
                + (f" WHERE {where}" if where else ""))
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


def _filter_paths(con, keep: Callable[[str], bool]) -> None:
    paths = [r[0] for r in con.execute("SELECT DISTINCT path FROM kota_fh").fetchall()]
    _table(con, "kota_keep", {"path": ("VARCHAR", [p for p in paths if keep(p)])})
    con.execute("DELETE FROM kota_fh WHERE path NOT IN (SELECT path FROM kota_keep)")
    con.execute("DROP TABLE kota_keep")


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


def _write_files(con, keys: dict[str, str], out: Path) -> None:
    consts = ", ".join(f"{_lit(v)} AS {k}" for k, v in keys.items())
    non_firms = ", ".join(_lit(h) for h in sorted(NON_FIRMS))
    con.execute(f"""
        COPY (
            WITH t AS (
                SELECT path, min(author_time) AS first_author_time,
                       max(author_time) AS last_author_time,
                       count(DISTINCT "commit")::BIGINT AS commits
                FROM {_VIEW} GROUP BY path
            ), p AS (
                SELECT path, sum(units)::BIGINT AS units,
                       count(*) FILTER (WHERE units > 0)::BIGINT AS person_holders,
                       (max(units) / sum(units))::DOUBLE AS person_top_share
                FROM kota_fh WHERE layer = 'person' GROUP BY path
            ), f AS (
                SELECT path, coalesce(sum(units) FILTER (WHERE holder NOT IN ({non_firms})), 0)::BIGINT AS firm_units,
                       count(*) FILTER (WHERE holder NOT IN ({non_firms}) AND units > 0)::BIGINT AS firm_holders,
                       (max(units) FILTER (WHERE holder NOT IN ({non_firms}))
                        / nullif(sum(units) FILTER (WHERE holder NOT IN ({non_firms})), 0))::DOUBLE AS firm_top_share
                FROM kota_fh WHERE layer = 'firm' GROUP BY path
            ), s AS (
                SELECT rule, path,
                       coalesce(list(subsystem ORDER BY subsystem) FILTER (WHERE subsystem <> {_lit(ALL)}),
                                []::VARCHAR[]) AS subsystems
                FROM kota_part GROUP BY rule, path
            )
            SELECT {consts}, s.rule AS subsystem_rule, path, subsystems, units, person_holders,
                   person_top_share, coalesce(firm_units, 0)::BIGINT AS firm_units,
                   coalesce(firm_holders, 0)::BIGINT AS firm_holders, firm_top_share,
                   first_author_time, last_author_time, commits
            FROM s JOIN p USING (path) LEFT JOIN f USING (path) LEFT JOIN t USING (path)
            ORDER BY subsystem_rule, path
        ) TO {_lit(out)} (FORMAT parquet)""")


def _row_key(r: dict) -> tuple:
    return r["subsystem_rule"], r["subsystem"], r["expert_rule"], r["tau"], r["fallback"]


def _firm_rows(rows: list[dict]) -> None:
    person_tf = {_row_key(r): r["truck_factor"] for r in rows if r["layer"] == "person"}
    for r in rows:
        person = r["layer"] == "person"
        p = person_tf[_row_key(r)]
        r["pony_factor"] = r["elephant_factor"] if person else None
        r["tf_ratio"] = None if person else tf_ratio(p, r["truck_factor"])
        r["log2_ratio"] = None if person else log2_ratio(p, r["truck_factor"])
        r["fold_ratio"] = r["tf_ratio"]
        r["gdi"] = r["log2_ratio"]


def _check_rule(setting: Sequence) -> tuple[str, float | None, bool | None]:
    rule, tau, *rest = setting
    if (rule == SHARE_RULE and isinstance(tau, (int, float)) and 0 < tau <= 1
            and len(rest) <= 1 and all(isinstance(f, bool) for f in rest)):
        return rule, float(tau), rest[0] if rest else True
    if rule == DOA_RULE and tau is None and rest in ([], [None]):
        return rule, None, None
    raise ValueError(f"expert rule must be ({SHARE_RULE!r}, 0 < tau <= 1[, fallback]) or "
                     f"({DOA_RULE!r}, None), not {tuple(setting)!r}")


def _write_metrics(con, rows: list[dict], out: Path) -> None:
    cols = list(rows[0])
    _table(con, "kota_metrics", {
        c: (_TYPES.get(c) or _sql_type(vals), vals) for c in cols for vals in [[r[c] for r in rows]]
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
    files: bool = True,
    expert_rules: Sequence[Sequence] = EXPERT_RULES,
    history: str | os.PathLike | None = None,
    unit_filter: tuple[str, Callable[[str], bool]] | None = None,
    date_window: DateWindow | None = None,
) -> dict[str, Path]:
    """Write ``holders``, ``metrics`` and, with ``files``, ``files`` Parquet under ``out_dir``.

    ``units`` is a Parquet path or a DuckDB relation with the columns path, commit,
    author_name, author_email, author_time and count; a relation needs ``con``, the
    connection that made it. ``tie_break`` goes to ``metrics.summary``. ``expert_rules`` are
    (``share``, τ[, fallback]) or (``doa-avelino-2016``, None) settings; DOA needs ``history``. ``unit_filter``
    is (name, keep): only the paths that ``keep`` accepts are measured. ``date_window``: only the
units inside the window are measured (history attributions only). Returns the paths.
    """
    if tie_break not in TIE_BREAKS:
        raise ValueError(f"tie_break must be one of {TIE_BREAKS}, not {tie_break!r}")
    expert_rules = [_check_rule(e) for e in expert_rules]
    if not expert_rules:
        raise ValueError("expert_rules is empty")
    if any(r == DOA_RULE for r, *_ in expert_rules) and history is None:
        raise ValueError(f"{DOA_RULE} needs the history table")
    if any(r == DOA_RULE for r, *_ in expert_rules) and attribution in HISTORY_ATTRIBUTIONS:
        raise ValueError(f"{DOA_RULE} does not apply to {attribution}: its history has the files of the tag only")
    keys = {"release": release, "attribution": attribution, "identity": identity.name,
            "affiliation": affiliation.name, "tie_break": tie_break}
    if date_window is not None and attribution not in HISTORY_ATTRIBUTIONS:
        raise ValueError(f"a date window applies to the history attributions only, not {attribution}: "
                         "it counts the surviving code at the tag")
    if unit_filter is not None:
        keys["unit_filter"] = unit_filter[0]
    if date_window is not None:
        keys["date_window"] = date_window.name
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    con, own = _attach_units(units, con, date_window.sql() if date_window is not None else None)
    tmp = out_dir / ".duckdb-tmp"
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        if own:
            con.execute(f"SET temp_directory={_lit(tmp)}")
        _map_holders(con, identity, affiliation)
        if unit_filter is not None:
            _filter_paths(con, unit_filter[1])
        parts = _partition(con, subsystems)
        tables = ("holders", "metrics", "files") if files else ("holders", "metrics")
        paths = {t: out_dir / f"{t}.parquet" for t in tables}
        _write_holders(con, keys, paths["holders"])
        if files:
            _write_files(con, keys, paths["files"])
        doa = None
        if any(r == DOA_RULE for r, *_ in expert_rules):
            from kota.stages.history import doa_experts

            doa = doa_experts(history, identity, affiliation, con=con)
        fh = _file_holders(con)
        rows = []
        kernel: dict[tuple, dict] = {}
        for rule, subs in parts.items():
            for sub, files in subs.items():
                for layer, exclude in LAYERS.items():
                    sel = None
                    for expert_rule, tau, fallback in expert_rules:
                        how = ({"experts": doa[layer], "expert_rule": DOA_RULE}
                               if expert_rule == DOA_RULE else {"tau": tau, "fallback_largest": fallback})
                        k = (layer, expert_rule, tau, fallback) if sub == ALL else None
                        if k not in kernel:
                            if sel is None:
                                sel = {p: fh[layer][p] for p in files if p in fh[layer]}
                            res = summary(sel, exclude=exclude, tie_break=tie_break, **how)
                            if k is not None:
                                kernel[k] = res
                        else:
                            res = kernel[k]
                        rows.append({**keys, "subsystem_rule": rule, "subsystem": sub, "layer": layer, **res})
        _firm_rows(rows)
        _write_metrics(con, rows, paths["metrics"])
        for t in ("kota_person", "kota_org", "kota_fh", "kota_part", "kota_metrics"):
            con.execute(f"DROP TABLE IF EXISTS {t}")
        con.execute(f"DROP VIEW IF EXISTS {_VIEW}")
        return paths
    finally:
        if own:
            con.close()
            shutil.rmtree(tmp, ignore_errors=True)
