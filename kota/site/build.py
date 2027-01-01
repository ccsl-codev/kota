"""Build the KOTA explorer: one HTML file with the app, the chart library and the data.

The builder reads the KOTA tables of one or more runs, keeps aggregated values only, writes
them as JSON bundles, compresses them with gzip and embeds them in base64 in the page. The page
decompresses a bundle with ``DecompressionStream`` and needs no network. The main bundle holds
the measures of every release; the history views (age slices, activity, trailers) of each
release are in a second bundle that the page decompresses when a view needs it.

Authorship holders never appear by id: the bundle holds person counts and anonymous ranks (P1,
P2, ...). The build fails when a person holder id of the source tables is in a bundle or the
page. The MAINTAINERS sections (``tables/sections.parquet``) are in the bundle with the names
and e-mails of their maintainers and reviewers: these come from the public MAINTAINERS file of
the source code. The check looks for the person holder ids only, so these names pass it.

Sources, per run directory, in this order (the first that exists wins):

1. ``tables/{metrics,holders,files}.parquet`` (the published tables of ``kota run``), plus
   ``tables/extra/`` (more subsystem rules, ``python -m kota.stages.extra_rule``, and the rows
   of a unit filter, ``python -m kota.stages.unit_filter``);
2. ``measure/<attribution>/<identity>/<affiliation>/`` (the measure step of ``kota run``);
3. ``sweep/measure/<attribution>/<identity>/<affiliation>/`` (the expert-rule sweep);
4. ``<identity>+<affiliation>/`` (older single runs).

The expert-rule sweep comes from ``sweep/metrics.parquet`` (``scripts/sweep.py``; its rows of a
unit filter go under the keys that end in ``#<filter>``, as below), the heat tree from
``tables/tree-*.parquet``, the organization tables from ``orgs/<affiliation>/``, the history
views from ``history-views/{ages,activity,trailers}/<affiliation>/`` and the patch flow from
``patchflow/`` (when they exist).

Unit filters: rows of ``tables/extra/`` with ``unit_filter`` other than ``all`` (``code``) go to
the same subsystem, kernel and firm-unit tables under the key ``<attribution>|<identity>|
<affiliation>|<rule>#<filter>``, aligned to the names of the rule; every other part of the bundle
uses the ``all`` rows. The type mix of each subsystem (``type_mix``, units of ``FULL_ATTRIBUTION``
per file type, ``tables/filetypes.parquet``) is in the bundle too.

Page size (at most ``MAX_BYTES``): the page leaves out the attributions of ``SKIP_ATTRIBUTIONS``
(``git-blame-lines-plain``; ``--skip-attribution none`` keeps them) and the subsystem rules of
``SKIP_RULES`` (``top-dir-2``, ``pilone-meirelles-2026``; ``--skip-rule none`` keeps them). With
``--lazy-sweep`` the expert-rule sweep of each release is a block of its own (``script.kota-sweep``),
which the page decompresses only when the expert rule is not the default or the Expert rule page
opens; the main bundle then keeps the expert rules of each key only. The patch flow of each
release (tables, the diagram data of ``kota.site.flowview``) is always a block of its own
(``script.kota-patchflow``, with the gitdm ``treeplot`` image of ``kota.site.gitdm``), decompressed when a
page with the diagram opens. The all-time tables of ``history-views/alltime/`` (``kota.site.alltime``)
are a block of their own too (``script.kota-alltime``), decompressed when the History page or a
subsystem page opens. A release to compare with
(``--compare``, or a ``--release`` after the first) has firm units of ``FULL_ATTRIBUTION`` (all
files) only, no organization or MAINTAINERS section tables and, without ``--compare-history``,
no history views.

Build time: the bundle field ``built`` is the time of the build, or the time that
``KOTA_SOURCE_DATE_EPOCH`` gives (seconds since 1970, UTC). With ``KOTA_SOURCE_DATE_EPOCH`` set,
the same tables give the same bytes. The build does not read ``SOURCE_DATE_EPOCH``: ``devenv
shell`` always sets it to 1980-01-01.

    python -m kota.site.build --release v7.3 --compare v7.2 --out ~/Projects/kota-work/site/kota-explorer-v7.3.html
    python -m kota.site.build --release v7.3 --compare v7.2 --skip-attribution none --lazy-sweep --out ...
"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import logging
import math
import os
import re
import subprocess
import sys
from fractions import Fraction
import time
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from kota import __version__
from kota.adapters.base import NON_FIRMS
from kota.metrics.core import EXPERT_THRESHOLD, SHARE_RULE
from kota.metrics.position import exact_values, ranks

from kota.site import content
from kota.site.alltime import alltime_view
from kota.site.flowview import flow_view
from kota.site.gitdm import gitdm_view
from kota.site.rules import rule_example, rule_stats

log = logging.getLogger("kota.site")

HERE = Path(__file__).resolve().parent
KOTA_REPO = HERE.parents[1]
VENDOR = HERE / "vendor"
VENDOR_FILES = ("vega-5.30.0.min.js", "vega-lite-5.21.0.min.js", "vega-embed-6.26.0.min.js")
VENDOR_LICENSES = ("LICENSE-vega.txt", "LICENSE-vega-lite.txt", "LICENSE-vega-embed.txt")
SCHEMA = 2
KEYS = ("attribution", "identity", "affiliation")
CURVE_FLOOR = 20_000
CURVE_BINS = 50
CURVE_EXACT = 10
ORG_SUBSYSTEMS = 25
ORG_RECENT = 10
MAX_BYTES = 20_000_000
MIN_MEM_GB = 4.0
PERSON_ID = re.compile(r"[0-9a-f]{16}")
ROBOTS = '<meta name="robots" content="noindex, nofollow">\n'
ORG_TABLES = ("org_summary", "org_activity", "org_recent")
UNSAFE_COLUMNS = ("holder", "email", "author", "name_raw", "person_id")
KERNEL = "(all)"
SUB_COLS = ["files", "units", "p_holders", "f_holders", "f_units", "coverage", "p_tf", "f_tf", "pony",
            "f_ef", "p_hhi", "f_hhi", "p_gini", "f_gini", "p_eff", "f_eff", "p_major", "f_major",
            "p_cr1", "p_cr4", "p_cr10", "f_cr1", "f_cr4", "f_cr10"]
PSEUDO_COLS = ["x_" + n.replace("-", "_") for n in sorted(NON_FIRMS)]
CR_K = (1, 4, 10)
RANK_COLS = ["p_tf", "f_tf", "pony", "f_ef", "p_major", "f_major", "p_hhi", "f_hhi", "p_eff", "f_eff",
             "p_gini", "f_gini", "p_cr1", "p_cr4", "p_cr10", "f_cr1", "f_cr4", "f_cr10", "coverage"]
HISTORY_RULES = ("maintainers-section", "maintainers-list", "top-dir-2")
FULL_ATTRIBUTION = "cregit-tokens"
SELF_REVIEW = ("Reviewed-by", "Acked-by")
MAX_SVG = 2 * 1024 * 1024
PATCHFLOW_ROWS = 20_000
ALL_UNITS = "all"
SKIP_ATTRIBUTIONS = ("git-blame-lines-plain",)
SKIP_RULES = ("top-dir-2", "pilone-meirelles-2026")


class BuildError(RuntimeError):
    pass


def default_roots() -> list[Path]:
    roots = [Path(p) for p in os.environ.get("KOTA_RUNS_ROOT", "").split(os.pathsep) if p]
    home = Path.home()
    return roots + [home / "Projects" / "kota-work" / "runs", home / "Projects" / "kota" / "runs"]


def find_run(tag: str, roots: list[Path]) -> Path:
    for root in roots:
        if (Path(root) / tag).is_dir():
            return Path(root) / tag
    raise BuildError(f"no run directory {tag!r} under {[str(r) for r in roots]}")


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _paths(paths: list[Path]) -> str:
    return "[" + ", ".join(_lit(p) for p in paths) + "]"


def _rel(path: Path, run: Path) -> str:
    try:
        return f"runs/{run.name}/{Path(path).relative_to(run)}"
    except ValueError:
        return Path(path).name


def measure_sources(run: Path) -> dict:
    """The metrics, holders and files tables of a run and a label of where they come from."""
    tables = run / "tables"
    if (tables / "metrics.parquet").is_file():
        out = {"source": "published tables", "metrics": [tables / "metrics.parquet"],
               "holders": [tables / "holders.parquet"] if (tables / "holders.parquet").is_file() else [],
               "files": [tables / "files.parquet"] if (tables / "files.parquet").is_file() else []}
        extra = tables / "extra"
        for t in ("metrics", "holders", "files"):
            if (extra / f"{t}.parquet").is_file():
                out[t].append(extra / f"{t}.parquet")
        return out
    for label, pattern in (("measure step", "measure/*/*/*/metrics.parquet"),
                           ("expert-rule sweep", "sweep/measure/*/*/*/metrics.parquet"),
                           ("single runs", "*+*/metrics.parquet")):
        metrics = sorted(run.glob(pattern))
        if metrics:
            return {"source": label, "metrics": metrics,
                    "holders": [m.with_name("holders.parquet") for m in metrics
                                if m.with_name("holders.parquet").is_file()],
                    "files": [m.with_name("files.parquet") for m in metrics
                              if m.with_name("files.parquet").is_file()]}
    raise BuildError(f"no metrics.parquet in {run}")


def connect(memory_limit: str) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    tmp = Path.home() / ".cache" / "kota-site" / "duckdb-tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    con.execute(f"SET memory_limit={_lit(memory_limit)}")
    con.execute("SET threads=2")
    con.execute(f"SET temp_directory={_lit(tmp)}")
    con.execute("SET preserve_insertion_order=false")
    return con


def _columns(con, view: str) -> list[str]:
    return [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {view}").fetchall()]


def _rows(con, sql: str, params: list | None = None) -> list[dict]:
    cur = con.execute(sql, params or [])
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _num(v, digits: int = 4):
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return float(f"{v:.{digits}g}")
    return v


def columnar(rows: list[dict], cols: list[str] | None = None) -> dict:
    cols = cols or (list(rows[0]) if rows else [])
    return {c: [_num(r.get(c)) for r in rows] for c in cols}


def _key(*parts: str) -> str:
    return "|".join(parts)


def _default_filter(cols: list[str]) -> str:
    if "expert_rule" not in cols:
        return "TRUE"
    return (f"coalesce(expert_rule, {_lit(SHARE_RULE)}) = {_lit(SHARE_RULE)} "
            f"AND abs(coalesce(tau, {EXPERT_THRESHOLD}) - {EXPERT_THRESHOLD}) < 1e-9")


def wait_for_memory(min_gb: float, timeout_s: float = 1800) -> None:
    start = time.time()
    while True:
        avail = 0.0
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                avail = int(line.split()[1]) / 1024 / 1024
        if avail >= min_gb or time.time() - start > timeout_s:
            if avail < min_gb:
                log.warning("MemAvailable %.1f GB is below %.1f GB; going on", avail, min_gb)
            return
        log.info("MemAvailable %.1f GB < %.1f GB; waiting", avail, min_gb)
        time.sleep(30)


def person_ids(con) -> set[str]:
    """Every person holder id of the attached holders tables."""
    return {r[0] for r in con.execute(
        "SELECT DISTINCT holder FROM h WHERE layer = 'person'").fetchall() if r[0]}


def _whole(cols) -> str:
    """SQL: true for a row of the whole history (no date window)."""
    return f"coalesce(date_window, {_lit(ALL_UNITS)}) = {_lit(ALL_UNITS)}" if "date_window" in cols else "TRUE"


def _all_units(con, src: str) -> str:
    """``src`` (a ``read_parquet`` call) without the rows of a unit filter or a date window."""
    cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()}
    if "unit_filter" not in cols:
        return f"(SELECT * FROM {src} WHERE {_whole(cols)})"
    return f"(SELECT * FROM {src} WHERE coalesce(unit_filter, {_lit(ALL_UNITS)}) = {_lit(ALL_UNITS)} AND {_whole(cols)})"


def _has(con, view: str) -> bool:
    try:
        con.execute(f"SELECT 1 FROM {view} LIMIT 1")
        return True
    except duckdb.Error:
        return False


# ---------- subsystems ----------

def subsystem_names(con) -> dict[str, list[str]]:
    """The subsystem names of each rule (all combinations), sorted; ``(all)`` is left out."""
    out: dict[str, list[str]] = {}
    for rule, name in con.execute(f"SELECT DISTINCT subsystem_rule, subsystem FROM mdef "
                                  f"WHERE subsystem <> {_lit(KERNEL)} ORDER BY 1, 2").fetchall():
        out.setdefault(rule, []).append(name)
    return out


def subsystem_tables(con, names: dict[str, list[str]], suffix: str = "") -> tuple[dict, dict]:
    """Per combination and rule: the columns of ``SUB_COLS`` aligned to ``names[rule]`` and the
    kernel-wide ``(all)`` row. ``suffix`` ends every key (``#code`` for a unit filter).

    Each column ``c`` of ``RANK_COLS`` also has ``rk_<c>``: the rank of each subsystem among all
    subsystems of the rule in the key (``kota.metrics.position``, rank 1 = highest value, ties
    share a rank). The ranks compare exact values: integer counts, HHI, effective holders,
    Gini and CR-k from integer unit sums, and the firm coverage from integer units. A subsystem with no holder on a layer has no rank."""
    keys = ", ".join(f"p.{k}" for k in KEYS)
    join = " AND ".join(f"p.{k} = f.{k}" for k in (*KEYS, "subsystem_rule", "subsystem"))
    rows = _rows(con, f"""
        SELECT {keys}, p.subsystem_rule AS rule, p.subsystem AS name, p.files,
               p.units_all AS units, p.holders_kept AS p_holders, f.holders_kept AS f_holders,
               f.units_kept AS f_units, f.units_all AS x_f_units_all, f.coverage, p.truck_factor AS p_tf, f.truck_factor AS f_tf,
               p.elephant_factor AS pony, f.elephant_factor AS f_ef, p.hhi AS p_hhi, f.hhi AS f_hhi,
               p.gini AS p_gini, f.gini AS f_gini, p.effective_holders AS p_eff,
               f.effective_holders AS f_eff, p.major_owners AS p_major, f.major_owners AS f_major
        FROM (SELECT * FROM mdef WHERE layer = 'person') p
        JOIN (SELECT * FROM mdef WHERE layer = 'firm') f ON {join}""")
    cr = {}
    pseudo = {}
    if _has(con, "h"):
        for r in _rows(con, f"""
            WITH r AS (
              SELECT {', '.join(KEYS)}, subsystem_rule, subsystem, layer,
                     CASE WHEN layer = 'firm' THEN share_firm ELSE share END AS s,
                     CAST(units AS HUGEINT) AS u,
                     row_number() OVER (PARTITION BY {', '.join(KEYS)}, subsystem_rule, subsystem, layer
                                        ORDER BY units DESC, holder) AS rk,
                     row_number() OVER (PARTITION BY {', '.join(KEYS)}, subsystem_rule, subsystem, layer
                                        ORDER BY units, holder) AS ra
              FROM h WHERE units > 0 AND (layer = 'person' OR share_firm IS NOT NULL))
            SELECT {', '.join(KEYS)}, subsystem_rule, subsystem, layer,
                   sum(s) FILTER (rk <= 1) AS cr1, sum(s) FILTER (rk <= 4) AS cr4,
                   sum(s) FILTER (rk <= 10) AS cr10,
                   count(*) AS x_n, sum(u) AS x_total, sum(u * u) AS x_sum_sq, sum(ra * u) AS x_weighted,
                   {', '.join(f'coalesce(sum(u) FILTER (rk <= {k}), 0) AS x_top{k}' for k in CR_K)}
            FROM r GROUP BY ALL"""):
            cr[(r["attribution"], r["identity"], r["affiliation"], r["subsystem_rule"],
                r["subsystem"], r["layer"])] = r
        for r in _rows(con, f"""
            SELECT {', '.join(KEYS)}, subsystem_rule, subsystem, holder, share FROM h
            WHERE layer = 'firm' AND holder IN ({', '.join(_lit(x) for x in sorted(NON_FIRMS))})"""):
            pseudo.setdefault((r["attribution"], r["identity"], r["affiliation"], r["subsystem_rule"],
                               r["subsystem"]), {})[r["holder"]] = r["share"]
    index = {rule: {n: i for i, n in enumerate(ns)} for rule, ns in names.items()}
    cols = SUB_COLS + PSEUDO_COLS
    out: dict[str, dict] = {}
    kernel: dict[str, dict] = {}
    exact: dict[str, dict] = {}
    for r in rows:
        k = (r["attribution"], r["identity"], r["affiliation"], r["rule"], r["name"])
        for layer, src in (("p", cr.get((*k, "person"), {})), ("f", cr.get((*k, "firm"), {}))):
            for c in ("cr1", "cr4", "cr10"):
                r[f"{layer}_{c}"] = src.get(c)
        ps = pseudo.get(k, {})
        for name in sorted(NON_FIRMS):
            r["x_" + name.replace("-", "_")] = ps.get(name, 0.0) if cr else None
        key = _key(r["attribution"], r["identity"], r["affiliation"], r["rule"]) + suffix
        if r["name"] == KERNEL:
            kernel[key] = {c: _num(r.get(c), 6) for c in cols}
            continue
        if r["name"] not in index.get(r["rule"], {}):
            continue
        n = len(names[r["rule"]])
        t = out.setdefault(key, {c: [None] * n for c in cols})
        i = index[r["rule"]][r["name"]]
        for c in cols:
            t[c][i] = _num(r.get(c), 3)
        ex = exact.setdefault(key, {c: [None] * n for c in RANK_COLS})
        for layer, src in (("p", cr.get((*k, "person"))), ("f", cr.get((*k, "firm")))):
            for c, v in exact_measures(r, layer, src).items():
                ex[c][i] = v
    for key, ex in exact.items():
        for c in RANK_COLS:
            out[key]["rk_" + c] = ranks(ex[c])
    return out, kernel


def exact_measures(r: dict, layer: str, src: dict | None) -> dict:
    """The exact value of each measure of ``RANK_COLS`` of one layer (``p`` or ``f``) of a row:
    the integer counts as they are, the share measures from the integer unit sums of ``src``, and
    on the firm layer the firm coverage as firm units / all units of the firm layer. A layer with
    no holder has no value."""
    holders = r.get(f"{layer}_holders")
    if not isinstance(holders, int) or holders <= 0:
        return {}
    ints = {"p": ("p_tf", "pony", "p_major"), "f": ("f_tf", "f_ef", "f_major")}[layer]
    out = {c: r[c] for c in ints if _int(r.get(c))}
    vals = None if not src else exact_values(
        src["x_n"], src["x_total"], src["x_sum_sq"], src["x_weighted"],
        {k: src[f"x_top{k}"] for k in CR_K})
    for m, v in (vals or {}).items():
        out[f"{layer}_{m}"] = v
    if layer == "f" and _int(r.get("f_units")) and _int(r.get("x_f_units_all")) and r["x_f_units_all"] > 0:
        out["coverage"] = Fraction(r["f_units"], r["x_f_units_all"])
    return out


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def firm_units(con, names: dict[str, list[str]], ids: dict[str, int] | None = None,
               suffix: str = "", full_only: bool = False) -> tuple[list[str], dict]:
    """Per combination and rule, aligned to ``names[rule]``: ``[firm, units, firm, units, ...]``
    for every firm with units (largest first), firms as indices into the returned id list.
    Pseudo holders are left out; their shares are the ``x_*`` columns of the subsystem table.
    The ``-parent`` affiliations have this table for ``FULL_ATTRIBUTION`` only (page size). The
    firm top-k and Lorenz curves come from this table in the page. ``ids`` extends an earlier
    firm id list; ``suffix`` ends every key; ``full_only`` keeps ``FULL_ATTRIBUTION`` alone (the
    unit-filter rows, for the page size)."""
    if not _has(con, "h"):
        return [], {}
    rows = con.execute(f"""
        SELECT {', '.join(KEYS)}, subsystem_rule, subsystem, holder, units FROM h
        WHERE layer = 'firm' AND share_firm IS NOT NULL AND units > 0
              AND subsystem <> {_lit(KERNEL)}
              AND (affiliation NOT LIKE '%-parent' OR attribution = {_lit(FULL_ATTRIBUTION)})
              {f"AND attribution = {_lit(FULL_ATTRIBUTION)}" if full_only else ""}
        ORDER BY {', '.join(KEYS)}, subsystem_rule, subsystem, units DESC, holder""").fetchall()
    index = {rule: {n: i for i, n in enumerate(ns)} for rule, ns in names.items()}
    ids = {} if ids is None else ids
    out: dict[str, list] = {}
    for a, i, f, rule, sub, holder, units in rows:
        if sub not in index.get(rule, {}):
            continue
        key = _key(a, i, f, rule) + suffix
        lst = out.get(key)
        if lst is None:
            lst = out[key] = [[] for _ in names[rule]]
        lst[index[rule][sub]].extend([ids.setdefault(holder, len(ids)), int(units)])
    return list(ids), out


def overlap(con, sources: dict) -> dict:
    """Per rule: files with units, files in more than one subsystem and their share of the units
    (first attribution and affiliation of the files tables)."""
    if not sources["files"]:
        return {}
    rows = con.execute(f"""
        WITH f AS (SELECT * FROM {_all_units(con, f"read_parquet({_paths(sources['files'])}, union_by_name = true)")}),
        one AS (SELECT min(attribution) AS a FROM f),
        pick AS (SELECT f.* FROM f, one WHERE f.attribution = one.a
                 AND f.affiliation = (SELECT min(affiliation) FROM f WHERE attribution = one.a))
        SELECT subsystem_rule, attribution, count(*) FILTER (len(subsystems) > 0),
               count(*) FILTER (len(subsystems) > 1),
               sum(units) FILTER (len(subsystems) > 1) / nullif(sum(units) FILTER (len(subsystems) > 0), 0),
               count(*) FILTER (len(subsystems) = 0)
        FROM pick GROUP BY ALL""").fetchall()
    return {rule: {"attribution": a, "files": int(n or 0), "multi_files": int(m or 0),
                   "multi_units_share": _num(s or 0.0), "no_subsystem_files": int(z or 0)}
            for rule, a, n, m, s, z in rows}


def unit_filter_tables(con, names: dict[str, list[str]], ids: dict[str, int], subs: dict, kernel: dict,
                       firms: dict, firm_rows: bool = True) -> list[str]:
    """Add the subsystem, kernel and firm-unit tables of every unit filter of ``m_src`` to
    ``subs``, ``kernel`` and ``firms`` (keys end in ``#<filter>``); return the filters. The views
    ``mdef`` and ``h`` are the ``all`` rows again afterwards."""
    if "unit_filter" not in _columns(con, "m_src"):
        return []
    whole = _whole(_columns(con, "m_src"))
    filters = [r[0] for r in con.execute(
        f"SELECT DISTINCT unit_filter FROM m_src WHERE unit_filter <> {_lit(ALL_UNITS)} AND {whole} ORDER BY 1").fetchall()]
    has_h = _has(con, "h_src") and "unit_filter" in _columns(con, "h_src")
    default = _default_filter(_columns(con, "m_src"))
    try:
        for f in filters:
            con.execute(f"CREATE OR REPLACE VIEW mdef AS SELECT * FROM m_src WHERE unit_filter = {_lit(f)} AND {whole} AND {default}")
            if has_h:
                con.execute(f"CREATE OR REPLACE VIEW h AS SELECT * FROM h_src WHERE unit_filter = {_lit(f)} "
                            f"AND {_whole(_columns(con, 'h_src'))}")
            s, k = subsystem_tables(con, names, "#" + f)
            subs.update(s)
            kernel.update(k)
            if has_h and firm_rows:
                firms.update(firm_units(con, names, ids, "#" + f, full_only=True)[1])
    finally:
        con.execute(f"CREATE OR REPLACE VIEW mdef AS SELECT * FROM m WHERE {_default_filter(_columns(con, 'm'))}")
        if has_h:
            con.execute(f"CREATE OR REPLACE VIEW h AS SELECT * FROM {_all_units(con, 'h_src')}")
    return filters


def date_window_tables(con, names: dict[str, list[str]], subs: dict, kernel: dict) -> list[dict]:
    """Add the subsystem and kernel tables of every date window of ``m_src`` (``kota.stages.date_window``)
    to ``subs`` and ``kernel``: the keys end in ``@<window>``, after ``#<filter>`` for the rows of a
    unit filter. Return the windows (name, start, end), sorted by name. The firm units, the person
    curves and the expert-rule sweep of a window are not in the page (page size). The views
    ``mdef`` and ``h`` are the rows of the whole history and all files again afterwards."""
    from kota.datewindow import date_window

    cols = _columns(con, "m_src")
    if "date_window" not in cols:
        return []
    uf = f"coalesce(unit_filter, {_lit(ALL_UNITS)})" if "unit_filter" in cols else _lit(ALL_UNITS)
    pairs = con.execute(f"SELECT DISTINCT {uf}, date_window FROM m_src WHERE date_window <> {_lit(ALL_UNITS)} "
                        "ORDER BY 2, 1").fetchall()
    has_h = _has(con, "h_src") and "date_window" in _columns(con, "h_src")
    huf = ("coalesce(unit_filter, " + _lit(ALL_UNITS) + ")") if has_h and "unit_filter" in _columns(con, "h_src") \
        else _lit(ALL_UNITS)
    default = _default_filter(cols)
    try:
        for f, w in pairs:
            con.execute(f"CREATE OR REPLACE VIEW mdef AS SELECT * FROM m_src WHERE {uf} = {_lit(f)} "
                        f"AND date_window = {_lit(w)} AND {default}")
            if has_h:
                con.execute(f"CREATE OR REPLACE VIEW h AS SELECT * FROM h_src WHERE {huf} = {_lit(f)} "
                            f"AND date_window = {_lit(w)}")
            elif _has(con, "h_src"):
                con.execute("CREATE OR REPLACE VIEW h AS SELECT * FROM h_src WHERE FALSE")
            s, k = subsystem_tables(con, names, ("" if f == ALL_UNITS else "#" + f) + "@" + w)
            subs.update(s)
            kernel.update(k)
    finally:
        con.execute(f"CREATE OR REPLACE VIEW mdef AS SELECT * FROM m WHERE {_default_filter(_columns(con, 'm'))}")
        if _has(con, "h_src"):
            con.execute(f"CREATE OR REPLACE VIEW h AS SELECT * FROM {_all_units(con, 'h_src')}")
    out = []
    for w in sorted({w for _, w in pairs}):
        dw = date_window(w)
        out.append({"name": w, "start": dw.start.isoformat() if dw.start else None,
                    "end": dw.end.isoformat() if dw.end else None})
    return out


def type_mix(con, run: Path, sources: dict, names: dict[str, list[str]]) -> dict | None:
    """Per rule, aligned to ``names[rule]``: ``[type, units, type, units, ...]`` (largest first,
    types as indices into ``types``) of the ``FULL_ATTRIBUTION`` units of each subsystem."""
    ft = run / "tables" / "filetypes.parquet"
    if not ft.is_file() or not sources["files"]:
        return None
    src = _all_units(con, f"read_parquet({_paths(sources['files'])}, union_by_name = true)")
    rows = con.execute(f"""
        WITH f AS (SELECT * FROM {src} WHERE attribution = {_lit(FULL_ATTRIBUTION)}),
        one AS (SELECT DISTINCT subsystem_rule, path, subsystems, units FROM f
                WHERE affiliation = (SELECT min(affiliation) FROM f)),
        s AS (SELECT subsystem_rule, unnest(subsystems) AS subsystem, path, units FROM one)
        SELECT s.subsystem_rule, s.subsystem, t.filetype, sum(s.units)::BIGINT AS units
        FROM s JOIN read_parquet({_lit(ft)}) t USING (path)
        GROUP BY ALL ORDER BY 1, 2, 4 DESC, 3""").fetchall()
    if not rows:
        return None
    from kota.filetypes import TYPES

    types = list(TYPES)
    index = {rule: {n: i for i, n in enumerate(ns)} for rule, ns in names.items()}
    mix: dict[str, list] = {}
    for rule, sub, t, units in rows:
        i = index.get(rule, {}).get(sub)
        if i is None or not units:
            continue
        if t not in types:
            types.append(t)
        lst = mix.setdefault(rule, [[] for _ in names[rule]])
        lst[i].extend([types.index(t), int(units)])
    return {"mix": mix, "types": types, "source": _rel(ft, run)}


def curves(con, floor: int, names: dict[str, list[str]], lite: bool = False) -> tuple[dict, dict]:
    """Top-k points (log-spaced k) per subsystem with units >= floor, persons only (the firm
    curves come from ``firm_units`` in the page), keyed by the index into ``names[rule]``
    (``all`` for the kernel). ``lite``: ``FULL_ATTRIBUTION`` only."""
    if not _has(con, "h"):
        return {}, {}
    part = f"{', '.join(KEYS)}, subsystem_rule, subsystem, layer"
    rows = con.execute(f"""
        WITH big AS (
          SELECT DISTINCT {', '.join(KEYS)}, subsystem_rule, subsystem FROM mdef
          WHERE layer = 'person' AND (units_all >= {int(floor)} OR subsystem = {_lit(KERNEL)})),
        firstaff AS (SELECT identity, min(affiliation) AS affiliation FROM mdef GROUP BY identity),
        hh AS (
          SELECT h.* FROM h JOIN big USING ({', '.join(KEYS)}, subsystem_rule, subsystem)
          JOIN firstaff fa ON fa.identity = h.identity
          WHERE h.units > 0 AND h.layer = 'person' AND h.affiliation = fa.affiliation
                AND (h.attribution = {_lit(FULL_ATTRIBUTION)} OR NOT {bool(lite)})),
        r AS (
          SELECT {part},
                 row_number() OVER (PARTITION BY {part} ORDER BY units DESC, holder) AS rk,
                 count(*) OVER (PARTITION BY {part}) AS n,
                 sum(units) OVER (PARTITION BY {part} ORDER BY units DESC, holder
                                  ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cum,
                 sum(units) OVER (PARTITION BY {part}) AS tot
          FROM hh)
        SELECT {part}, rk, n, cum / tot AS s FROM r
        WHERE CASE WHEN rk <= {CURVE_EXACT} OR rk = n THEN TRUE
                   ELSE floor(ln(rk) / ln(n) * {CURVE_BINS}) <> floor(ln(rk - 1) / ln(n) * {CURVE_BINS}) END
        ORDER BY {part}, rk""").fetchall()
    index = {rule: {n: str(i) for i, n in enumerate(ns)} for rule, ns in names.items()}
    persons: dict[str, dict] = {}
    firms: dict[str, dict] = {}
    for a, i, f, rule, sub, layer, rk, n, s in rows:
        sk = "all" if sub == KERNEL else index.get(rule, {}).get(sub)
        if sk is None:
            continue
        key = _key(a, i, rule) if layer == "person" else _key(a, i, f, rule)
        store = persons if layer == "person" else firms
        cur = store.setdefault(key, {}).setdefault(sk, {"n": n, "k": [], "s": []})
        cur["k"].append(rk)
        cur["s"].append(round(s * 10000))
    return persons, firms


def expert_sweep(con, names: dict[str, list[str]]) -> tuple[dict, list[dict]]:
    if not _has(con, "sw"):
        return {}, []
    cols = _columns(con, "sw")
    if "expert_rule" not in cols:
        return {}, []
    uf = f"coalesce(unit_filter, {_lit(ALL_UNITS)})" if "unit_filter" in cols else _lit(ALL_UNITS)
    rows = con.execute(f"""
        SELECT {', '.join(KEYS)}, subsystem_rule, {uf} AS uf, subsystem, layer, expert_rule, tau, truck_factor
        FROM sw ORDER BY ALL""").fetchall()
    by: dict[str, dict] = {}
    rule_of: dict[str, str] = {}
    for a, i, f, rule, flt, sub, layer, er, tau, tf in rows:
        label = f"{er} {tau:g}" if tau is not None else er
        key = _key(a, i, f, rule) + ("" if flt == ALL_UNITS else f"#{flt}")
        rule_of[key] = rule
        d = by.setdefault(key, {})
        d.setdefault((er, tau if tau is not None else 9.0, label), {}).setdefault(layer, {})[sub] = tf
    out = {}
    for key, experts in by.items():
        ns = names.get(rule_of[key], [])
        order = sorted(experts, key=lambda e: (e[0] != SHARE_RULE, e[1]))
        out[key] = {"experts": [e[2] for e in order],
                    "rule": [e[0] for e in order],
                    "tau": [None if e[0] != SHARE_RULE else e[1] for e in order],
                    "p_tf": [[experts[e].get("person", {}).get(n) for n in ns] for e in order],
                    "f_tf": [[experts[e].get("firm", {}).get(n) for n in ns] for e in order]}
    kernel = _rows(con, f"""
        WITH k AS (
          SELECT {', '.join(KEYS)}, {uf} AS unit_filter, expert_rule, tau, layer, truck_factor, files, holders_kept,
                 row_number() OVER (PARTITION BY {', '.join(KEYS)}, {uf}, expert_rule, tau, layer
                                    ORDER BY subsystem_rule) AS rn
          FROM sw WHERE subsystem = {_lit(KERNEL)})
        SELECT {', '.join(KEYS)}, unit_filter, expert_rule, tau, layer, truck_factor, files, holders_kept
        FROM k WHERE rn = 1
        ORDER BY {', '.join(KEYS)}, unit_filter, expert_rule <> {_lit(SHARE_RULE)}, tau, layer DESC""")
    return out, [{k: _num(v) for k, v in r.items()} for r in kernel]


def pack_sweep(sweep: dict, subs: dict) -> dict:
    """The sweep of a lazy block: per key, ``keep`` (the indices into ``experts`` it holds) and
    ``v``, the person-TF and firm-TF of each kept expert rule, subsystem by subsystem
    (``[p, f, p, f, ...]`` for the first subsystem, then the next). The default rule is left out
    where its values are those of the subsystem table of the key (``p_tf``, ``f_tf``)."""
    default = f"{SHARE_RULE} {EXPERT_THRESHOLD:g}"
    out = {}
    for key, v in sweep.items():
        d = v["experts"].index(default) if default in v["experts"] else -1
        t = subs.get(key, {})
        same = d >= 0 and v["p_tf"][d] == t.get("p_tf") and v["f_tf"][d] == t.get("f_tf")
        keep = [e for e in range(len(v["experts"])) if not (same and e == d)]
        n = len(v["p_tf"][0]) if v["p_tf"] else 0
        out[key] = {"keep": keep, "v": [x for i in range(n) for e in keep for x in (v["p_tf"][e][i], v["f_tf"][e][i])]}
    return out


def tree_tables(con, run: Path) -> tuple[dict, list[str]]:
    paths = sorted((run / "tables").glob("tree-*.parquet"))
    out: dict[str, dict] = {}
    for p in paths:
        rows = _rows(con, f"SELECT * FROM read_parquet({_lit(p)}) ORDER BY depth, node")
        if not rows:
            continue
        r0 = rows[0]
        cols = ["node", "depth", "parent", "units", "person_holders", "firm_holders", "person_pf",
                "firm_pf", "person_pf_class", "firm_pf_class", "firm_coverage", "top_firm",
                "top_firm_share"]
        out[_key(r0["attribution"], r0["identity"], r0["affiliation"])] = columnar(
            rows, [c for c in cols if c in r0])
    return out, [_rel(p, run) for p in paths]


def _git(mirror: Path, *args: str) -> str:
    return subprocess.run(["git", "--git-dir", str(mirror), *args], check=True,
                          capture_output=True, text=True, errors="replace").stdout


def release_commit(run: Path, mirror: Path | None) -> str | None:
    tok = run / "tokens" / "kota-tokens.json"
    if tok.is_file():
        try:
            return json.loads(tok.read_text()).get("commit")
        except (OSError, ValueError):
            pass
    if mirror and mirror.is_dir():
        for ref in (f"refs/tags/{run.name}^{{commit}}", run.name.removeprefix("tip-") + "^{commit}"):
            try:
                return _git(mirror, "rev-parse", "--verify", ref).strip()
            except subprocess.CalledProcessError:
                continue
    return None


def community_map(con, run: Path, sources: dict, commit: str | None, mirror: Path | None) -> dict:
    """maintainers-list community -> maintainers-section sections, weighted by units."""
    if sources["files"]:
        src = _all_units(con, f"read_parquet({_paths(sources['files'])}, union_by_name=true)")
        con.execute(f"CREATE OR REPLACE VIEW ff AS SELECT * FROM {src}")
        rows = con.execute("""
            WITH f AS (SELECT DISTINCT attribution, subsystem_rule, path, subsystems, units FROM ff
                       WHERE subsystem_rule IN ('maintainers-list', 'maintainers-section')),
            a AS (SELECT attribution, path, units, unnest(subsystems) AS c FROM f WHERE subsystem_rule = 'maintainers-list'),
            b AS (SELECT attribution, path, unnest(subsystems) AS s FROM f WHERE subsystem_rule = 'maintainers-section')
            SELECT a.attribution, c, s, sum(units) FROM a JOIN b USING (attribution, path)
            GROUP BY ALL ORDER BY 1, 2, 4 DESC, 3""").fetchall()
        if rows:
            first = rows[0][0]
            out: dict[str, list] = {}
            for attr, c, s, u in rows:
                if attr == first:
                    out.setdefault(c, []).append([s, int(u)])
            return {"source": f"files table ({first})", "map": out}
    units = run / "units" / "cregit-tokens.parquet"
    if not (commit and mirror and mirror.is_dir() and units.is_file()):
        return {"source": None, "map": {}}
    from kota.adapters.subsystem import MaintainersListAdapter, MaintainersSectionAdapter

    try:
        text = _git(mirror, "show", f"{commit}:MAINTAINERS")
        files = _git(mirror, "ls-tree", "-r", "--name-only", commit).splitlines()
    except subprocess.CalledProcessError as exc:
        log.warning("no MAINTAINERS for %s: %s", commit, exc)
        return {"source": None, "map": {}}
    lists = MaintainersListAdapter(text=text, files=files)
    sections = MaintainersSectionAdapter(text=text, files=files)
    weights = con.execute(f"SELECT path, sum(count) FROM read_parquet({_lit(units)}) GROUP BY path").fetchall()
    acc: dict[tuple[str, str], int] = {}
    for path, w in weights:
        ls = lists.subsystems(path)
        if not ls:
            continue
        ss = sections.subsystems(path)
        for c in ls:
            for s in ss:
                acc[(c, s)] = acc.get((c, s), 0) + int(w)
    out = {}
    for (c, s), w in sorted(acc.items(), key=lambda kv: (kv[0][0], -kv[1], kv[0][1])):
        out.setdefault(c, []).append([s, w])
    return {"source": f"MAINTAINERS at {commit[:12]} and cregit-tokens units", "map": out}


def org_tables(con, run: Path) -> dict | None:
    root = run / "orgs"
    affs = sorted(d for d in root.glob("*") if (d / "org_summary.parquet").is_file()) if root.is_dir() else []
    if not affs:
        return None
    out: dict[str, dict] = {}
    for d in affs:
        for table in ORG_TABLES:
            p = d / f"{table}.parquet"
            if not p.is_file():
                continue
            cols = [c for c in _columns(con, f"read_parquet({_lit(p)})")
                    if c not in ("release", *KEYS) and not any(u in c.lower() for u in UNSAFE_COLUMNS)]
            sel = ", ".join(f'"{c}"' for c in cols)
            if table == "org_subsystems":
                sql = f"""SELECT attribution, identity, affiliation, {sel} FROM (
                    SELECT *, row_number() OVER (PARTITION BY attribution, identity, affiliation, org_id,
                           subsystem_rule ORDER BY tokens DESC, subsystem) AS rn
                    FROM read_parquet({_lit(p)})) WHERE rn <= {ORG_SUBSYSTEMS}"""
            elif table == "org_recent":
                sql = f"""SELECT attribution, identity, affiliation, {sel} FROM (
                    SELECT *, row_number() OVER (PARTITION BY attribution, identity, affiliation, org_id,
                           dimension ORDER BY commits DESC, area) AS rn
                    FROM read_parquet({_lit(p)})) WHERE rn <= {ORG_RECENT}"""
            else:
                sql = f"SELECT attribution, identity, affiliation, {sel} FROM read_parquet({_lit(p)})"
            rows = _rows(con, sql + " ORDER BY ALL")
            for r in rows:
                for c, v in list(r.items()):
                    if isinstance(v, (datetime,)) or hasattr(v, "isoformat"):
                        r[c] = v.isoformat()[:10]
                    elif isinstance(v, list):
                        r[c] = v
            groups: dict[str, list] = {}
            for r in rows:
                groups.setdefault(_key(r["attribution"], r["identity"], r["affiliation"]), []).append(r)
            for key, g in groups.items():
                out.setdefault(key, {})[table] = columnar(g, cols)
    stats = root / "stats.json"
    return {"tables": out, "sources": [_rel(d, run) for d in affs],
            "stats": json.loads(stats.read_text()) if stats.is_file() else None}


def section_table(con, run: Path) -> dict | None:
    """The MAINTAINERS sections of ``tables/sections.parquet``: the entry lines, the maintainers
    and reviewers (public names and e-mails of the MAINTAINERS file) and the matched files."""
    p = run / "tables" / "sections.parquet"
    if not p.is_file():
        return None
    rows = _rows(con, f"""SELECT title, line, source_url, status, entries, maintainers, reviewers,
                                 maintainer_orgs, maintainer_orgs_parent, subsystem_lists, tree_files,
                                 matched_files, matched_tokens, matched_lines
                          FROM read_parquet({_lit(p)}) ORDER BY line""")
    people = ("name", "email", "organization", "organization_parent")
    for r in rows:
        r["entries"] = [[e["tag"], e["value"]] for e in r["entries"] or []]
        for k in ("maintainers", "reviewers"):
            r[k] = [[x[c] for c in people] for x in r[k] or []]
        for k in ("maintainer_orgs", "maintainer_orgs_parent"):
            r[k] = [[x["organization"], x["maintainers"]] for x in r[k] or []]
    return {"source": _rel(p, run), "people": list(people), "table": columnar(rows)}


def run_meta(con, run: Path, sources: dict, commit: str | None) -> dict:
    tables = run / "tables"
    meta: dict = {"release": run.name, "commit": commit, "published": None, "adapters": None,
                  "config": None, "kota_version": None, "kota_commit": None}
    if (tables / "run.parquet").is_file():
        r = _rows(con, f"SELECT * FROM read_parquet({_lit(tables / 'run.parquet')})")
        if r:
            r = r[0]
            meta.update({"published": str(r.get("published")), "kota_version": r.get("kota_version"),
                         "kota_commit": r.get("kota_commit")})
            for k in ("adapters", "config"):
                try:
                    meta[k] = json.loads(r.get(k) or "null")
                except ValueError:
                    meta[k] = None
    if meta["config"]:
        meta["config"].pop("orgdb_cache", None)
    cost_paths = [tables / "cost.parquet"] if (tables / "cost.parquet").is_file() else sorted((run / "cost").glob("*.parquet"))
    for d in ("sweep/cost", "orgs/cost", "measure-extra/cost", "history-views/ages/cost",
              "history-views/activity/cost", "history-views/trailers/cost"):
        cost_paths += sorted((run / d).glob("*.parquet"))
    cost = []
    for p in cost_paths:
        cost += [{k: _num(v) for k, v in row.items()} for row in _rows(con, f"SELECT * FROM read_parquet({_lit(p)})")]
    meta["cost"] = cost
    tie = con.execute("SELECT DISTINCT tie_break FROM mdef").fetchall()
    meta["tie_break"] = [t[0] for t in tie]
    meta["default_expert"] = {"rule": SHARE_RULE, "tau": EXPERT_THRESHOLD}
    meta["sources"] = {"label": sources["source"],
                       "metrics": [_rel(p, run) for p in sources["metrics"]],
                       "holders": [_rel(p, run) for p in sources["holders"]],
                       "files": [_rel(p, run) for p in sources["files"]]}
    return meta


# ---------- history views ----------

def _idx(index: dict[str, int], sub: str) -> int | None:
    return -1 if sub == KERNEL else index.get(sub)


def _optional(con, p: Path):
    """``c(name)``: the column ``name`` of the parquet file ``p``, or NULL when an older table has no
    such column."""
    cols = set(_columns(con, f"read_parquet({_lit(p)})"))
    return lambda name: f'"{name}"' if name in cols else "NULL"


def history_views(con, run: Path, names: dict[str, list[str]], firm_ids: dict[str, int]) -> tuple[dict, list[str]]:
    """Age slices, yearly activity, trailers and self-review of ``history-views/`` per
    combination and rule, one row per subsystem (index into ``names[rule]``, -1 for the kernel).

    The integer counts that the page needs for exact positions come with the rows: the firm units
    kept and all firm units of a slice (``cu``, ``ca``), the commits of the top firm and of all
    firms of a year (``tc``, ``kc``). ``pe`` and ``fe`` are the effective holders (display only)."""
    root = run / "history-views"
    index = {rule: {n: i for i, n in enumerate(ns)} for rule, ns in names.items()}
    out: dict = {"ages": {}, "slices": {}, "activity": {}, "trailers": {}, "self_review": {},
                 "trailer_names": [], "stats": {}}
    srcs: list[str] = []
    fid = lambda x: None if x is None else firm_ids.setdefault(x, len(firm_ids))  # noqa: E731
    for p in sorted(root.glob(f"ages/*/{FULL_ATTRIBUTION}.parquet")):
        aff = p.parent.name
        srcs.append(_rel(p, run))
        opt = _optional(con, p)
        rows = con.execute(f"""
            SELECT attribution, identity, subsystem_rule, subsystem, slice_order, age_slice,
                   slice_start, slice_end,
                   max(units_all) FILTER (layer = 'person'), max(subsystem_share) FILTER (layer = 'person'),
                   max(truck_factor) FILTER (layer = 'person'), max(truck_factor) FILTER (layer = 'firm'),
                   max(pony_factor) FILTER (layer = 'person'), max(coverage) FILTER (layer = 'firm'),
                   max(top_firm) FILTER (layer = 'firm'), max(top_firm_share) FILTER (layer = 'firm'),
                   max(holders_kept) FILTER (layer = 'person'),
                   max(holders_kept) FILTER (layer = 'firm'),
                   max({opt('units_kept')}) FILTER (layer = 'firm'), max(units_all) FILTER (layer = 'firm'),
                   max({opt('effective_holders')}) FILTER (layer = 'person'),
                   max({opt('effective_holders')}) FILTER (layer = 'firm')
            FROM read_parquet({_lit(p)})
            WHERE coalesce(expert_rule, {_lit(SHARE_RULE)}) = {_lit(SHARE_RULE)}
            GROUP BY ALL ORDER BY 3, 4, 5""").fetchall()
        for (a, ident, rule, sub, so, label, s0, s1, u, sh, ptf, ftf, pony, cov, tf, tfs,
             ph, fh, cu, ca, pe, fe) in rows:
            if rule not in index:
                continue
            i = _idx(index[rule], sub)
            if i is None:
                continue
            out["slices"].setdefault(str(so), {"label": label, "start": str(s0)[:10] if s0 else None,
                                               "end": str(s1)[:10] if s1 else None})
            t = out["ages"].setdefault(_key(a, ident, aff, rule), {c: [] for c in (
                "i", "sl", "u", "sh", "ptf", "ftf", "pony", "cov", "tf", "tfs", "ph", "fh", "cu", "ca",
                "pe", "fe")})
            for c, v in zip(t, (i, so, u, sh, ptf, ftf, pony, cov, fid(tf), tfs, ph, fh, cu, ca, pe, fe)):
                t[c].append(_num(v, 3))
    for p in sorted(root.glob("activity/*/yearly.parquet")):
        aff = p.parent.name
        srcs.append(_rel(p, run))
        top = p.with_name("top_yearly.parquet")
        tops: dict = {}
        opt = _optional(con, p)
        if top.is_file():
            for ident, rule, sub, y, firm, tc in con.execute(f"""
                SELECT identity, subsystem_rule, subsystem, year(period_start), firm, {_optional(con, top)('commits')}
                FROM read_parquet({_lit(top)}) WHERE layer = 'firm' AND rank = 1""").fetchall():
                tops[(ident, rule, sub, y)] = (firm, tc)
        rows = con.execute(f"""
            SELECT identity, subsystem_rule, subsystem, year(period_start) AS y,
                   max(commits) FILTER (layer = 'person'), max(active_holders) FILTER (layer = 'person'),
                   max(active_holders) FILTER (layer = 'firm'), max(top1_share) FILTER (layer = 'firm'),
                   max({opt('commits_kept')}) FILTER (layer = 'firm')
            FROM read_parquet({_lit(p)}) GROUP BY ALL ORDER BY 2, 3, 4""").fetchall()
        for ident, rule, sub, y, c, pa, fa, f1, kc in rows:
            if rule not in index:
                continue
            i = _idx(index[rule], sub)
            if i is None:
                continue
            t = out["activity"].setdefault(_key(ident, aff, rule), {c: [] for c in (
                "i", "y", "c", "pa", "fa", "f1", "ft", "tc", "kc")})
            firm, tc = tops.get((ident, rule, sub, y), (None, None))
            for col, v in zip(t, (i, y, c, pa, fa, f1, fid(firm), tc, kc)):
                t[col].append(_num(v, 3))
    trailer_ix: dict[str, int] = {}
    for p in sorted(root.glob("trailers/*/trailer_concentration.parquet")):
        aff = p.parent.name
        srcs.append(_rel(p, run))
        opt = _optional(con, p)
        rows = con.execute(f"""
            SELECT identity, rule, subsystem, trailer,
                   max(trailers) FILTER (layer = 'person'),
                   max(holders) FILTER (layer = 'person'), max(holders) FILTER (layer = 'firm'),
                   max(elephant_factor) FILTER (layer = 'person'), max(elephant_factor) FILTER (layer = 'firm'),
                   max(top_holder) FILTER (layer = 'firm'), max(top_share) FILTER (layer = 'firm'),
                   max({opt('effective_holders')}) FILTER (layer = 'person'),
                   max({opt('effective_holders')}) FILTER (layer = 'firm')
            FROM read_parquet({_lit(p)}) GROUP BY ALL ORDER BY 2, 3, 4""").fetchall()
        for ident, rule, sub, tr, n, ph, fh, pef, fef, ftid, ftop, pe, fe in rows:
            if rule not in index:
                continue
            i = _idx(index[rule], sub)
            if i is None:
                continue
            t = out["trailers"].setdefault(_key(ident, aff, rule), {c: [] for c in (
                "i", "tr", "n", "ph", "fh", "pef", "fef", "ft", "ftop", "pe", "fe")})
            for col, v in zip(t, (i, trailer_ix.setdefault(tr, len(trailer_ix)), n, ph, fh, pef, fef,
                                  fid(ftid), ftop, pe, fe)):
                t[col].append(_num(v, 3))
        sr = p.with_name("trailer_self_review.parquet")
        if sr.is_file():
            srcs.append(_rel(sr, run))
            for ident, rule, sub, tr, reviews, own, pairs, same, share in con.execute(f"""
                SELECT identity, rule, subsystem, trailer, reviews, own_reviews, firm_pairs, same_firm,
                       self_review_share FROM read_parquet({_lit(sr)}) ORDER BY 2, 3, 4""").fetchall():
                if rule not in index:
                    continue
                i = _idx(index[rule], sub)
                if i is None:
                    continue
                t = out["self_review"].setdefault(_key(ident, aff, rule), {c: [] for c in (
                    "i", "tr", "n", "own", "pairs", "same", "share")})
                for col, v in zip(t, (i, trailer_ix.setdefault(tr, len(trailer_ix)), reviews, own, pairs,
                                      same, share)):
                    t[col].append(_num(v, 3))
    out["trailer_names"] = list(trailer_ix)
    for view in ("ages", "activity", "trailers"):
        st = root / view / "stats.json"
        if st.is_file():
            try:
                out["stats"][view] = json.loads(st.read_text())
            except ValueError:
                pass
    return out, srcs


# ---------- patch flow ----------

_SVG_DROP = re.compile(r"<script\b.*?</script\s*>|<foreignObject\b.*?</foreignObject\s*>", re.S | re.I)
_SVG_ON = re.compile(r"""\son[a-z]+\s*=\s*("[^"]*"|'[^']*')""", re.I)
_SVG_HREF = re.compile(r"""(xlink:)?href\s*=\s*("https?:[^"]*"|'https?:[^']*')""", re.I)


def clean_svg(text: str) -> str:
    """The SVG without scripts, event attributes or links to the network."""
    text = _SVG_DROP.sub("", text)
    text = re.sub(r"<\?xml[^>]*>|<!DOCTYPE[^>]*>", "", text)
    text = _SVG_ON.sub("", text)
    return _SVG_HREF.sub("", text)


def _safe_json(obj):
    if isinstance(obj, dict):
        return {k: _safe_json(v) for k, v in obj.items()
                if not any(u in str(k).lower() for u in UNSAFE_COLUMNS)}
    if isinstance(obj, list):
        return [_safe_json(v) for v in obj]
    return _num(obj, 6)


PATCHFLOW_TABLES = ("trees", "authority", "merges")
PATCHFLOW_DROP = ("commit", "merge", "parent_merge")
_HEX_ID = re.compile(r'"[0-9a-f]{16}"')


def _holds_id(v, ids: set[str]) -> bool:
    """A value that is or holds a person id: a known id, or any quoted 16-hex string."""
    if isinstance(v, str):
        return v in ids or bool(PERSON_ID.fullmatch(v)) or bool(leaked_ids(v, ids)) or bool(_HEX_ID.search(v))
    if isinstance(v, (list, dict)):
        text = json.dumps(v, default=str)
        return bool(leaked_ids(text, ids)) or bool(_HEX_ID.search(text))
    return False


FLOW_RANKED = ("top_share", "hhi", "effective_holders")
FLOW_GROUP = ("identity", "subsystem_rule", "affiliation", "hop", "layer")
FLOW_KERNEL = "(all)"


def flow_exact(row: dict) -> dict:
    """The exact top share, HHI and effective holders of one ``authority`` row, from the integer
    ``holder_patches`` and the integer patches of ``owner_shares`` (None: no exact value).

    ``owner_shares`` lists the 50 owners with the most patches, the non-firms included. The firm
    layer leaves out ``NON_FIRMS``, as the stored measures do. The top share is exact when the list
    holds a kept owner: an owner after the list has no more patches than any owner of the list.
    HHI and effective holders are exact only when the patches of the kept owners of the list sum
    to ``holder_patches``: then the list holds every kept owner. Else (the list stops at 50 owners)
    they have no exact value."""
    out = {c: None for c in FLOW_RANKED}
    total = row.get("holder_patches")
    try:
        owners = json.loads(row.get("owner_shares") or "[]")
    except (TypeError, ValueError):
        return out
    if not isinstance(total, int) or isinstance(total, bool) or total <= 0 or not isinstance(owners, list):
        return out
    drop = NON_FIRMS if row.get("layer") == "firm" else frozenset()
    kept = [x.get("patches") for x in owners if isinstance(x, dict) and x.get("holder") not in drop]
    kept = [v for v in kept if isinstance(v, int) and not isinstance(v, bool) and v > 0]
    if kept:
        out["top_share"] = Fraction(max(kept), total)
    if sum(kept) == total:
        out["hhi"] = Fraction(sum(v * v for v in kept), total * total)
        out["effective_holders"] = 1 / out["hhi"]
    return out


def flow_ranks(rows: list[dict]) -> None:
    """Adds ``rk_<column>`` for each column of ``FLOW_RANKED`` to the ``authority`` rows: the rank
    (``kota.metrics.position``, rank 1 = highest) among the rows of the same ``FLOW_GROUP`` keys,
    the kernel row left out. A row with no exact value has no rank and is not in the population."""
    groups: dict = {}
    for j, r in enumerate(rows):
        if r.get("subsystem") != FLOW_KERNEL:
            groups.setdefault(tuple(r.get(c) for c in FLOW_GROUP), []).append(j)
    exact = [flow_exact(r) for r in rows]
    for r in rows:
        for c in FLOW_RANKED:
            r["rk_" + c] = None
    for js in groups.values():
        for c in FLOW_RANKED:
            for j, k in zip(js, ranks([exact[j][c] for j in js])):
                rows[j]["rk_" + c] = k


def patchflow(con, run: Path, ids: set[str]) -> dict | None:
    """The tables, the SVG diagram and the graph size of ``patchflow/``, when it exists.

    Columns with a person id in any value (puller, owner, owner_shares, ...) are left out, as are
    commit hashes; ``authority`` gets the exact ranks of ``flow_ranks`` first, from ``owner_shares``;
    ``tree_shares`` (JSON text) becomes the 5 largest ``[tree, patches, share]``."""
    root = run / "patchflow"
    if not root.is_dir():
        return None
    out: dict = {"source": _rel(root, run), "tables": {}, "svg": None, "graph": None, "dropped": {}}
    for name in PATCHFLOW_TABLES:
        p = root / f"{name}.parquet"
        if not p.is_file():
            continue
        order = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet({_lit(p)})").fetchall()]
        cols = [c for c in order
                if c not in ("release", *PATCHFLOW_DROP) and not any(u in c.lower() for u in ("email", "person_id", "name_raw"))]
        rows = _rows(con, f"SELECT {', '.join(chr(34) + c + chr(34) for c in cols)} "
                          f"FROM read_parquet({_lit(p)}) LIMIT {PATCHFLOW_ROWS}")
        if name == "authority" and "owner_shares" in cols:
            flow_ranks(rows)
            cols += ["rk_" + c for c in FLOW_RANKED]
        bad = {c for r in rows for c, v in r.items() if _holds_id(v, ids)}
        out["dropped"][name] = sorted(bad)
        cols = [c for c in cols if c not in bad]
        for r in rows:
            for c in list(r):
                v = r[c]
                if c == "tree_shares" and isinstance(v, str):
                    try:
                        lst = json.loads(v)
                        r[c] = [[x.get("tree_id"), x.get("patches"), _num(x.get("share"), 3)] for x in lst[:5]]
                    except (ValueError, AttributeError):
                        r[c] = None
                elif hasattr(v, "isoformat"):
                    r[c] = v.isoformat()[:10]
                elif isinstance(v, (list, dict)):
                    r[c] = json.loads(json.dumps(_safe_json(v), default=str))
        out["tables"][name] = columnar(rows, cols)
    svgs = [root / f"patchflow-{run.name}.svg"] if (root / f"patchflow-{run.name}.svg").is_file() else sorted(root.glob("*.svg"))
    if svgs and svgs[0].stat().st_size <= MAX_SVG:
        out["svg"] = clean_svg(svgs[0].read_text(errors="replace"))
        out["svg_source"] = _rel(svgs[0], run)
    for p in sorted(root.glob("*.json")):
        try:
            g = json.loads(p.read_text())
        except ValueError:
            continue
        if isinstance(g, dict) and ("nodes" in g or "edges" in g):
            out["graph"] = {"nodes": len(g.get("nodes") or []), "edges": len(g.get("edges") or [])}
            out["graph_source"] = _rel(p, run)
            break
    st = root / "stats.json"
    if st.is_file():
        try:
            out["stats"] = _safe_json(json.loads(st.read_text()))
        except ValueError:
            pass
    out["gitdm"] = gitdm_view(run)
    if not (out["tables"] or out["svg"]):
        return None
    return out


def release_window(con, run: Path, ids: set[str]) -> dict | None:
    """The development statistics of the release window (``release-stats/stats.json``,
    ``kota.stages.release_stats``) with display names for its organizations."""
    p = run / "release-stats" / "stats.json"
    if not p.is_file():
        return None
    try:
        st = _safe_json(json.loads(p.read_text()))
    except ValueError:
        return None
    st.pop("wall_s", None)
    if _holds_id({k: v for k, v in st.items() if k != "commit"}, ids):
        raise BuildError(f"a person id is in {p}")
    orgs = sorted({x[0] for a in (st.get("affiliations") or {}).values() for lst in (a.get("top") or {}).values()
                   for x in lst if x and isinstance(x[0], str)})
    st["labels"] = firm_labels(con, run, orgs)
    st["source"] = _rel(p, run)
    return st


def tree_labels(con, run: Path, names: dict[str, list[str]]) -> tuple[dict, str | None]:
    """Readable names of the ``patchflow-tree`` subsystems (``kota.stages.tree_names``):
    ``{rule: {tree: [label, source, section or reason, name]}}`` for the rules and trees of the run."""
    src = run / "patchflow-tree" / "tree_names.parquet"
    if not src.is_file():
        return {}, None
    out: dict[str, dict[str, list]] = {}
    for rule, tree, lab, source, section, reason, name in con.execute(
            f"SELECT rule, tree, label, source, section, reason, name FROM read_parquet({_lit(src)})").fetchall():
        if tree in set(names.get(rule) or ()):
            out.setdefault(rule, {})[tree] = [lab, source, section or reason, name]
    return out, (_rel(src, run) if out else None)


def firm_labels(con, run: Path, ids: list[str]) -> dict[str, str]:
    """Display names of the firm ids, from ``orgs/*/org_summary.parquet``."""
    paths = sorted((run / "orgs").glob("*/org_summary.parquet"))
    if not paths:
        return {}
    want = set(ids)
    return {i: n for i, n in con.execute(f"""SELECT org_id, any_value(name) FROM read_parquet({_paths(paths)},
                union_by_name = true) WHERE name IS NOT NULL GROUP BY 1""").fetchall() if i in want and n}


def build_release(tag: str, roots: list[Path], memory_limit: str, floor: int,
                  mirror: Path | None, lite: bool = False,
                  skip: tuple[str, ...] = SKIP_ATTRIBUTIONS,
                  skip_rules: tuple[str, ...] = SKIP_RULES,
                  lazy_sweep: bool = False) -> tuple[dict, dict, set[str], dict | None, dict | None, dict | None]:
    """One release of the bundle, its history views, its person ids, with ``lazy_sweep`` its
    expert-rule sweep (the release then keeps the expert rules of each key only), its patch
    flow block and its all-time block (``kota.site.alltime``; the release then keeps a stub:
    ``{"lazy": true, ...}`` for each). ``lite``
    (a release to compare with): person curves and firm units of ``FULL_ATTRIBUTION`` (all files)
    only, and no organization or MAINTAINERS section tables (page size). ``skip``: attributions,
    ``skip_rules``: subsystem rules left out of the page."""
    run = find_run(tag, roots)
    sources = measure_sources(run)
    log.info("%s: %s (%d metrics files)", tag, sources["source"], len(sources["metrics"]))
    con = connect(memory_limit)
    try:
        keep = " AND ".join([f"attribution NOT IN ({', '.join(_lit(a) for a in skip)})"] * bool(skip)
                            + [f"subsystem_rule NOT IN ({', '.join(_lit(r) for r in skip_rules)})"] * bool(skip_rules)
                            ) or "TRUE"
        con.execute(f"CREATE VIEW m_src AS SELECT * FROM read_parquet({_paths(sources['metrics'])}, union_by_name=true) "
                    f"WHERE {keep}")
        con.execute(f"CREATE VIEW m AS SELECT * FROM {_all_units(con, 'm_src')}")
        con.execute(f"CREATE VIEW mdef AS SELECT * FROM m WHERE {_default_filter(_columns(con, 'm'))}")
        if sources["holders"]:
            con.execute(f"CREATE VIEW h_src AS SELECT * FROM read_parquet({_paths(sources['holders'])}, union_by_name=true) "
                        f"WHERE {keep}")
            con.execute(f"CREATE VIEW h AS SELECT * FROM {_all_units(con, 'h_src')}")
        sweep = run / "sweep" / "metrics.parquet"
        if sweep.is_file():
            con.execute(f"CREATE VIEW sw AS SELECT * FROM read_parquet({_lit(sweep)}, union_by_name=true) WHERE {keep}")
            sweep_src = _rel(sweep, run)
        elif "expert_rule" in _columns(con, "m") and con.execute(
                "SELECT count(DISTINCT (expert_rule, tau)) FROM m").fetchone()[0] > 1:
            con.execute("CREATE VIEW sw AS SELECT * FROM m")
            sweep_src = sources["source"]
        else:
            sweep_src = None
        ids = person_ids(con) if sources["holders"] else set()
        combos = _rows(con, f"SELECT DISTINCT {', '.join(KEYS)} FROM mdef ORDER BY ALL")
        rules = [r[0] for r in con.execute("SELECT DISTINCT subsystem_rule FROM mdef ORDER BY 1").fetchall()]
        names = subsystem_names(con)
        log.info("%s: subsystem tables", tag)
        subs, kernel = subsystem_tables(con, names)
        log.info("%s: firm units, top-k curves", tag)
        fid_map: dict[str, int] = {}
        firm_list, firms = firm_units(con, names, fid_map, full_only=lite)
        filtered = unit_filter_tables(con, names, fid_map, subs, kernel, firms, firm_rows=not lite)
        windows = date_window_tables(con, names, subs, kernel)
        firm_list = list(fid_map)
        mix = type_mix(con, run, sources, names)
        pcurves, _ = curves(con, floor, names, lite)
        log.info("%s: expert sweep, tree, community map, organizations, sections", tag)
        sweep_data, kernel_sweep = expert_sweep(con, names)
        sweep_data = {k: v for k, v in sweep_data.items() if k in subs}
        tree, tree_src = tree_tables(con, run)
        commit = release_commit(run, mirror)
        cmap = community_map(con, run, sources, commit, mirror)
        orgs = None if lite else org_tables(con, run)
        secs = None if lite else section_table(con, run)
        over = {r: v for r, v in overlap(con, sources).items() if r in names}
        log.info("%s: history views, patch flow", tag)
        fids = {f: i for i, f in enumerate(firm_list)}
        hist, hist_src = history_views(con, run, names, fids)
        alltime, alltime_src = alltime_view(con, run, names, lambda x: None if x is None else fids.setdefault(x, len(fids)))
        if alltime is not None and _holds_id(alltime, ids):
            raise BuildError(f"a person id is in the all-time block of {tag}")
        firm_list = list(fids)
        flow = patchflow(con, run, ids)
        files_sql = (_all_units(con, f"read_parquet({_paths(sources['files'])}, union_by_name = true)")
                     if sources["files"] else None)
        if flow is not None:
            log.info("%s: patch flow view", tag)
            view = flow_view(con, run, tag, names, files_sql)
            if view is not None:
                view["firm_labels"] = firm_labels(con, run, view["firms"])
                if _holds_id(view, ids):
                    raise BuildError(f"a person id is in the patch flow view of {tag}")
            flow["view"] = view
        window = release_window(con, run, ids)
        log.info("%s: rule statistics and example", tag)
        rstats = rule_stats(subs, kernel)
        example = None if lite else rule_example(con, files_sql, run, list(names))
        labels = firm_labels(con, run, firm_list)
        sub_labels, sub_labels_src = tree_labels(con, run, names)
        meta = run_meta(con, run, sources, commit)
    finally:
        con.close()
    meta["sources"].update({"sweep": sweep_src, "tree": tree_src, "community_map": cmap["source"],
                            "orgs": orgs["sources"] if orgs else None,
                            "sections": secs["source"] if secs else None,
                            "history": hist_src, "patchflow": flow["source"] if flow else None,
                            "alltime": alltime_src or None, "tree_names": sub_labels_src,
                            "unit_filters": filtered, "date_windows": [w["name"] for w in windows], "type_mix": mix["source"] if mix else None})
    flow_block = None
    if flow is not None:
        flow_block = {"schema": SCHEMA, "tag": tag, "patchflow": flow}
        v = flow.get("view") or {}
        flow = {"lazy": True, "source": flow["source"], "view": bool(v),
                "trees": len((v.get("nodes") or {}).get("id", [])), "rules": sorted(v.get("subs") or {}),
                "gitdm": bool(flow.get("gitdm"))}
    alltime_block = None
    if alltime is not None:
        alltime_block = {"schema": SCHEMA, "tag": tag, "alltime": alltime}
        alltime = {"lazy": True, "source": alltime_src, "affs": sorted(alltime["affs"]),
                   "rules": sorted({r for a in alltime["affs"].values() for r in a["rules"]})}
    full_sweep = None
    if lazy_sweep and sweep_data:
        full_sweep = {"schema": SCHEMA, "tag": tag, "packed": pack_sweep(sweep_data, subs)}
        sweep_data = {k: {c: v[c] for c in ("experts", "rule", "tau")} for k, v in sweep_data.items()}
    release = {"tag": tag, "meta": meta, "combos": combos, "rules": rules, "curve_floor": floor,
               "names": names, "subsystems": subs, "kernel": kernel, "overlap": over,
               "firm_ids": firm_list, "firm_labels": labels, "firm_units": firms, "sub_labels": sub_labels,
               "person_curves": pcurves, "lite": lite, "expert_sweep": sweep_data,
               "sweep_lazy": full_sweep is not None,
               "expert_kernel": kernel_sweep, "tree": tree, "community_map": cmap["map"], "orgs": orgs,
               "sections": secs, "patchflow": flow, "alltime": alltime, "unit_filters": filtered,
               "date_windows": windows,
               "rule_stats": rstats, "rule_example": example, "release_stats": window,
               "type_mix": mix["mix"] if mix else None, "filetypes": mix["types"] if mix else None,
               "history_views": {k: sorted(hist[k]) for k in ("ages", "activity", "trailers", "self_review")}}
    return release, hist, ids, full_sweep, flow_block, alltime_block


def kota_commit() -> str | None:
    try:
        return subprocess.run(["git", "-C", str(KOTA_REPO), "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def build_time() -> datetime:
    epoch = os.environ.get("KOTA_SOURCE_DATE_EPOCH")
    return datetime.fromtimestamp(int(epoch), timezone.utc) if epoch else datetime.now(timezone.utc)


def make_bundle(tags: list[str], roots: list[Path], *, memory_limit: str = "1.5GB",
                floor: int = CURVE_FLOOR, mirror: Path | None = None,
                limitations: Path | None = None, compare_history: bool = False,
                skip: tuple[str, ...] = SKIP_ATTRIBUTIONS, skip_rules: tuple[str, ...] = SKIP_RULES,
                lazy_sweep: bool = False) -> tuple[dict, dict, set[str], dict, dict, dict]:
    """The main bundle, the history bundle of each release (by tag), the person ids, with
    ``lazy_sweep`` the sweep bundle of each release (by tag), and the patch flow bundle of each
    release that has one (by tag), and the all-time bundle of each release that has one (by tag).
    The releases after the first get a history bundle only with
    ``compare_history`` (page size)."""
    releases, history, ids, sweeps, flows, alltimes = [], {}, set(), {}, {}, {}
    for n, tag in enumerate(tags):
        rel, hist, rel_ids, sw, fl, at = build_release(tag, roots, memory_limit, floor, mirror, lite=n > 0, skip=skip,
                                                   skip_rules=skip_rules, lazy_sweep=lazy_sweep)
        releases.append(rel)
        if sw is not None:
            sweeps[tag] = sw
        if fl is not None:
            flows[tag] = fl
        if at is not None:
            alltimes[tag] = at
        if n == 0 or compare_history:
            history[tag] = {"schema": SCHEMA, "tag": tag, **hist}
        ids |= rel_ids
    bundle = {"schema": SCHEMA, "built": build_time().strftime("%Y-%m-%dT%H:%M:%SZ"),
              "builder": {"kota_version": __version__, "kota_commit": kota_commit()},
              "releases": releases,
              "text": {"limitations": content.limitations(limitations),
                       "adapters": content.ADAPTERS, "meanings": content.MEANINGS,
                       "position": content.POSITION, "equal_holders": content.EQUAL_HOLDERS,
                       "holder_rule": content.HOLDER_RULE, "meaning_names": content.MEANING_NAMES,
                       "kernel_position": content.KERNEL_POSITION,
                       "selection_position": content.SELECTION_POSITION,
                       "decimal_only": content.DECIMAL_ONLY, "folder_position": content.FOLDER_POSITION}}
    return bundle, history, ids, sweeps, flows, alltimes


def encode(bundle: dict) -> tuple[bytes, str]:
    raw = json.dumps(bundle, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode()
    return raw, base64.b64encode(gzip.compress(raw, compresslevel=9, mtime=0)).decode()


def leaked_ids(text: str, ids: set[str]) -> set[str]:
    return {m for m in PERSON_ID.findall(text) if m in ids}


APP_INCLUDES = ("pfview.js", "gitdmview.js", "histview.js", "rules.js")
INCLUDE_MARK = "/*@@INCLUDES@@*/"


def app_script() -> str:
    """app.js with the files of ``APP_INCLUDES`` at ``INCLUDE_MARK`` (inside its closure)."""
    app = (HERE / "app.js").read_text()
    if app.count(INCLUDE_MARK) != 1:
        raise BuildError(f"app.js must hold {INCLUDE_MARK} once")
    parts = [(HERE / f).read_text() for f in APP_INCLUDES]
    if any("</script" in p.lower() for p in [app, *parts]):
        raise BuildError("an app file holds '</script'")
    return app.replace(INCLUDE_MARK, "\n".join(parts))


def render(b64: str, title: str, noindex: bool = False, history: dict[str, str] | None = None,
           sweeps: dict[str, str] | None = None, flows: dict[str, str] | None = None,
           alltimes: dict[str, str] | None = None) -> str:
    template = (HERE / "template.html").read_text()
    template = template.replace("@@HEAD@@", ROBOTS if noindex else "")
    vendor = "\n".join((VENDOR / f).read_text() for f in VENDOR_FILES)
    licenses = "\n\n".join(f"{f}\n{(VENDOR / f).read_text()}" for f in VENDOR_LICENSES)
    if "</script" in vendor.lower():
        raise BuildError("a vendored file holds '</script'")
    blocks = "\n".join(f'<script type="application/octet-stream" class="kota-history" data-tag="{tag}">{b}</script>'
                       for tag, b in (history or {}).items())
    blocks += "".join(f'\n<script type="application/octet-stream" class="kota-sweep" data-tag="{tag}">{b}</script>'
                      for tag, b in (sweeps or {}).items())
    blocks += "".join(f'\n<script type="application/octet-stream" class="kota-patchflow" data-tag="{tag}">{b}</script>'
                      for tag, b in (flows or {}).items())
    blocks += "".join(f'\n<script type="application/octet-stream" class="kota-alltime" data-tag="{tag}">{b}</script>'
                      for tag, b in (alltimes or {}).items())
    parts = {"@@TITLE@@": title, "@@CSS@@": (HERE / "app.css").read_text(),
             "@@APP@@": app_script(), "@@BUNDLE@@": b64,
             "@@LICENSES@@": licenses, "@@HISTORY@@": blocks}
    out = template
    for k in ("@@TITLE@@", "@@CSS@@", "@@LICENSES@@", "@@HISTORY@@", "@@BUNDLE@@", "@@APP@@"):
        out = out.replace(k, parts[k])
    return out.replace("@@VENDOR@@", vendor)


def build(tags: list[str], out: Path, roots: list[Path] | None = None, *, noindex: bool = False,
          max_bytes: int = MAX_BYTES, **kw) -> dict:
    roots = roots or default_roots()
    bundle, history, ids, sweeps, flows, alltimes = make_bundle(tags, roots, **kw)
    raw, b64 = encode(bundle)
    leak = leaked_ids(raw.decode(), ids)
    if leak:
        raise BuildError(f"{len(leak)} person ids are in the bundle")
    hist_b64, hist_raw = {}, 0
    for tag, h in history.items():
        hr, hb = encode(h)
        if leaked_ids(hr.decode(), ids):
            raise BuildError(f"person ids are in the history views of {tag}")
        hist_b64[tag], hist_raw = hb, hist_raw + len(hb)
    sweep_b64 = {}
    for tag, sw in sweeps.items():
        sr, sb = encode(sw)
        if leaked_ids(sr.decode(), ids):
            raise BuildError(f"person ids are in the sweep of {tag}")
        sweep_b64[tag] = sb
    flow_b64 = {}
    for tag, fl in flows.items():
        fr, fb = encode(fl)
        if leaked_ids(fr.decode(), ids):
            raise BuildError(f"person ids are in the patch flow of {tag}")
        flow_b64[tag] = fb
    alltime_b64 = {}
    for tag, at in alltimes.items():
        ar, ab = encode(at)
        if leaked_ids(ar.decode(), ids):
            raise BuildError(f"person ids are in the all-time block of {tag}")
        alltime_b64[tag] = ab
    html = render(b64, f"KOTA explorer, {', '.join(tags)}", noindex=noindex, history=hist_b64, sweeps=sweep_b64,
                  flows=flow_b64, alltimes=alltime_b64)
    if leaked_ids(html, ids):
        raise BuildError("a person id is in the page")
    if len(html.encode()) > max_bytes:
        raise BuildError(f"the page is {len(html.encode())} bytes, above {max_bytes}")
    out = Path(out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.tmp")
    tmp.write_text(html)
    os.replace(tmp, out)
    return {"out": str(out), "bytes": len(html.encode()), "bundle_json_bytes": len(raw),
            "bundle_b64_bytes": len(b64), "history_b64_bytes": hist_raw,
            "sweep_b64_bytes": sum(len(b) for b in sweep_b64.values()),
            "patchflow_b64_bytes": sum(len(b) for b in flow_b64.values()),
            "alltime_b64_bytes": sum(len(b) for b in alltime_b64.values()),
            "person_ids_checked": len(ids)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kota.site.build", description=__doc__.split("\n")[0])
    ap.add_argument("--release", action="append", required=True, help="run tag; repeat for more runs")
    ap.add_argument("--compare", action="append", default=[],
                    help="run tag of a release to compare with; selectable like --release, listed after it")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--runs-root", action="append", type=Path, help="where run directories are")
    ap.add_argument("--memory-limit", default="1.5GB")
    ap.add_argument("--curve-floor", type=int, default=CURVE_FLOOR,
                    help="smallest subsystem (units) with top-k curves")
    ap.add_argument("--mirror", type=Path, default=Path.home() / "Projects" / "kota-work" / "linux.git")
    ap.add_argument("--limitations", type=Path, help="a LIMITATIONS.md to read the numbered limits from")
    ap.add_argument("--min-mem-gb", type=float, default=MIN_MEM_GB)
    ap.add_argument("--max-mb", type=float, default=MAX_BYTES / 1024 / 1024, help="largest page size")
    ap.add_argument("--skip-attribution", action="append",
                    help=f"attribution to leave out of the page (default: {', '.join(SKIP_ATTRIBUTIONS)}; "
                         "'none' keeps every attribution)")
    ap.add_argument("--skip-rule", action="append",
                    help=f"subsystem rule to leave out of the page (default: {', '.join(SKIP_RULES)}; "
                         "'none' keeps every rule)")
    ap.add_argument("--lazy-sweep", action="store_true",
                    help="put the expert-rule sweep of each release in a block of its own, decoded on demand")
    ap.add_argument("--compare-history", action="store_true",
                    help="embed the history views of the releases after the first too (larger page)")
    ap.add_argument("--noindex", action="store_true",
                    help='add <meta name="robots" content="noindex, nofollow"> to the page')
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    wait_for_memory(args.min_mem_gb)
    tags = list(dict.fromkeys(args.release + args.compare))
    try:
        info = build(tags, args.out, args.runs_root, memory_limit=args.memory_limit,
                     floor=args.curve_floor, mirror=args.mirror, limitations=args.limitations,
                     noindex=args.noindex, max_bytes=int(args.max_mb * 1024 * 1024),
                     compare_history=args.compare_history,
                     skip=tuple(a for a in (args.skip_attribution or SKIP_ATTRIBUTIONS) if a != "none"),
                     skip_rules=tuple(r for r in (args.skip_rule or SKIP_RULES) if r != "none"),
                     lazy_sweep=args.lazy_sweep)
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(info, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
