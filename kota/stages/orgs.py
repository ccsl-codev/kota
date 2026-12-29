"""The orgs stage: organization tables of one release, for the organization explorer.

Units get a person and an organization as in the measure stage (``_map_holders``). Per
affiliation adapter, under ``<out_root>/<affiliation>/``:

- ``org_summary``: one row per organization with tokens, a DOA file or a commit. ``name``,
  ``kind``, ``sector`` (``sna_sector``), ``country`` and ``parent_id`` come from
  ``organizations.parquet``. ``tokens`` are the surviving content units; ``share`` is over all
  kernel units, ``share_firm`` over the firm units (null for ``NON_FIRMS``). ``persons`` and
  ``files`` count the distinct persons and files of its units. ``subsystems_<rule>`` counts the
  subsystems of ``SUMMARY_RULES`` where its ``share`` of the subsystem is >= ``SHARE_MIN``
  (an exact test on the integer tokens).
  ``rank`` orders all holders by tokens, ``rank_firm`` the firms only. ``doa_files`` counts the
  files with units where it is a firm DOA author (``doa_experts``). ``firm_tf_order`` is its
  place in the removal order of the kernel's firm truck factor (``truck_factor`` with
  ``exclude=NON_FIRMS``), null if not removed; ``in_firm_tf`` says whether it was removed.
- ``org_subsystems``: organization x rule x subsystem (``(all)`` left out): tokens, share,
  share_firm, rank, rank_firm, persons, as in ``org_summary`` but within the subsystem.
- ``org_activity``: organization x month of the author date (UTC): commits, files touched,
  persons active. The log is ``git log --no-merges --no-mailmap --no-renames --name-only``
  from the tag; author dates after the tag commit's committer date are dropped. Firms come
  from the e-mail with no date, as in ``doa_experts``.
- ``org_recent``: commits with an author date in the ``RECENT_MONTHS`` months up to the tag
  commit: organization x dimension x area, with commits and files touched. Dimensions:
  ``(all)`` (one area, ``(all)``), ``top-dir-2`` (the first two path levels) and
  ``maintainers-section``.

No table holds a person id, a name or an e-mail: persons appear only as counts.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Iterable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

from kota.adapters.base import (
    NON_FIRMS,
    AffiliationAdapter,
    IdentityAdapter,
    SubsystemAdapter,
)
from kota.adapters.subsystem import TopDirAdapter
from kota.metrics.core import truck_factor
from kota.metrics.exact import ratio
from kota.stages.history import PACK_LIMIT, _unquote, doa_experts
from kota.stages.measure import (
    _VIEW,
    ALL,
    _attach_units,
    _lit,
    _map_holders,
    _partition,
    _table,
)

TABLES = ("org_summary", "org_subsystems", "org_activity", "org_recent")
SHARE_MIN = 0.05
SUMMARY_RULES = ("maintainers-list", "maintainers-section")
RECENT_RULE = "maintainers-section"
RECENT_MONTHS = 12
AREA = TopDirAdapter(2)
FORMAT = "%x00%at%x00%an%x00%ae"
_BATCH = 200_000

Commit = tuple[int, str, str, list[str]]


def log_argv(mirror: str | os.PathLike, rev: str, numstat: bool = False) -> list[str]:
    """With ``numstat`` the path lines are ``added<TAB>removed<TAB>path`` (``-`` for binary)."""
    return ["git", "--git-dir", str(mirror), "-c", "core.quotePath=false",
            "-c", f"core.packedGitLimit={PACK_LIMIT}", "log", "--no-merges", "--no-mailmap",
            "--no-renames", "--numstat" if numstat else "--name-only", f"--format={FORMAT}", rev]


def parse_log(lines: Iterable[str]) -> Iterator[Commit]:
    """(author time in epoch seconds, author name, author e-mail, paths) per commit."""
    head: tuple[int, str, str] | None = None
    paths: list[str] = []
    for line in lines:
        line = line.rstrip("\n")
        if line.startswith("\0"):
            if head is not None:
                yield (*head, paths)
            parts = line.split("\0") + ["", "", ""]
            head, paths = (int(parts[1] or 0), parts[2], parts[3]), []
        elif line and head is not None:
            paths.append(_unquote(line))
    if head is not None:
        yield (*head, paths)


def git_commits(mirror: str | os.PathLike, rev: str, stats: dict, numstat: bool = False) -> Iterator[Commit]:
    """Stream ``parse_log`` of ``rev`` from ``mirror`` (read only); raise if git fails."""
    proc = subprocess.Popen(log_argv(mirror, rev, numstat), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, errors="replace")
    try:
        yield from parse_log(proc.stdout)
    finally:
        proc.stdout.close()
        code = proc.wait()
        stats["git_exit"] = code
    if code != 0:
        raise RuntimeError(f"git log of {rev} failed with exit code {code}")


def months_before(when: datetime, months: int) -> datetime:
    y, m = divmod(when.month - 1 - months, 12)
    year, month = when.year + y, m + 1
    for day in range(when.day, 0, -1):
        try:
            return when.replace(year=year, month=month, day=day)
        except ValueError:
            continue
    raise ValueError(when)


def _epoch(when: datetime) -> int:
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return int(when.timestamp())


def _flush(con, table: str, types: Sequence[str], buf: list[list]) -> None:
    if buf[0]:
        sel = ", ".join(f"unnest(?::{t}[])" for t in types)
        con.execute(f"INSERT INTO {table} SELECT {sel}", buf)
        for b in buf:
            b.clear()


def load_log(con, commits: Iterable[Commit], tag_time: datetime) -> dict:
    """Load ``commits`` up to ``tag_time`` into kota_lc, kota_lp, kota_ldev and kota_lpath."""
    cap = _epoch(tag_time)
    con.execute("CREATE OR REPLACE TEMP TABLE kota_lc (cid INTEGER, ts BIGINT, dev INTEGER)")
    con.execute("CREATE OR REPLACE TEMP TABLE kota_lp (cid INTEGER, path_id INTEGER)")
    devs: dict[tuple[str, str], int] = {}
    paths: dict[str, int] = {}
    cbuf: list[list] = [[], [], []]
    pbuf: list[list] = [[], []]
    kept = dropped = 0
    for at, name, email, ps in commits:
        if at > cap:
            dropped += 1
            continue
        cbuf[0].append(kept)
        cbuf[1].append(at)
        cbuf[2].append(devs.setdefault((name, email), len(devs)))
        for p in dict.fromkeys(ps):
            pbuf[0].append(kept)
            pbuf[1].append(paths.setdefault(p, len(paths)))
        kept += 1
        if len(cbuf[0]) >= _BATCH:
            _flush(con, "kota_lc", ("INTEGER", "BIGINT", "INTEGER"), cbuf)
        if len(pbuf[0]) >= _BATCH:
            _flush(con, "kota_lp", ("INTEGER", "INTEGER"), pbuf)
    _flush(con, "kota_lc", ("INTEGER", "BIGINT", "INTEGER"), cbuf)
    _flush(con, "kota_lp", ("INTEGER", "INTEGER"), pbuf)
    _table(con, "kota_ldev", {"dev": ("INTEGER", list(devs.values())),
                              "author_name": ("VARCHAR", [d[0] for d in devs]),
                              "author_email": ("VARCHAR", [d[1] for d in devs])})
    _table(con, "kota_lpath", {"path_id": ("INTEGER", list(paths.values())),
                               "path": ("VARCHAR", list(paths))})
    return {"commits": kept, "dropped_after_tag": dropped, "authors": len(devs), "log_paths": len(paths)}


def _recent_map(con, subsystems: Sequence[SubsystemAdapter], start: int) -> None:
    ids = con.execute(f"""
        SELECT DISTINCT p.path_id, n.path FROM kota_lc c JOIN kota_lp p USING (cid)
        JOIN kota_lpath n USING (path_id) WHERE c.ts > {start} ORDER BY 1""").fetchall()
    adapters = [AREA] + [a for a in subsystems if a.name == RECENT_RULE]
    rows = [(i, a.name, s) for i, p in ids for a in adapters for s in a.subsystems(p)]
    _table(con, "kota_rmap", {"path_id": ("INTEGER", [r[0] for r in rows]),
                              "dimension": ("VARCHAR", [r[1] for r in rows]),
                              "area": ("VARCHAR", [r[2] for r in rows])})


def _copy(con, sql: str, out: Path) -> int:
    tmp = out.parent / f".{out.name}.tmp"
    try:
        con.execute(f"COPY ({sql}) TO {_lit(tmp)} (FORMAT parquet)")
        n = con.execute(f"SELECT count(*) FROM read_parquet({_lit(tmp)})").fetchone()[0]
        os.replace(tmp, out)
        return n
    finally:
        tmp.unlink(missing_ok=True)


def _col(rule: str) -> str:
    return "subsystems_" + rule.replace("-", "_")


def _org_tables(con, keys: dict[str, str], affiliation: AffiliationAdapter, identity: IdentityAdapter,
                history: str | os.PathLike | None, rules: list[str], start: int, out_dir: Path) -> dict[str, int]:
    k = ", ".join(f"{_lit(v)} AS {c}" for c, v in keys.items())
    non_firms = ", ".join(_lit(h) for h in sorted(NON_FIRMS))
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE kota_upo AS
        SELECT u.path, p.holder AS person, o.holder AS org_id, sum(u."count")::BIGINT AS units
        FROM {_VIEW} u
        JOIN kota_person p ON coalesce(u.author_name, '') = p.author_name
                          AND coalesce(u.author_email, '') = p.author_email
        JOIN kota_org o ON coalesce(u.author_email, '') = o.author_email
                       AND u.author_time IS NOT DISTINCT FROM o.author_time
        GROUP BY ALL""")
    devs = con.execute("SELECT dev, author_name, author_email FROM kota_ldev ORDER BY dev").fetchall()
    _table(con, "kota_ld", {"dev": ("INTEGER", [d for d, _, _ in devs]),
                            "person": ("VARCHAR", [identity.person(n, e) for _, n, e in devs]),
                            "org_id": ("VARCHAR", [affiliation.organization(e) for _, _, e in devs])})

    firm = {}
    for path, holder, units in con.execute("SELECT path, holder, units FROM kota_fh WHERE layer = 'firm'").fetchall():
        firm.setdefault(path, {})[holder] = units
    _, removed = truck_factor(firm, exclude=NON_FIRMS)
    _table(con, "kota_tf", {"org_id": ("VARCHAR", list(removed)),
                            "firm_tf_order": ("BIGINT", list(range(1, len(removed) + 1)))})
    doa: dict[str, int] = {}
    if history is not None:
        for path, holders in doa_experts(history, identity, affiliation, con=con)["firm"].items():
            if path in firm:
                for h in holders:
                    doa[h] = doa.get(h, 0) + 1
    _table(con, "kota_doa", {"org_id": ("VARCHAR", list(doa)), "doa_files": ("BIGINT", list(doa.values()))})

    def ranked(part: str) -> str:
        w = f"PARTITION BY {part}" if part else ""
        return f"""tokens, (tokens / sum(tokens) OVER ({w}))::DOUBLE AS share,
               CASE WHEN is_firm THEN (tokens / sum(tokens) FILTER (WHERE is_firm) OVER ({w}))::DOUBLE END AS share_firm,
               CASE WHEN tokens > 0 THEN rank() OVER ({w} ORDER BY tokens DESC) END AS rank,
               CASE WHEN is_firm AND tokens > 0 THEN
                   rank() OVER ({w} ORDER BY is_firm DESC, tokens DESC) END AS rank_firm"""

    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE kota_os AS
        WITH g AS (
            SELECT s.rule AS subsystem_rule, s.subsystem, u.org_id, sum(u.units)::BIGINT AS tokens,
                   count(DISTINCT u.person)::BIGINT AS persons, u.org_id NOT IN ({non_firms}) AS is_firm
            FROM kota_upo u JOIN kota_part s USING (path)
            WHERE s.subsystem <> {_lit(ALL)}
            GROUP BY ALL)
        SELECT org_id, subsystem_rule, subsystem, is_firm, {ranked("subsystem_rule, subsystem")}, persons
        FROM g""")
    sn, sd = ratio(SHARE_MIN)
    sub_cols = ", ".join(
        f"count(*) FILTER (WHERE subsystem_rule = {_lit(r)} AND sub_tokens > 0"
        f" AND tokens * {sd} >= {sn} * sub_tokens)::BIGINT AS {_col(r)}"
        for r in SUMMARY_RULES if r in rules)
    sub_sel = ", ".join(f"coalesce(s.{_col(r)}, 0)::BIGINT AS {_col(r)}" for r in SUMMARY_RULES if r in rules)
    con.execute("""
        CREATE OR REPLACE TEMP TABLE kota_ac AS
        SELECT DISTINCT d.org_id FROM kota_lc c JOIN kota_ld d USING (dev)""")
    paths: dict[str, Path] = {t: out_dir / f"{t}.parquet" for t in TABLES}
    rows = {}
    rows["org_summary"] = _copy(con, f"""
        WITH t AS (
            SELECT org_id, sum(units)::BIGINT AS tokens, count(DISTINCT person)::BIGINT AS persons,
                   count(DISTINCT path)::BIGINT AS files
            FROM kota_upo GROUP BY 1),
        ids AS (SELECT org_id FROM t UNION SELECT org_id FROM kota_doa UNION SELECT org_id FROM kota_ac),
        g AS (
            SELECT i.org_id, coalesce(t.tokens, 0)::BIGINT AS tokens, coalesce(t.persons, 0)::BIGINT AS persons,
                   coalesce(t.files, 0)::BIGINT AS files, i.org_id NOT IN ({non_firms}) AS is_firm
            FROM ids i LEFT JOIN t USING (org_id)),
        s AS (SELECT org_id{", " + sub_cols if sub_cols else ""}
              FROM (SELECT *, sum(tokens) OVER (PARTITION BY subsystem_rule, subsystem) AS sub_tokens
                    FROM kota_os)
              GROUP BY 1),
        r AS (SELECT org_id, is_firm, {ranked("")}, persons, files FROM g)
        SELECT {k}, r.org_id, o.name, o.kind, o.sna_sector AS sector, o.country,
               o.parent_company_id AS parent_id, r.is_firm, r.tokens, r.share, r.share_firm, r.persons,
               r.files{", " + sub_sel if sub_sel else ""}, r.rank, r.rank_firm,
               coalesce(d.doa_files, 0)::BIGINT AS doa_files, tf.firm_tf_order IS NOT NULL AS in_firm_tf,
               tf.firm_tf_order
        FROM r LEFT JOIN kota_odb o ON o.organization_id = r.org_id
        LEFT JOIN s USING (org_id) LEFT JOIN kota_doa d USING (org_id) LEFT JOIN kota_tf tf USING (org_id)
        ORDER BY r.tokens DESC, r.org_id""", paths["org_summary"])
    rows["org_subsystems"] = _copy(con, f"""
        SELECT {k}, * FROM kota_os ORDER BY subsystem_rule, subsystem, tokens DESC, org_id""",
        paths["org_subsystems"])
    rows["org_activity"] = _copy(con, f"""
        SELECT {k}, d.org_id, date_trunc('month', make_timestamp(c.ts * 1000000))::DATE AS month,
               count(DISTINCT c.cid)::BIGINT AS commits, count(DISTINCT p.path_id)::BIGINT AS files,
               count(DISTINCT d.person)::BIGINT AS persons
        FROM kota_lc c JOIN kota_ld d USING (dev) LEFT JOIN kota_lp p USING (cid)
        GROUP BY ALL ORDER BY org_id, month""", paths["org_activity"])
    rows["org_recent"] = _copy(con, f"""
        WITH c AS (SELECT * FROM kota_lc WHERE ts > {start})
        SELECT {k}, d.org_id, {_lit(ALL)} AS dimension, {_lit(ALL)} AS area,
               count(DISTINCT c.cid)::BIGINT AS commits, count(DISTINCT p.path_id)::BIGINT AS files
        FROM c JOIN kota_ld d USING (dev) LEFT JOIN kota_lp p USING (cid)
        GROUP BY ALL
        UNION ALL
        SELECT {k}, d.org_id, m.dimension, m.area,
               count(DISTINCT c.cid)::BIGINT AS commits, count(DISTINCT p.path_id)::BIGINT AS files
        FROM c JOIN kota_ld d USING (dev) JOIN kota_lp p USING (cid) JOIN kota_rmap m USING (path_id)
        GROUP BY ALL
        ORDER BY org_id, dimension, commits DESC, area""", paths["org_recent"])
    for t in ("kota_upo", "kota_ld", "kota_tf", "kota_doa", "kota_os", "kota_ac"):
        con.execute(f"DROP TABLE IF EXISTS {t}")
    return rows


def orgs(
    units: str | os.PathLike,
    *,
    release: str,
    attribution: str,
    subsystems: Sequence[SubsystemAdapter],
    identity: IdentityAdapter,
    affiliations: Sequence[AffiliationAdapter],
    organizations: str | os.PathLike,
    commits: Iterable[Commit],
    tag_time: datetime,
    out_root: str | os.PathLike,
    history: str | os.PathLike | None = None,
    memory_limit: str = "1.5GB",
) -> dict:
    """Write the ``TABLES`` of each affiliation under ``out_root/<affiliation>/``.

    ``units`` is a units Parquet path, as in ``measure``. ``commits`` are ``parse_log`` rows of
    the tag's log; ``tag_time`` is the tag commit's date (UTC when naive). ``history`` is the
    history table for the firm DOA; without it ``doa_files`` is 0. Returns the log statistics
    and the row counts per affiliation and table.
    """
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    tmp = out_root / ".duckdb-tmp"
    con, _ = _attach_units(units, None)
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        con.execute(f"SET temp_directory={_lit(tmp)}")
        con.execute(f"CREATE OR REPLACE TEMP VIEW kota_odb AS SELECT * FROM read_parquet({_lit(Path(organizations))})")
        stats = load_log(con, commits, tag_time)
        start = _epoch(months_before(tag_time, RECENT_MONTHS))
        _recent_map(con, subsystems, start)
        rules = [a.name for a in subsystems]
        result: dict = {"log": stats, "recent_start": start, "rows": {}}
        parts = False
        for aff in affiliations:
            keys = {"release": release, "attribution": attribution, "identity": identity.name,
                    "affiliation": aff.name}
            out_dir = out_root / aff.name
            out_dir.mkdir(parents=True, exist_ok=True)
            _map_holders(con, identity, aff)
            if not parts:
                _partition(con, subsystems)
                parts = True
            result["rows"][aff.name] = _org_tables(con, keys, aff, identity, history, rules, start, out_dir)
        return result
    finally:
        con.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    """Write ``runs/<tag>/orgs/<affiliation>/<table>.parquet`` for the organization explorer.

    The adapters come from the runner, as for ``kota run``; nothing else in the run changes.
    """
    import argparse
    import time

    from kota import cost
    from kota.runner import Runner, load_config

    ap = argparse.ArgumentParser(prog="python -m kota.stages.orgs", description=main.__doc__)
    ap.add_argument("tag")
    ap.add_argument("--attribution", default="cregit-tokens")
    ap.add_argument("--identity", default="cregit-unify")
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--history", help="history table (default: runs/<tag>/sweep/history/history.parquet)")
    ap.add_argument("--memory-limit", default="1.5GB")
    ap.add_argument("--min-available-gb", type=float, default=4.0)
    args = ap.parse_args(argv)
    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    while (avail := runner.system.mem_available_gb()) < args.min_available_gb:
        print(f"MemAvailable {avail:.1f} GB < {args.min_available_gb} GB, waiting", flush=True)
        time.sleep(60)
    out_root = runner.dir / "orgs"
    hist = Path(args.history) if args.history else runner.dir / "sweep" / "history" / "history.parquet"
    if not hist.is_file():
        raise SystemExit(f"no history table at {hist}: run the sweep history step or pass --history")
    commit = runner.commit
    ct = int(runner._git("show", "-s", "--format=%ct", commit).strip())
    tag_time = datetime.fromtimestamp(ct, UTC)
    git_stats: dict = {}
    settings = {"memory_limit": args.memory_limit, "attribution": args.attribution, "identity": args.identity}
    with cost.measure(out_root / "cost", args.tag, "orgs", settings, out_dir=out_root) as row:
        result = orgs(runner._units_path(args.attribution), release=args.tag, attribution=args.attribution,
                      subsystems=runner._subsystems_for(args.identity), identity=runner._identity(args.identity),
                      affiliations=[runner._affiliation(a) for a in args.affiliations or config["affiliations"]],
                      organizations=Path(runner._orgdb_dir()) / "organizations.parquet",
                      commits=git_commits(runner.mirror, commit, git_stats), tag_time=tag_time,
                      out_root=out_root, history=hist, memory_limit=args.memory_limit)
    result.update(commit=commit, tag_time=tag_time.isoformat(), history=str(hist), wall_s=row["wall_s"],
                  private_mb=row["private_mb"], peak_child_rss_mb=row["peak_rss_mb"], **git_stats)
    (out_root / "stats.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
