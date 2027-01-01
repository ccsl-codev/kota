"""All-time measures from the full token history: added, alive and deleted code per holder, who
deletes whose code, and the fate of the code of holders who left.

    python -m kota.stages.history_measures v7.3

Input: the token history of ``cregit-history`` in moves mode (``history-moves.parquet``) and its
commits table (``kota.sources.token_history.write_commits``). The ICSME content rule of
``token_history.content_filter`` applies, and only tokens that reached the mainline count.

Lineages. A moved token is one token: the rows of the history share ``(origin_path,
origin_token_id)`` along a chain of moves, and this stage groups them into one lineage. A lineage
is credited to its first birth (``origin_born_sha``, credit ``origin``), so a rename or a move is
neither an addition nor a deletion. A lineage is alive when one of its tokens is alive at the tag;
its path is then that token's path (the smallest path when a copy left more than one). A dead
lineage is removed by the ``died_sha`` of its last token on the mainline (largest
``mainline_out_ts``), at that token's path; when that token has no ``died_sha`` the remover is
``NO_REMOVER``. The history is read in chunks of ``hash(origin_path)``, so that a lineage is in one
chunk; the lineages are written under ``<out_root>/lineages/`` (paths and SHAs only).

Subsystem of a path, under each rule. A path exists at the tag when it holds alive tokens. An
existing path gets the rule's subsystems. Any other path gets the subsystems of its nearest
parent folder (the root left out) that holds an existing path: the set of subsystems that most
existing paths under that folder have (ties: the smallest sorted set). A path with no such folder
is ``DELETED_PATH``. ``paths.parquet`` gives the source of each path: ``tag``, ``folder`` or
``none``. ``HistoryPathAdapter`` applies the same rule in the measure stage.

Holders are as in the measure stage: the person id of ``identity`` and the organization of
``affiliation`` for the author of a commit. ``NON_FIRMS`` are kept as rows but are not firms:
``is_firm`` is false, the firm metrics leave them out, and they are never same-firm removers.

Dates (LIMITATIONS.md, item 4): an author time is valid when ``GIT_START`` <= t <= the tag's
committer time. Invalid times stay in every count; they only never count as a holder's last
commit. Before-2005 code belongs to the first git commit and so to ``pre-git-import`` on the firm
layer (item 1).

Tables, under ``<out_root>/<affiliation>/``; each row names the release, attribution, credit,
identity and affiliation. ``(all)`` is kernel-wide, per rule.

- ``contribution``: rule x subsystem x layer x holder: ``added``, ``alive``, ``deleted``,
  ``deleted_share`` (deleted / added), ``added_share`` and ``alive_share`` of the subsystem.
- ``metrics``: rule x subsystem x layer: the ``metrics.core.summary`` values (share rule,
  τ = ``EXPERT_THRESHOLD``) of the all-time tokens (``alltime_*``, files = the paths of the
  lineages) next to the alive tokens (``surviving_*``), with ``pony_factor`` (person rows) and
  ``tf_ratio`` / ``log2_ratio`` (firm rows) for each.
- ``deletions``: firm layer, rule x subsystem x remover firm x original firm: tokens removed,
  ``share_of_original`` (of the original firm's removed tokens in the subsystem).
- ``self_deletion``: rule x subsystem: tokens removed, those of firm code, removed by the same
  firm (and its share of the firm code removed), removed by the same person (a count only),
  with no remover.
- ``fate_holders``: per layer and holder: the last commit (valid dates), ``leaver`` (no commit in
  the ``LEAVER_MONTHS`` months before the tag; null with no valid date and for non-firms on the
  firm layer), and the holder's added tokens by fate.
- ``fate``: rule x subsystem x layer x group (``leaver`` or ``active``): holders and tokens, and
  the shares of the tokens alive, removed by the same firm (the author's firm at that commit),
  by another firm, by a non-firm (``unaffiliated``) or by no remover.

No output holds a name or an e-mail.
"""

from __future__ import annotations

import json
import os
import shutil
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from kota.adapters.base import NON_FIRMS, AffiliationAdapter, IdentityAdapter, SubsystemAdapter
from kota.metrics.core import log2_ratio, summary, tf_ratio
from kota.sources.token_history import content_filter
from kota.stages.ages import GIT_START, wait_for_memory
from kota.stages.measure import ALL, LAYERS, _lit, _table
from kota.stages.orgs import months_before

RULES = ("maintainers-section", "maintainers-list", "adaptive-dir-50k-2m",
         "patchflow-tree-top-2y", "patchflow-tree-leaf-2y")
AFFILIATIONS = ("orgdb-4.9", "orgdb-4.9-parent")
ATTRIBUTION = "cregit-history-moves"
CREDIT = "origin"
DELETED_PATH = "(deleted path)"
NO_REMOVER = "(no remover)"
LEAVER_MONTHS = 12
CHUNKS = 16
FATES = ("alive", "same_firm", "other_firm", "unaffiliated", "no_remover")
VIEWS = ("alltime", "surviving")
METRICS = ("files", "units", "holders", "units_all", "coverage", "truck_factor", "elephant_factor",
           "hhi", "effective_holders", "gini", "major_owners", "minor_owners")
_DOUBLES = {"coverage", "hhi", "effective_holders", "gini", "tf_ratio", "log2_ratio"}
_NON_FIRMS = "(" + ", ".join(_lit(x) for x in sorted(NON_FIRMS)) + ")"
_TABLES = ("contribution", "metrics", "deletions", "self_deletion", "fate_holders", "fate")


def lineage_query(history: str | os.PathLike, where: str | None = None) -> str:
    preds = [content_filter()] + ([where] if where else [])
    return f"""
        WITH inst AS (
            SELECT file_path, token_id,
                   any_value(origin_path) AS origin_path,
                   any_value(origin_token_id) AS origin_token_id,
                   any_value(origin_born_sha) AS born_sha,
                   any_value(died_sha) AS died_sha,
                   bool_or(tip_index IS NOT NULL) AS alive,
                   coalesce(max(mainline_out_ts), -1) AS out_ts
            FROM read_parquet({_lit(Path(history))})
            WHERE {" AND ".join(preds)}
            GROUP BY file_path, token_id
            HAVING bool_or(mainline_in_sha IS NOT NULL)
        ), lin AS (
            SELECT any_value(born_sha) AS born_sha,
                   bool_or(alive) AS alive,
                   min(file_path) FILTER (WHERE alive) AS alive_path,
                   arg_max(struct_pack(p := file_path, d := died_sha),
                           struct_pack(t := out_ts, p := file_path)) AS last
            FROM inst GROUP BY origin_path, origin_token_id
        )
        SELECT CASE WHEN alive THEN alive_path ELSE last.p END AS path,
               born_sha,
               CASE WHEN NOT alive THEN last.d END AS died_sha,
               alive,
               count(*)::BIGINT AS "count"
        FROM lin GROUP BY ALL"""


def _connect(memory_limit: str, threads: int, temp_directory: Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute(f"SET memory_limit={_lit(memory_limit)}")
    con.execute(f"SET threads={int(threads)}")
    con.execute(f"SET temp_directory={_lit(temp_directory)}")
    con.execute("SET preserve_insertion_order=false")
    con.execute("SET enable_progress_bar=false")
    return con


def _history_digest(history: Path) -> dict:
    st = history.stat()
    return {"history": str(history.resolve()), "size": st.st_size, "mtime_ns": st.st_mtime_ns}


def write_lineages(history: str | os.PathLike, out_dir: str | os.PathLike, *, chunks: int = CHUNKS,
                   memory_limit: str = "6GB", threads: int = 4,
                   before_chunk: Callable[[int], None] | None = None) -> Path:
    """Write ``part-NNN.parquet`` per chunk and ``done.json`` under ``out_dir``. ``plan.json``
    names the history and chunks: with the same plan, the parts already written are kept (a
    stopped run resumes) and a finished set is reused. Each chunk has its own connection, so its
    memory is freed before the next. Returns the glob of the parts."""
    history, out_dir = Path(history), Path(out_dir)
    plan, marker = out_dir / "plan.json", out_dir / "done.json"
    want = {**_history_digest(history), "chunks": chunks, "content_filter": content_filter()}
    glob = out_dir / "part-*.parquet"
    if marker.is_file() and json.loads(marker.read_text()) == want:
        return glob
    if not (plan.is_file() and json.loads(plan.read_text()) == want):
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
        plan.write_text(json.dumps(want, indent=1) + "\n")
    tmp = out_dir / ".duckdb-tmp"
    try:
        for k in range(chunks):
            part = out_dir / f"part-{k:03d}.parquet"
            if part.is_file():
                continue
            if before_chunk is not None:
                before_chunk(k)
            where = f"hash(origin_path) % {chunks} = {k}" if chunks > 1 else None
            work = out_dir / f".part-{k:03d}.parquet.tmp"
            con = _connect(memory_limit, threads, tmp)
            try:
                con.execute(f"COPY ({lineage_query(history, where)}) TO {_lit(work)} (FORMAT parquet)")
            finally:
                con.close()
            os.replace(work, part)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    marker.write_text(json.dumps(want, indent=1) + "\n")
    return glob


def _folders(path: str) -> list[str]:
    parts = path.split("/")[:-1]
    return ["/".join(parts[:i]) for i in range(len(parts), 0, -1)]


def subsystem_resolver(adapter: SubsystemAdapter, existing: Iterable[str]
                       ) -> Callable[[str], tuple[list[str], str, str | None]]:
    """``resolve(path)`` -> (subsystems, source, folder): source ``tag`` (the path exists),
    ``folder`` (its nearest parent folder with existing paths) or ``none`` (``DELETED_PATH``)."""
    existing = set(existing)
    own = {p: sorted(adapter.subsystems(p)) for p in existing}
    votes: dict[str, Counter] = defaultdict(Counter)
    for p, labels in own.items():
        for folder in _folders(p):
            votes[folder][tuple(labels)] += 1
    best = {f: min(c.items(), key=lambda kv: (-kv[1], kv[0]))[0] for f, c in votes.items()}

    def resolve(path: str) -> tuple[list[str], str, str | None]:
        if path in own:
            return own[path], "tag", None
        for folder in _folders(path):
            if folder in best:
                return list(best[folder]), "folder", folder
        return [DELETED_PATH], "none", None

    return resolve


class HistoryPathAdapter:
    """A subsystem rule for the paths of the whole history: ``subsystem_resolver`` of ``adapter``
    over the ``existing`` paths, so a deleted path takes the subsystems of its nearest folder. The
    measure stage uses it for the units of ``kota.sources.token_history.HISTORY_ATTRIBUTIONS``."""

    def __init__(self, adapter: SubsystemAdapter, existing: Iterable[str]) -> None:
        self.name = adapter.name
        self._resolve = subsystem_resolver(adapter, existing)

    def subsystems(self, path: str) -> list[str]:
        return self._resolve(path)[0]


def _partition(con, subsystems: Sequence[SubsystemAdapter], out: Path) -> tuple[dict, dict]:
    paths = [r[0] for r in con.execute("SELECT DISTINCT path FROM hm_paths ORDER BY 1").fetchall()]
    existing = [r[0] for r in con.execute("SELECT path FROM hm_paths WHERE alive").fetchall()]
    parts: dict[str, dict[str, list[str]]] = {}
    rows, sources = [], {}
    for adapter in subsystems:
        resolve = subsystem_resolver(adapter, existing)
        subs: dict[str, list[str]] = defaultdict(list)
        count: Counter = Counter()
        for p in paths:
            labels, source, folder = resolve(p)
            count[source] += 1
            rows.append((adapter.name, p, source == "tag", source, folder, labels))
            for s in labels:
                subs[s].append(p)
        parts[adapter.name] = {ALL: paths, **dict(sorted(subs.items()))}
        sources[adapter.name] = dict(count)
    _table(con, "hm_pathinfo", {
        "subsystem_rule": ("VARCHAR", [r[0] for r in rows]),
        "path": ("VARCHAR", [r[1] for r in rows]),
        "at_tag": ("BOOLEAN", [r[2] for r in rows]),
        "source": ("VARCHAR", [r[3] for r in rows]),
        "folder": ("VARCHAR", [r[4] for r in rows]),
        "subsystems": ("VARCHAR[]", [r[5] for r in rows]),
    })
    con.execute(f"COPY hm_pathinfo TO {_lit(out)} (FORMAT parquet)")
    con.execute("DROP TABLE hm_pathinfo")
    flat = [(rule, s, p) for rule, subs in parts.items() for s, ps in subs.items() for p in ps]
    _table(con, "hm_part", {
        "rule": ("VARCHAR", [r for r, _, _ in flat]),
        "subsystem": ("VARCHAR", [s for _, s, _ in flat]),
        "path": ("VARCHAR", [p for _, _, p in flat]),
    })
    return parts, sources


def _commit_people(con, commits: Path, identity: IdentityAdapter) -> None:
    pairs = con.execute(f"""SELECT DISTINCT coalesce(author_name, ''), coalesce(author_email, '')
                            FROM read_parquet({_lit(commits)})""").fetchall()
    _table(con, "hm_person", {
        "author_name": ("VARCHAR", [n for n, _ in pairs]),
        "author_email": ("VARCHAR", [e for _, e in pairs]),
        "holder": ("VARCHAR", [identity.person(n, e) for n, e in pairs]),
    })


def _commit_holders(con, commits: Path, affiliation: AffiliationAdapter, tag_time: datetime) -> None:
    dated = con.execute(f"""SELECT DISTINCT coalesce(author_email, ''), author_time
                            FROM read_parquet({_lit(commits)})""").fetchall()
    _table(con, "hm_org", {
        "author_email": ("VARCHAR", [e for e, _ in dated]),
        "author_time": ("TIMESTAMP", [t for _, t in dated]),
        "holder": ("VARCHAR", [affiliation.organization(e, t) for e, t in dated]),
    })
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE hm_commit AS
        SELECT c.sha, p.holder AS person, o.holder AS firm, c.author_time AS t,
               coalesce(c.author_time BETWEEN {_lit(GIT_START)}::TIMESTAMP
                                          AND {_lit(tag_time)}::TIMESTAMP, false) AS valid
        FROM read_parquet({_lit(commits)}) c
        JOIN hm_person p ON coalesce(c.author_name, '') = p.author_name
                        AND coalesce(c.author_email, '') = p.author_email
        JOIN hm_org o ON coalesce(c.author_email, '') = o.author_email
                     AND c.author_time IS NOT DISTINCT FROM o.author_time""")
    con.execute("DROP TABLE hm_org")


def _token_holders(con, lineages: str) -> None:
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE hm_kh AS
        SELECT l.path, b.person AS a_person, b.firm AS a_firm, l.alive,
               d.person AS d_person, d.firm AS d_firm, sum(l."count")::BIGINT AS units
        FROM read_parquet({_lit(lineages)}) l
        JOIN hm_commit b ON b.sha = l.born_sha
        LEFT JOIN hm_commit d ON d.sha = l.died_sha AND NOT l.alive
        GROUP BY ALL""")


def _keys_sql(keys: Mapping[str, str]) -> str:
    return ", ".join(f"{_lit(v)} AS {k}" for k, v in keys.items())


def _copy(con, sql: str, out: Path) -> int:
    tmp = out.with_name(f".{out.name}.tmp")
    con.execute(f"COPY ({sql}) TO {_lit(tmp)} (FORMAT parquet)")
    os.replace(tmp, out)
    return con.execute(f"SELECT count(*) FROM read_parquet({_lit(out)})").fetchone()[0]


def _write_contribution(con, keys: dict, out: Path) -> int:
    return _copy(con, f"""
        WITH g AS (
            SELECT rule, subsystem, 'person' AS layer, a_person AS holder, sum(units) AS added,
                   coalesce(sum(units) FILTER (WHERE alive), 0) AS alive
            FROM hm_kh JOIN hm_part USING (path) GROUP BY ALL
            UNION ALL
            SELECT rule, subsystem, 'firm', a_firm, sum(units),
                   coalesce(sum(units) FILTER (WHERE alive), 0)
            FROM hm_kh JOIN hm_part USING (path) GROUP BY ALL)
        SELECT {_keys_sql(keys)}, rule AS subsystem_rule, subsystem, layer, holder,
               CASE WHEN layer = 'firm' THEN holder NOT IN {_NON_FIRMS} END AS is_firm,
               added::BIGINT AS added, alive::BIGINT AS alive, (added - alive)::BIGINT AS deleted,
               (added - alive) / added AS deleted_share,
               added / sum(added) OVER w AS added_share,
               CASE WHEN sum(alive) OVER w > 0 THEN alive / sum(alive) OVER w END AS alive_share
        FROM g WINDOW w AS (PARTITION BY rule, subsystem, layer)
        ORDER BY subsystem_rule, subsystem, layer, added DESC, holder""", out)


def _write_deletions(con, keys: dict, out: Path) -> int:
    return _copy(con, f"""
        WITH g AS (
            SELECT rule, subsystem, coalesce(d_firm, {_lit(NO_REMOVER)}) AS remover,
                   a_firm AS original, sum(units)::BIGINT AS removed
            FROM hm_kh JOIN hm_part USING (path) WHERE NOT alive GROUP BY ALL)
        SELECT {_keys_sql(keys)}, rule AS subsystem_rule, subsystem, remover, original,
               remover NOT IN {_NON_FIRMS} AND remover <> {_lit(NO_REMOVER)} AS remover_is_firm,
               original NOT IN {_NON_FIRMS} AS original_is_firm,
               removed, removed / sum(removed) OVER (PARTITION BY rule, subsystem, original)
                   AS share_of_original
        FROM g ORDER BY subsystem_rule, subsystem, removed DESC, remover, original""", out)


def _write_self_deletion(con, keys: dict, out: Path) -> int:
    return _copy(con, f"""
        WITH g AS (
            SELECT rule, subsystem, sum(units) AS removed,
                   coalesce(sum(units) FILTER (WHERE a_firm NOT IN {_NON_FIRMS}), 0) AS removed_firm_code,
                   coalesce(sum(units) FILTER (WHERE a_firm NOT IN {_NON_FIRMS} AND d_firm = a_firm), 0)
                       AS same_firm,
                   coalesce(sum(units) FILTER (WHERE d_person = a_person), 0) AS same_person,
                   coalesce(sum(units) FILTER (WHERE d_person IS NULL), 0) AS no_remover
            FROM hm_kh JOIN hm_part USING (path) WHERE NOT alive GROUP BY ALL)
        SELECT {_keys_sql(keys)}, rule AS subsystem_rule, subsystem, removed::BIGINT AS removed,
               removed_firm_code::BIGINT AS removed_firm_code, same_firm::BIGINT AS same_firm,
               CASE WHEN removed_firm_code > 0 THEN same_firm / removed_firm_code END AS same_firm_share,
               same_person::BIGINT AS same_person, no_remover::BIGINT AS no_remover
        FROM g ORDER BY subsystem_rule, subsystem""", out)


def _fate_sql() -> str:
    return f"""CASE WHEN alive THEN 'alive' WHEN d_firm IS NULL THEN 'no_remover'
                    WHEN d_firm IN {_NON_FIRMS} THEN 'unaffiliated'
                    WHEN d_firm = a_firm AND a_firm NOT IN {_NON_FIRMS} THEN 'same_firm'
                    ELSE 'other_firm' END"""


def _last_commits(con, cutoff: datetime) -> None:
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE hm_last AS
        WITH l AS (
            SELECT 'person' AS layer, person AS holder, max(t) FILTER (WHERE valid) AS last_commit
            FROM hm_commit GROUP BY ALL
            UNION ALL
            SELECT 'firm', firm, max(t) FILTER (WHERE valid) FROM hm_commit GROUP BY ALL)
        SELECT layer, holder, last_commit,
               CASE WHEN layer = 'firm' AND holder IN {_NON_FIRMS} THEN NULL
                    WHEN last_commit IS NULL THEN NULL
                    ELSE last_commit <= {_lit(cutoff)}::TIMESTAMP END AS leaver
        FROM l""")
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE hm_fate AS
        SELECT path, 'person' AS layer, a_person AS holder, {_fate_sql()} AS fate,
               d_person IS NOT NULL AND d_person = a_person AS same_person, sum(units)::BIGINT AS units
        FROM hm_kh GROUP BY ALL
        UNION ALL
        SELECT path, 'firm', a_firm, {_fate_sql()}, false, sum(units)::BIGINT
        FROM hm_kh GROUP BY ALL""")


def _fate_columns(prefix: str = "") -> str:
    return ", ".join(f"coalesce(sum({prefix}units) FILTER (WHERE fate = {_lit(f)}), 0)::BIGINT AS {f}"
                     for f in FATES)


def _write_fate_holders(con, keys: dict, out: Path) -> int:
    return _copy(con, f"""
        SELECT {_keys_sql(keys)}, f.layer, f.holder,
               CASE WHEN f.layer = 'firm' THEN f.holder NOT IN {_NON_FIRMS} END AS is_firm,
               any_value(l.last_commit) AS last_commit, any_value(l.leaver) AS leaver,
               sum(f.units)::BIGINT AS added, {_fate_columns('f.')},
               CASE WHEN f.layer = 'person'
                    THEN coalesce(sum(f.units) FILTER (WHERE f.same_person), 0)::BIGINT END
                   AS removed_same_person
        FROM hm_fate f LEFT JOIN hm_last l ON l.layer = f.layer AND l.holder = f.holder
        GROUP BY f.layer, f.holder ORDER BY f.layer, added DESC, f.holder""", out)


def _write_fate(con, keys: dict, out: Path) -> int:
    shares = ", ".join(f"{f} / units AS {f}_share" for f in FATES)
    return _copy(con, f"""
        WITH g AS (
            SELECT p.rule, p.subsystem, f.layer,
                   CASE WHEN l.leaver THEN 'leaver' ELSE 'active' END AS "group",
                   count(DISTINCT f.holder) AS holders, sum(f.units) AS units, {_fate_columns('f.')}
            FROM hm_fate f JOIN hm_part p USING (path)
            JOIN hm_last l ON l.layer = f.layer AND l.holder = f.holder
            WHERE l.leaver IS NOT NULL GROUP BY ALL)
        SELECT {_keys_sql(keys)}, rule AS subsystem_rule, subsystem, layer, "group",
               holders::BIGINT AS holders, units::BIGINT AS units, {", ".join(FATES)}, {shares}
        FROM g ORDER BY subsystem_rule, subsystem, layer, "group" DESC""", out)


def _file_holders(con) -> dict[str, dict[str, dict[str, dict[str, int]]]]:
    fh = {v: {layer: defaultdict(dict) for layer in LAYERS} for v in VIEWS}
    cur = con.execute("""
        SELECT 'person', path, a_person, sum(units)::BIGINT, coalesce(sum(units) FILTER (WHERE alive), 0)::BIGINT
        FROM hm_kh GROUP BY ALL
        UNION ALL
        SELECT 'firm', path, a_firm, sum(units)::BIGINT, coalesce(sum(units) FILTER (WHERE alive), 0)::BIGINT
        FROM hm_kh GROUP BY ALL""")
    while batch := cur.fetchmany(200_000):
        for layer, path, holder, added, alive in batch:
            fh["alltime"][layer][path][holder] = added
            if alive:
                fh["surviving"][layer][path][holder] = alive
    return fh


def _metric_rows(fh, parts: dict, keys: dict, tie_break: str, cache: dict) -> list[dict]:
    rows = []
    for rule, subs in parts.items():
        for sub, files in subs.items():
            res = {}
            for layer, exclude in LAYERS.items():
                for view in VIEWS:
                    k = (layer, view, rule if sub != ALL else None, sub)
                    if k not in cache.setdefault(layer, {}):
                        sel = {p: fh[view][layer][p] for p in files if p in fh[view][layer]}
                        cache[layer][k] = summary(sel, exclude=exclude, tie_break=tie_break)
                    res[layer, view] = cache[layer][k]
            for layer in LAYERS:
                row = {**keys, "subsystem_rule": rule, "subsystem": sub, "layer": layer,
                       "expert_rule": res[layer, "alltime"]["expert_rule"], "tau": res[layer, "alltime"]["tau"]}
                for view in VIEWS:
                    r = res[layer, view]
                    row.update({f"{view}_{m}": r[m] for m in METRICS})
                    person_tf, tf = res["person", view]["truck_factor"], r["truck_factor"]
                    row[f"{view}_pony_factor"] = r["elephant_factor"] if layer == "person" else None
                    row[f"{view}_tf_ratio"] = tf_ratio(person_tf, tf) if layer == "firm" else None
                    row[f"{view}_log2_ratio"] = log2_ratio(person_tf, tf) if layer == "firm" else None
                rows.append(row)
    return rows


def _write_metrics(con, rows: list[dict], out: Path) -> int:
    def sql_type(c: str) -> str:
        if c == "tau" or any(c.endswith("_" + d) for d in _DOUBLES):
            return "DOUBLE"
        if "_" in c and c.split("_", 1)[0] in VIEWS:
            return "BIGINT"
        return "VARCHAR"

    cols = list(rows[0])
    _table(con, "hm_metrics", {c: (sql_type(c), [r[c] for r in rows]) for c in cols})
    n = _copy(con, "SELECT * FROM hm_metrics", out)
    con.execute("DROP TABLE hm_metrics")
    return n


def history_measures(
    lineages: str | os.PathLike,
    commits: str | os.PathLike,
    *,
    release: str,
    subsystems: Sequence[SubsystemAdapter],
    identity: IdentityAdapter,
    affiliations: Sequence[AffiliationAdapter],
    tag_time: datetime,
    out_root: str | os.PathLike,
    memory_limit: str = "6GB",
    threads: int = 4,
    tie_break: str = "units",
    leaver_months: int = LEAVER_MONTHS,
    before_step: Callable[[str], None] | None = None,
) -> dict:
    """Write ``paths.parquet`` and ``<affiliation>/<table>.parquet`` under ``out_root`` from the
    lineage parts (``write_lineages``) and the commits table. Returns the row counts and totals."""
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    if tag_time.tzinfo is not None:
        tag_time = tag_time.astimezone(UTC).replace(tzinfo=None)
    cutoff = months_before(tag_time, leaver_months)
    lineages, commits = str(lineages), Path(commits)
    step = before_step or (lambda _name: None)
    tmp = out_root / ".duckdb-tmp"
    con = _connect(memory_limit, threads, tmp)
    stats: dict = {"tag_time": tag_time.isoformat(), "leaver_cutoff": cutoff.isoformat(),
                   "leaver_months": leaver_months, "rows": {}}
    try:
        step("paths")
        con.execute(f"""CREATE TEMP TABLE hm_paths AS SELECT path, bool_or(alive) AS alive
                        FROM read_parquet({_lit(lineages)}) GROUP BY path""")
        tot = con.execute(f"""SELECT sum("count"), coalesce(sum("count") FILTER (WHERE alive), 0),
                                     coalesce(sum("count") FILTER (WHERE NOT alive AND died_sha IS NULL), 0)
                              FROM read_parquet({_lit(lineages)})""").fetchone()
        stats["tokens"] = {"added": int(tot[0] or 0), "alive": int(tot[1]), "no_remover": int(tot[2])}
        stats["paths"] = {"all": con.execute("SELECT count(*) FROM hm_paths").fetchone()[0],
                          "at_tag": con.execute("SELECT count(*) FROM hm_paths WHERE alive").fetchone()[0]}
        parts, stats["path_sources"] = _partition(con, subsystems, out_root / "paths.parquet")
        stats["subsystems"] = {rule: len(subs) - 1 for rule, subs in parts.items()}
        _commit_people(con, commits, identity)
        person_cache: dict = {}
        for affiliation in affiliations:
            step(affiliation.name)
            out_dir = out_root / affiliation.name
            out_dir.mkdir(parents=True, exist_ok=True)
            keys = {"release": release, "attribution": ATTRIBUTION, "credit": CREDIT,
                    "identity": identity.name, "affiliation": affiliation.name}
            _commit_holders(con, commits, affiliation, tag_time)
            _token_holders(con, lineages)
            joined = con.execute("SELECT sum(units) FROM hm_kh").fetchone()[0] or 0
            rows = {"unjoined_tokens": stats["tokens"]["added"] - int(joined)}
            rows["contribution"] = _write_contribution(con, keys, out_dir / "contribution.parquet")
            rows["deletions"] = _write_deletions(con, keys, out_dir / "deletions.parquet")
            rows["self_deletion"] = _write_self_deletion(con, keys, out_dir / "self_deletion.parquet")
            _last_commits(con, cutoff)
            rows["fate_holders"] = _write_fate_holders(con, keys, out_dir / "fate_holders.parquet")
            rows["fate"] = _write_fate(con, keys, out_dir / "fate.parquet")
            fh = _file_holders(con)
            for t in ("hm_commit", "hm_kh", "hm_last", "hm_fate"):
                con.execute(f"DROP TABLE IF EXISTS {t}")
            cache = {"person": person_cache, "firm": {}}
            metric_rows = _metric_rows(fh, parts, {**keys, "tie_break": tie_break}, tie_break, cache)
            del fh
            rows["metrics"] = _write_metrics(con, metric_rows, out_dir / "metrics.parquet")
            stats["rows"][affiliation.name] = rows
        return stats
    finally:
        con.close()
        shutil.rmtree(tmp, ignore_errors=True)


class HeldMemory:
    """MemAvailable plus this process's resident memory: DuckDB keeps the buffers it took, so
    a check before the next step must not wait for memory the process itself holds."""

    def __init__(self, system) -> None:
        self.system = system

    def mem_available_gb(self) -> float:
        rss = 0.0
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                rss = int(line.split()[1]) * 1024 / 1e9
        return self.system.mem_available_gb() + rss


def _subsystem_adapters(runner, rules: Sequence[str], memory_limit: str) -> list:
    from kota.adapters.subsystem import make_subsystem_adapter
    from kota.stages.extra_rule import build_adapter

    out = []
    for rule in rules:
        if rule.startswith("maintainers-"):
            text = runner._git("show", f"{runner.commit}:MAINTAINERS") if runner._maintainers_blob() else ""
            files = runner._git("ls-tree", "-r", "--name-only", runner.commit).splitlines()
            out.append(make_subsystem_adapter(rule, text=text, files=files))
        else:
            out.append(build_adapter(rule, runner.dir, memory_limit))
    return out


def main(argv: list[str] | None = None) -> int:
    """Write ``runs/<tag>/history-views/alltime/<affiliation>/*.parquet`` from the token history
    ``history/<tag>/replay/history-moves.parquet``. The adapters come from the runner."""
    import argparse

    from kota import cost
    from kota.runner import Runner, load_config
    from kota.sources.token_history import write_commits

    ap = argparse.ArgumentParser(prog="python -m kota.stages.history_measures", description=main.__doc__)
    ap.add_argument("tag")
    ap.add_argument("--history", type=Path)
    ap.add_argument("--commits", type=Path)
    ap.add_argument("--identity", default="cregit-unify")
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--rule", action="append", dest="rules")
    ap.add_argument("--chunks", type=int, default=CHUNKS)
    ap.add_argument("--memory-limit", default="6GB")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--min-available-gb", type=float, default=8.0)
    ap.add_argument("--leaver-months", type=int, default=LEAVER_MONTHS)
    args = ap.parse_args(argv)
    config = load_config()
    runner = Runner(args.tag, config)
    hist_dir = runner.work_root / "history" / args.tag
    history = args.history or hist_dir / "replay" / "history-moves.parquet"
    commits = args.commits or hist_dir / "commits.parquet"
    out_root = runner.dir / "history-views" / "alltime"
    out_root.mkdir(parents=True, exist_ok=True)
    held = HeldMemory(runner.system)
    wait = lambda *_: wait_for_memory(held, args.min_available_gb)  # noqa: E731
    settings = {"memory_limit": args.memory_limit, "threads": args.threads, "chunks": args.chunks}
    if not commits.is_file():
        db = runner.dir / "tokens" / "out" / runner.name / f"{runner.name}-cregit.db"
        write_commits(db, commits)
    wait()
    with cost.measure(out_root / "cost", args.tag, "alltime.lineages", settings, out_dir=out_root) as row:
        lineages = write_lineages(history, out_root / "lineages", chunks=args.chunks,
                                  memory_limit=args.memory_limit, threads=args.threads, before_chunk=wait)
    cost_rows = {"lineages": {k: row[k] for k in ("wall_s", "cpu_s", "private_mb", "disk_mb")}}
    commit = runner.commit
    tag_time = datetime.fromtimestamp(int(runner._git("show", "-s", "--format=%ct", commit).strip()), UTC)
    identity = runner._identity(args.identity)
    affiliations = [runner._affiliation(a) for a in args.affiliations or AFFILIATIONS]
    subsystems = _subsystem_adapters(runner, args.rules or RULES, "2GB")
    wait()
    with cost.measure(out_root / "cost", args.tag, "alltime.measures", settings, out_dir=out_root) as row:
        stats = history_measures(lineages, commits, release=args.tag, subsystems=subsystems,
                                 identity=identity, affiliations=affiliations, tag_time=tag_time,
                                 out_root=out_root, memory_limit=args.memory_limit, threads=args.threads,
                                 tie_break=config["tie_break"], leaver_months=args.leaver_months,
                                 before_step=wait)
    cost_rows["measures"] = {k: row[k] for k in ("wall_s", "cpu_s", "private_mb", "disk_mb")}
    stats.update(commit=commit, history=str(history), chunks=args.chunks, cost=cost_rows)
    (out_root / "stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({"rows": stats["rows"], "tokens": stats["tokens"], "cost": cost_rows}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
