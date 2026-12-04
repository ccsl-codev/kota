"""The activity view: commits per month and per year up to a tag, by subsystem and layer.

One pass of ``git log --no-merges --no-mailmap --no-renames --numstat`` from the tag
(``orgs.git_commits`` with ``numstat``). Commits with an author date after the tag commit's
committer date, or before ``ages.GIT_START``, are dropped and counted (LIMITATIONS.md, item 4).
Persons come from the identity adapter; firms from the e-mail with no date, as in the orgs
stage. Per affiliation, under ``<out_root>/<affiliation>/``:

- ``monthly`` and ``yearly``: period (UTC author date) x subsystem rule x subsystem x layer:
  ``commits`` touching the subsystem, ``files_changed`` (commit x file pairs), ``lines_added``
  and ``lines_removed`` (numstat; binary files count 0), ``commits_kept`` (the commits of kept
  holders: all for persons, ``NON_FIRMS`` out for firms), ``active_holders`` (kept holders with
  a commit), ``top1_share`` and ``top_share`` (the top holder's and the top ``TOP_N`` holders'
  shares of ``commits_kept``). ``(all)`` holds every commit, empty ones too.
- ``top_monthly`` and ``top_yearly``: the top ``TOP_N`` kept holders of each row: ``rank``
  (ties by holder id), ``commits``, ``share`` of ``commits_kept``; ``firm`` and ``firm_name``
  for firms. Persons appear only as ranks and counts: no table holds a person id, a name or an
  e-mail.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from kota.adapters.base import (
    NON_FIRMS,
    AffiliationAdapter,
    IdentityAdapter,
    SubsystemAdapter,
)
from kota.stages.ages import AFFILIATIONS, GIT_START, RULES, wait_for_memory
from kota.stages.history import _unquote
from kota.stages.measure import ALL, _lit, _table
from kota.stages.orgs import _BATCH, Commit, _copy, _epoch, _flush, git_commits

GRANULARITIES = ("month", "year")
TOP_N = 5
TABLES = ("monthly", "yearly", "top_monthly", "top_yearly")


def parse_numstat(entry: str) -> tuple[str, int, int]:
    """(path, lines added, lines removed) of one ``--numstat`` line; binary files give 0, 0."""
    added, removed, path = entry.split("\t", 2)
    return _unquote(path), 0 if added == "-" else int(added), 0 if removed == "-" else int(removed)


def load_numstat(con, commits: Iterable[Commit], tag_time: datetime) -> dict:
    """Load numstat ``commits`` into kota_ac, kota_ap, kota_adev and kota_apath."""
    cap, floor = _epoch(tag_time), _epoch(GIT_START)
    con.execute("CREATE OR REPLACE TEMP TABLE kota_ac (cid INTEGER, ts BIGINT, dev INTEGER)")
    con.execute("CREATE OR REPLACE TEMP TABLE kota_ap (cid INTEGER, path_id INTEGER, added BIGINT, removed BIGINT)")
    ctypes, ptypes = ("INTEGER", "BIGINT", "INTEGER"), ("INTEGER", "INTEGER", "BIGINT", "BIGINT")
    devs: dict[tuple[str, str], int] = {}
    paths: dict[str, int] = {}
    cbuf: list[list] = [[], [], []]
    pbuf: list[list] = [[], [], [], []]
    kept = after = before = changes = 0
    for at, name, email, entries in commits:
        if at > cap:
            after += 1
            continue
        if at < floor:
            before += 1
            continue
        cbuf[0].append(kept)
        cbuf[1].append(at)
        cbuf[2].append(devs.setdefault((name, email), len(devs)))
        stat: dict[int, list[int]] = {}
        for e in entries:
            path, a, r = parse_numstat(e)
            s = stat.setdefault(paths.setdefault(path, len(paths)), [0, 0])
            s[0] += a
            s[1] += r
        for pid, (a, r) in stat.items():
            pbuf[0].append(kept)
            pbuf[1].append(pid)
            pbuf[2].append(a)
            pbuf[3].append(r)
        changes += len(stat)
        kept += 1
        if len(cbuf[0]) >= _BATCH:
            _flush(con, "kota_ac", ctypes, cbuf)
        if len(pbuf[0]) >= _BATCH:
            _flush(con, "kota_ap", ptypes, pbuf)
    _flush(con, "kota_ac", ctypes, cbuf)
    _flush(con, "kota_ap", ptypes, pbuf)
    _table(con, "kota_adev", {"dev": ("INTEGER", list(devs.values())),
                              "author_name": ("VARCHAR", [d[0] for d in devs]),
                              "author_email": ("VARCHAR", [d[1] for d in devs])})
    _table(con, "kota_apath", {"path_id": ("INTEGER", list(paths.values())),
                               "path": ("VARCHAR", list(paths))})
    return {"commits": kept, "dropped_after_tag": after, "dropped_before_git": before,
            "authors": len(devs), "log_paths": len(paths), "file_changes": changes}


def _subsystem_map(con, subsystems: Sequence[SubsystemAdapter]) -> None:
    """kota_asub (sid, rule, subsystem), kota_amap (path_id, sid), kota_acs (cid x sid totals)."""
    ids = con.execute("SELECT path_id, path FROM kota_apath ORDER BY 1").fetchall()
    sids: dict[tuple[str, str], int] = {}
    pm: list[list] = [[], []]
    for a in subsystems:
        sids.setdefault((a.name, ALL), len(sids))
        for pid, path in ids:
            for s in dict.fromkeys(a.subsystems(path)):
                pm[0].append(pid)
                pm[1].append(sids.setdefault((a.name, s), len(sids)))
    _table(con, "kota_asub", {"sid": ("INTEGER", list(sids.values())),
                              "subsystem_rule": ("VARCHAR", [k[0] for k in sids]),
                              "subsystem": ("VARCHAR", [k[1] for k in sids])})
    _table(con, "kota_amap", {"path_id": ("INTEGER", pm[0]), "sid": ("INTEGER", pm[1])})
    alls = [sids[(a.name, ALL)] for a in subsystems]
    con.execute("""
        CREATE OR REPLACE TEMP TABLE kota_acs AS
        SELECT p.cid, m.sid, count(*)::BIGINT AS files, sum(p.added)::BIGINT AS added,
               sum(p.removed)::BIGINT AS removed
        FROM kota_ap p JOIN kota_amap m USING (path_id) GROUP BY ALL
        UNION ALL
        SELECT c.cid, a.sid, count(p.path_id)::BIGINT, coalesce(sum(p.added), 0)::BIGINT,
               coalesce(sum(p.removed), 0)::BIGINT
        FROM kota_ac c LEFT JOIN kota_ap p USING (cid) CROSS JOIN (SELECT unnest(?::INTEGER[]) AS sid) a
        GROUP BY ALL""", [alls])


def _holders(con, identity: IdentityAdapter, affiliation: AffiliationAdapter) -> None:
    devs = con.execute("SELECT dev, author_name, author_email FROM kota_adev ORDER BY dev").fetchall()
    firms = [affiliation.organization(e) for _, _, e in devs]
    _table(con, "kota_aho", {
        "dev": ("INTEGER", [d for d, _, _ in devs] * 2),
        "layer": ("VARCHAR", ["person"] * len(devs) + ["firm"] * len(devs)),
        "holder": ("VARCHAR", [identity.person(n, e) for _, n, e in devs] + firms),
        "kept": ("BOOLEAN", [True] * len(devs) + [f not in NON_FIRMS for f in firms]),
    })


def _period_tables(con, keys: dict, granularity: str, out_dir: Path, organizations: Path | None) -> dict[str, int]:
    k = ", ".join(f"{_lit(v)} AS {c}" for c, v in keys.items())
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE kota_ax AS
        SELECT date_trunc({_lit(granularity)}, make_timestamp(c.ts * 1000000))::DATE AS period_start,
               s.sid, h.layer, h.holder, h.kept, s.files, s.added, s.removed
        FROM kota_acs s JOIN kota_ac c USING (cid) JOIN kota_aho h USING (dev)""")
    con.execute("""
        CREATE OR REPLACE TEMP TABLE kota_ar AS
        WITH n AS (SELECT period_start, sid, layer, holder, count(*)::BIGINT AS commits
                   FROM kota_ax WHERE kept GROUP BY ALL)
        SELECT *, row_number() OVER (w ORDER BY commits DESC, holder)::BIGINT AS rank,
               (commits / sum(commits) OVER w)::DOUBLE AS share
        FROM n WINDOW w AS (PARTITION BY period_start, sid, layer)""")
    name = "monthly" if granularity == "month" else "yearly"
    rows = {}
    rows[name] = _copy(con, f"""
        WITH a AS (
            SELECT period_start, sid, layer, count(*)::BIGINT AS commits, sum(files)::BIGINT AS files_changed,
                   sum(added)::BIGINT AS lines_added, sum(removed)::BIGINT AS lines_removed,
                   count(*) FILTER (WHERE kept)::BIGINT AS commits_kept
            FROM kota_ax GROUP BY ALL),
        t AS (
            SELECT period_start, sid, layer, count(*)::BIGINT AS active_holders,
                   max(share) FILTER (WHERE rank = 1) AS top1_share,
                   sum(share) FILTER (WHERE rank <= {TOP_N})::DOUBLE AS top_share
            FROM kota_ar GROUP BY ALL)
        SELECT {k}, {_lit(granularity)} AS granularity, a.period_start, s.subsystem_rule, s.subsystem, a.layer,
               a.commits, a.files_changed, a.lines_added, a.lines_removed, a.commits_kept,
               coalesce(t.active_holders, 0)::BIGINT AS active_holders, t.top1_share, t.top_share
        FROM a JOIN kota_asub s USING (sid) LEFT JOIN t USING (period_start, sid, layer)
        ORDER BY s.subsystem_rule, s.subsystem, a.layer, a.period_start""", out_dir / f"{name}.parquet")
    names = (f"LEFT JOIN read_parquet({_lit(organizations)}) o ON r.layer = 'firm' AND o.organization_id = r.holder"
             if organizations else "")
    firm_name = "o.name" if organizations else "NULL::VARCHAR"
    rows[f"top_{name}"] = _copy(con, f"""
        SELECT {k}, {_lit(granularity)} AS granularity, r.period_start, s.subsystem_rule, s.subsystem, r.layer,
               r.rank, r.commits, r.share,
               CASE WHEN r.layer = 'firm' THEN r.holder END AS firm,
               CASE WHEN r.layer = 'firm' THEN {firm_name} END AS firm_name
        FROM kota_ar r JOIN kota_asub s USING (sid) {names}
        WHERE r.rank <= {TOP_N}
        ORDER BY s.subsystem_rule, s.subsystem, r.layer, r.period_start, r.rank""", out_dir / f"top_{name}.parquet")
    con.execute("DROP TABLE kota_ax")
    con.execute("DROP TABLE kota_ar")
    return rows


def activity(
    commits: Iterable[Commit],
    *,
    release: str,
    subsystems: Sequence[SubsystemAdapter],
    identity: IdentityAdapter,
    affiliations: Sequence[AffiliationAdapter],
    tag_time: datetime,
    out_root: str | os.PathLike,
    organizations: str | os.PathLike | None = None,
    memory_limit: str = "1GB",
) -> dict:
    """Write the ``TABLES`` of each affiliation under ``out_root/<affiliation>/``.

    ``commits`` are ``parse_log`` rows of the tag's ``--numstat`` log; ``tag_time`` is the tag
    commit's date (UTC when naive); ``organizations`` gives the firm names. Returns the log
    statistics and the row counts per affiliation and table.
    """
    import duckdb

    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    tmp = out_root / ".duckdb-tmp"
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        con.execute(f"SET temp_directory={_lit(tmp)}")
        con.execute("SET preserve_insertion_order=false")
        result: dict = {"log": load_numstat(con, commits, tag_time), "rows": {}}
        _subsystem_map(con, subsystems)
        org = Path(organizations) if organizations else None
        for aff in affiliations:
            keys = {"release": release, "identity": identity.name, "affiliation": aff.name}
            out_dir = out_root / aff.name
            out_dir.mkdir(parents=True, exist_ok=True)
            _holders(con, identity, aff)
            result["rows"][aff.name] = {}
            for g in GRANULARITIES:
                result["rows"][aff.name].update(_period_tables(con, keys, g, out_dir, org))
        return result
    finally:
        con.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    """Write ``runs/<tag>/history-views/activity/<affiliation>/<table>.parquet``.

    The adapters come from the runner, as for ``kota run``; nothing else in the run changes.
    """
    import argparse

    from kota import cost
    from kota.runner import Runner, load_config

    ap = argparse.ArgumentParser(prog="python -m kota.stages.activity", description=main.__doc__)
    ap.add_argument("tag")
    ap.add_argument("--identity", default="cregit-unify")
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--memory-limit", default="1GB")
    ap.add_argument("--min-available-gb", type=float, default=4.0)
    args = ap.parse_args(argv)
    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    wait_for_memory(runner.system, args.min_available_gb)
    out_root = runner.dir / "history-views" / "activity"
    commit = runner.commit
    tag_time = datetime.fromtimestamp(int(runner._git("show", "-s", "--format=%ct", commit).strip()), UTC)
    identity = runner._identity(args.identity)
    subsystems = [a for a in runner._subsystems_for(args.identity) if a.name in RULES]
    affiliations = [runner._affiliation(a) for a in args.affiliations or AFFILIATIONS]
    git_stats: dict = {}
    settings = {"memory_limit": args.memory_limit, "identity": args.identity}
    wait_for_memory(runner.system, args.min_available_gb)
    with cost.measure(out_root / "cost", args.tag, "activity", settings, out_dir=out_root) as row:
        result = activity(git_commits(runner.mirror, commit, git_stats, numstat=True), release=args.tag,
                          subsystems=subsystems, identity=identity, affiliations=affiliations,
                          tag_time=tag_time, out_root=out_root,
                          organizations=Path(runner._orgdb_dir()) / "organizations.parquet",
                          memory_limit=args.memory_limit)
    result.update(commit=commit, tag_time=tag_time.isoformat(), wall_s=row["wall_s"],
                  private_mb=row["private_mb"], peak_child_rss_mb=row["peak_rss_mb"], **git_stats)
    (out_root / "stats.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
