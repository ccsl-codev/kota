"""Build the KOTA explorer: one HTML file with the app, the chart library and the data.

The builder reads the KOTA tables of one or more runs, keeps aggregated values only, writes
them as one JSON bundle, compresses it with gzip and embeds it in base64 in the page. The page
decompresses the bundle with ``DecompressionStream`` and needs no network.

Authorship holders never appear by id: the bundle holds person counts and anonymous ranks (P1,
P2, ...). The build fails when a person holder id of the source tables is in the bundle or the
page. The MAINTAINERS sections (``tables/sections.parquet``) are in the bundle with the names
and e-mails of their maintainers and reviewers: these come from the public MAINTAINERS file of
the source code. The check looks for the person holder ids only, so these names pass it.

Sources, per run directory, in this order (the first that exists wins):

1. ``tables/{metrics,holders,files}.parquet`` (the published tables of ``kota run``);
2. ``measure/<attribution>/<identity>/<affiliation>/`` (the measure step of ``kota run``);
3. ``sweep/measure/<attribution>/<identity>/<affiliation>/`` (the expert-rule sweep);
4. ``<identity>+<affiliation>/`` (older single runs).

The expert-rule sweep comes from ``sweep/metrics.parquet``, the heat tree from
``tables/tree-*.parquet`` and the organization tables from ``orgs/<affiliation>/``.

    python -m kota.site.build --release v7.3 --out ~/Projects/kota-work/site/kota-explorer-v7.3.html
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
import time
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from kota import __version__
from kota.adapters.base import NON_FIRMS
from kota.metrics.core import EXPERT_THRESHOLD, SHARE_RULE

from kota.site import content

log = logging.getLogger("kota.site")

HERE = Path(__file__).resolve().parent
KOTA_REPO = HERE.parents[1]
VENDOR = HERE / "vendor"
VENDOR_FILES = ("vega-5.30.0.min.js", "vega-lite-5.21.0.min.js", "vega-embed-6.26.0.min.js")
VENDOR_LICENSES = ("LICENSE-vega.txt", "LICENSE-vega-lite.txt", "LICENSE-vega-embed.txt")
SCHEMA = 1
KEYS = ("attribution", "identity", "affiliation")
CURVE_FLOOR = 20_000
CURVE_BINS = 200
CURVE_EXACT = 10
TOP_FIRMS = 10
ORG_SUBSYSTEMS = 40
ORG_RECENT = 15
MAX_BYTES = 15 * 1024 * 1024
MIN_MEM_GB = 4.0
PERSON_ID = re.compile(r"[0-9a-f]{16}")
ROBOTS = '<meta name="robots" content="noindex, nofollow">\n'
ORG_TABLES = ("org_summary", "org_subsystems", "org_activity", "org_recent")
UNSAFE_COLUMNS = ("holder", "email", "author", "name_raw", "person_id")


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


def _columns(con, view: str) -> set[str]:
    return {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {view}").fetchall()}


def _rows(con, sql: str, params: list | None = None) -> list[dict]:
    cur = con.execute(sql, params or [])
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _num(v):
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return float(f"{v:.6g}")
    return v


def columnar(rows: list[dict], cols: list[str] | None = None) -> dict:
    cols = cols or (list(rows[0]) if rows else [])
    return {c: [_num(r.get(c)) for r in rows] for c in cols}


def _key(*parts: str) -> str:
    return "|".join(parts)


def _default_filter(cols: set[str]) -> str:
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


def subsystem_tables(con) -> dict:
    keys = ", ".join(f"p.{k}" for k in KEYS)
    join = " AND ".join(f"p.{k} = f.{k}" for k in (*KEYS, "subsystem_rule", "subsystem"))
    rows = _rows(con, f"""
        SELECT {keys}, p.subsystem_rule AS rule, p.subsystem AS name, p.files,
               p.units_all AS units, p.holders_kept AS p_holders, f.holders_kept AS f_holders,
               f.units_kept AS f_units, f.coverage, p.truck_factor AS p_tf, f.truck_factor AS f_tf,
               p.elephant_factor AS pony, f.elephant_factor AS f_ef, p.hhi AS p_hhi, f.hhi AS f_hhi,
               p.gini AS p_gini, f.gini AS f_gini, p.effective_holders AS p_eff,
               f.effective_holders AS f_eff, p.major_owners AS p_major, f.major_owners AS f_major
        FROM (SELECT * FROM mdef WHERE layer = 'person') p
        JOIN (SELECT * FROM mdef WHERE layer = 'firm') f ON {join}
        ORDER BY ALL""")
    cr = {}
    if _has(con, "h"):
        for r in _rows(con, f"""
            WITH r AS (
              SELECT {', '.join(KEYS)}, subsystem_rule, subsystem, layer,
                     CASE WHEN layer = 'firm' THEN share_firm ELSE share END AS s,
                     row_number() OVER (PARTITION BY {', '.join(KEYS)}, subsystem_rule, subsystem, layer
                                        ORDER BY units DESC, holder) AS rk
              FROM h WHERE layer = 'person' OR share_firm IS NOT NULL)
            SELECT {', '.join(KEYS)}, subsystem_rule, subsystem, layer,
                   sum(s) FILTER (rk <= 1) AS cr1, sum(s) FILTER (rk <= 4) AS cr4,
                   sum(s) FILTER (rk <= 10) AS cr10
            FROM r GROUP BY ALL"""):
            cr[(r["attribution"], r["identity"], r["affiliation"], r["subsystem_rule"],
                r["subsystem"], r["layer"])] = r
        pseudo = {}
        for r in _rows(con, f"""
            SELECT {', '.join(KEYS)}, subsystem_rule, subsystem, holder, share FROM h
            WHERE layer = 'firm' AND holder IN ({', '.join(_lit(x) for x in sorted(NON_FIRMS))})"""):
            pseudo.setdefault((r["attribution"], r["identity"], r["affiliation"], r["subsystem_rule"],
                               r["subsystem"]), {})[r["holder"]] = r["share"]
    out: dict[str, dict] = {}
    for r in rows:
        k = (r["attribution"], r["identity"], r["affiliation"], r["rule"], r["name"])
        pr, fr = cr.get((*k, "person"), {}), cr.get((*k, "firm"), {})
        for layer, src in (("p", pr), ("f", fr)):
            for c in ("cr1", "cr4", "cr10"):
                r[f"{layer}_{c}"] = src.get(c)
        ps = pseudo.get(k, {}) if cr else {}
        for name in sorted(NON_FIRMS):
            r["x_" + name.replace("-", "_")] = ps.get(name, 0.0) if cr else None
        p_tf, f_tf = r["p_tf"], r["f_tf"]
        r["ratio"] = p_tf / f_tf if f_tf else None
        r["log2_ratio"] = math.log2(p_tf / f_tf) if f_tf and p_tf else None
        r["reversed"] = bool(f_tf and p_tf is not None and p_tf < f_tf)
        out.setdefault(_key(r["attribution"], r["identity"], r["affiliation"], r["rule"]), []).append(r)
    cols = ["name", "files", "units", "p_holders", "f_holders", "f_units", "coverage", "p_tf", "f_tf",
            "ratio", "log2_ratio", "reversed", "pony", "f_ef", "p_hhi", "f_hhi", "p_gini", "f_gini",
            "p_eff", "f_eff", "p_major", "f_major", "p_cr1", "p_cr4", "p_cr10", "f_cr1", "f_cr4",
            "f_cr10"] + ["x_" + n.replace("-", "_") for n in sorted(NON_FIRMS)]
    return {k: columnar(v, cols) for k, v in out.items()}


def _has(con, view: str) -> bool:
    try:
        con.execute(f"SELECT 1 FROM {view} LIMIT 1")
        return True
    except duckdb.Error:
        return False


def curves(con, floor: int) -> tuple[dict, dict]:
    """Top-k points (log-spaced k) per subsystem with units >= floor, persons and firms."""
    if not _has(con, "h"):
        return {}, {}
    part = f"{', '.join(KEYS)}, subsystem_rule, subsystem, layer"
    rows = con.execute(f"""
        WITH big AS (
          SELECT DISTINCT {', '.join(KEYS)}, subsystem_rule, subsystem FROM mdef
          WHERE layer = 'person' AND (units_all >= {int(floor)} OR subsystem = '(all)')),
        firstaff AS (SELECT identity, min(affiliation) AS affiliation FROM mdef GROUP BY identity),
        hh AS (
          SELECT h.* FROM h JOIN big USING ({', '.join(KEYS)}, subsystem_rule, subsystem)
          JOIN firstaff fa ON fa.identity = h.identity
          WHERE h.units > 0 AND (h.layer = 'firm' AND h.share_firm IS NOT NULL
                OR h.layer = 'person' AND h.affiliation = fa.affiliation)),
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
    persons: dict[str, dict] = {}
    firms: dict[str, dict] = {}
    for a, i, f, rule, sub, layer, rk, n, s in rows:
        key = _key(a, i, rule) if layer == "person" else _key(a, i, f, rule)
        store = persons if layer == "person" else firms
        c = store.setdefault(key, {})
        cur = c.setdefault(sub, {"n": n, "k": [], "s": []})
        cur["k"].append(rk)
        cur["s"].append(round(s * 10000))
    return persons, firms


def top_firms(con) -> tuple[list[str], dict]:
    if not _has(con, "h"):
        return [], {}
    rows = con.execute(f"""
        WITH r AS (
          SELECT {', '.join(KEYS)}, subsystem_rule, subsystem, holder, share_firm,
                 row_number() OVER (PARTITION BY {', '.join(KEYS)}, subsystem_rule, subsystem
                                    ORDER BY units DESC, holder) AS rk
          FROM h WHERE layer = 'firm' AND share_firm IS NOT NULL AND units > 0)
        SELECT * FROM r WHERE rk <= {TOP_FIRMS}
        ORDER BY {', '.join(KEYS)}, subsystem_rule, subsystem, rk""").fetchall()
    names: dict[str, int] = {}
    out: dict[str, dict] = {}
    for a, i, f, rule, sub, holder, share, rk in rows:
        idx = names.setdefault(holder, len(names))
        out.setdefault(_key(a, i, f, rule), {}).setdefault(sub, []).append([idx, round(share * 10000)])
    return list(names), out


def expert_sweep(con, subs: dict) -> tuple[dict, list[dict]]:
    if not _has(con, "sw"):
        return {}, []
    cols = _columns(con, "sw")
    if "expert_rule" not in cols:
        return {}, []
    rows = con.execute(f"""
        SELECT {', '.join(KEYS)}, subsystem_rule, subsystem, layer, expert_rule, tau, truck_factor
        FROM sw ORDER BY ALL""").fetchall()
    by: dict[str, dict] = {}
    for a, i, f, rule, sub, layer, er, tau, tf in rows:
        label = f"{er} {tau:g}" if tau is not None else er
        d = by.setdefault(_key(a, i, f, rule), {})
        d.setdefault((er, tau if tau is not None else 9.0, label), {}).setdefault(layer, {})[sub] = tf
    out = {}
    for key, experts in by.items():
        names = subs.get(key, {}).get("name", [])
        order = sorted(experts, key=lambda e: (e[0] != SHARE_RULE, e[1]))
        out[key] = {"experts": [e[2] for e in order],
                    "rule": [e[0] for e in order],
                    "tau": [None if e[0] != SHARE_RULE else e[1] for e in order],
                    "p_tf": [[experts[e].get("person", {}).get(n) for n in names] for e in order],
                    "f_tf": [[experts[e].get("firm", {}).get(n) for n in names] for e in order]}
    kernel = _rows(con, f"""
        WITH k AS (
          SELECT {', '.join(KEYS)}, expert_rule, tau, layer, truck_factor, files, holders_kept,
                 row_number() OVER (PARTITION BY {', '.join(KEYS)}, expert_rule, tau, layer
                                    ORDER BY subsystem_rule) AS rn
          FROM sw WHERE subsystem = '(all)')
        SELECT {', '.join(KEYS)}, expert_rule, tau, layer, truck_factor, files, holders_kept
        FROM k WHERE rn = 1
        ORDER BY {', '.join(KEYS)}, expert_rule <> {_lit(SHARE_RULE)}, tau, layer DESC""")
    return out, [{k: _num(v) for k, v in r.items()} for r in kernel]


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
        con.execute(f"CREATE OR REPLACE VIEW ff AS SELECT * FROM read_parquet({_paths(sources['files'])}, union_by_name=true)")
        rows = con.execute("""
            WITH f AS (SELECT DISTINCT attribution, subsystem_rule, path, subsystems, units FROM ff
                       WHERE subsystem_rule IN ('maintainers-list', 'maintainers-section')),
            a AS (SELECT attribution, path, units, unnest(subsystems) AS c FROM f WHERE subsystem_rule = 'maintainers-list'),
            b AS (SELECT attribution, path, unnest(subsystems) AS s FROM f WHERE subsystem_rule = 'maintainers-section')
            SELECT a.attribution, c, s, sum(units) FROM a JOIN b USING (attribution, path)
            GROUP BY ALL ORDER BY 1, 2, 4 DESC""").fetchall()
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
    for (c, s), w in sorted(acc.items(), key=lambda kv: (kv[0][0], -kv[1])):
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
    cost_paths += sorted((run / "sweep" / "cost").glob("*.parquet")) + sorted((run / "orgs" / "cost").glob("*.parquet"))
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


def build_release(tag: str, roots: list[Path], memory_limit: str, floor: int,
                  mirror: Path | None) -> tuple[dict, set[str]]:
    run = find_run(tag, roots)
    sources = measure_sources(run)
    log.info("%s: %s (%d metrics files)", tag, sources["source"], len(sources["metrics"]))
    con = connect(memory_limit)
    try:
        con.execute(f"CREATE VIEW m AS SELECT * FROM read_parquet({_paths(sources['metrics'])}, union_by_name=true)")
        con.execute(f"CREATE VIEW mdef AS SELECT * FROM m WHERE {_default_filter(_columns(con, 'm'))}")
        if sources["holders"]:
            con.execute(f"CREATE VIEW h AS SELECT * FROM read_parquet({_paths(sources['holders'])}, union_by_name=true)")
        sweep = run / "sweep" / "metrics.parquet"
        if sweep.is_file():
            con.execute(f"CREATE VIEW sw AS SELECT * FROM read_parquet({_lit(sweep)})")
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
        log.info("%s: subsystem tables", tag)
        subs = subsystem_tables(con)
        log.info("%s: top-k curves", tag)
        pcurves, fcurves = curves(con, floor)
        firm_names, tops = top_firms(con)
        log.info("%s: expert sweep, tree, community map, organizations", tag)
        sweep_data, kernel = expert_sweep(con, subs)
        tree, tree_src = tree_tables(con, run)
        commit = release_commit(run, mirror)
        cmap = community_map(con, run, sources, commit, mirror)
        orgs = org_tables(con, run)
        secs = section_table(con, run)
        meta = run_meta(con, run, sources, commit)
    finally:
        con.close()
    meta["sources"].update({"sweep": sweep_src, "tree": tree_src, "community_map": cmap["source"],
                            "orgs": orgs["sources"] if orgs else None,
                            "sections": secs["source"] if secs else None})
    release = {"tag": tag, "meta": meta, "combos": combos, "rules": rules, "curve_floor": floor,
               "subsystems": subs, "person_curves": pcurves, "firm_curves": fcurves,
               "firm_names": firm_names, "top_firms": tops, "expert_sweep": sweep_data,
               "expert_kernel": kernel, "tree": tree, "community_map": cmap["map"], "orgs": orgs,
               "sections": secs}
    return release, ids


def kota_commit() -> str | None:
    try:
        return subprocess.run(["git", "-C", str(KOTA_REPO), "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def make_bundle(tags: list[str], roots: list[Path], *, memory_limit: str = "1.5GB",
                floor: int = CURVE_FLOOR, mirror: Path | None = None,
                limitations: Path | None = None) -> tuple[dict, set[str]]:
    releases, ids = [], set()
    for tag in tags:
        rel, rel_ids = build_release(tag, roots, memory_limit, floor, mirror)
        releases.append(rel)
        ids |= rel_ids
    bundle = {"schema": SCHEMA, "built": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "builder": {"kota_version": __version__, "kota_commit": kota_commit()},
              "releases": releases,
              "text": {"limitations": content.limitations(limitations),
                       "adapters": content.ADAPTERS}}
    return bundle, ids


def encode(bundle: dict) -> tuple[bytes, str]:
    raw = json.dumps(bundle, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode()
    return raw, base64.b64encode(gzip.compress(raw, compresslevel=9, mtime=0)).decode()


def leaked_ids(text: str, ids: set[str]) -> set[str]:
    return {m for m in PERSON_ID.findall(text) if m in ids}


def render(b64: str, title: str, noindex: bool = False) -> str:
    template = (HERE / "template.html").read_text()
    template = template.replace("@@HEAD@@", ROBOTS if noindex else "")
    vendor = "\n".join((VENDOR / f).read_text() for f in VENDOR_FILES)
    licenses = "\n\n".join(f"{f}\n{(VENDOR / f).read_text()}" for f in VENDOR_LICENSES)
    if "</script" in vendor.lower():
        raise BuildError("a vendored file holds '</script'")
    parts = {"@@TITLE@@": title, "@@CSS@@": (HERE / "app.css").read_text(),
             "@@APP@@": (HERE / "app.js").read_text(), "@@BUNDLE@@": b64,
             "@@LICENSES@@": licenses}
    out = template
    for k in ("@@TITLE@@", "@@CSS@@", "@@LICENSES@@", "@@BUNDLE@@", "@@APP@@"):
        out = out.replace(k, parts[k])
    return out.replace("@@VENDOR@@", vendor)


def build(tags: list[str], out: Path, roots: list[Path] | None = None, *, noindex: bool = False,
          **kw) -> dict:
    roots = roots or default_roots()
    bundle, ids = make_bundle(tags, roots, **kw)
    raw, b64 = encode(bundle)
    leak = leaked_ids(raw.decode(), ids)
    if leak:
        raise BuildError(f"{len(leak)} person ids are in the bundle")
    html = render(b64, f"KOTA explorer, {', '.join(tags)}", noindex=noindex)
    if leaked_ids(html, ids):
        raise BuildError("a person id is in the page")
    if len(html.encode()) > MAX_BYTES:
        raise BuildError(f"the page is {len(html.encode())} bytes, above {MAX_BYTES}")
    out = Path(out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.tmp")
    tmp.write_text(html)
    os.replace(tmp, out)
    return {"out": str(out), "bytes": len(html.encode()), "bundle_json_bytes": len(raw),
            "bundle_b64_bytes": len(b64), "person_ids_checked": len(ids)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kota.site.build", description=__doc__.split("\n")[0])
    ap.add_argument("--release", action="append", required=True, help="run tag; repeat for more runs")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--runs-root", action="append", type=Path, help="where run directories are")
    ap.add_argument("--memory-limit", default="1.5GB")
    ap.add_argument("--curve-floor", type=int, default=CURVE_FLOOR,
                    help="smallest subsystem (units) with top-k curves")
    ap.add_argument("--mirror", type=Path, default=Path.home() / "Projects" / "kota-work" / "linux.git")
    ap.add_argument("--limitations", type=Path, help="a LIMITATIONS.md to read the numbered limits from")
    ap.add_argument("--min-mem-gb", type=float, default=MIN_MEM_GB)
    ap.add_argument("--noindex", action="store_true",
                    help='add <meta name="robots" content="noindex, nofollow"> to the page')
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    wait_for_memory(args.min_mem_gb)
    try:
        info = build(args.release, args.out, args.runs_root, memory_limit=args.memory_limit,
                     floor=args.curve_floor, mirror=args.mirror, limitations=args.limitations,
                     noindex=args.noindex)
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(info, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
