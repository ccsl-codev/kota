"""The trailers view: who signs off, reviews, acks and tests the commits of each subsystem.

One ``git log --no-merges`` pass up to the tag reads each commit's author, committer, message
and changed files. The trailers of a message are its footer lines, by the rule of JGit
``RevCommit.getFooterLines`` that cregit's slickGitLog stores in its ``footers`` table: the
lines of the last paragraph (never the subject line) of the form ``Key: value``, with a key of
letters, digits and ``-``; other lines of that paragraph are skipped. ``TRAILERS`` are the
kept keys, matched case-insensitively. As in cregit's ``generate_dataset``, the address of a
value is the one inside ``<...>``, else a bare address, and each trailer list of a commit holds
one entry per person: the first line of each person. A person here is the identity adapter's
pseudonym of the value's name and address; the organization is the affiliation adapter's of
the address (``unknown`` without one).

A commit belongs to every subsystem of every changed file, per rule (``RULES``), and to the
kernel-wide subsystem ``(all)`` of each rule. Tables, under ``<out>/<affiliation>/``:

- ``trailer_concentration``: per rule, subsystem, trailer and layer (``person``: holder =
  pseudonym, nothing excluded; ``firm``: holder = organization id, ``NON_FIRMS`` excluded from
  the metrics), the trailer count and the metrics of ``kota.metrics.core`` over holder ->
  trailer count. ``pony_factor`` repeats ``elephant_factor`` on person rows, null on firm rows.
- ``trailer_monthly``: per rule, subsystem, trailer and month of the committer date.
- ``trailer_orgs``: per organization and trailer, kernel-wide counts, share and rank.
- ``trailer_self_review``: per rule and subsystem, Reviewed-by and Acked-by (apart and
  together) where the reviewer's firm is the author's firm. ``firm_pairs`` counts the entries
  where both are firms (not ``NON_FIRMS``) and the reviewer is not the author;
  ``self_review_share`` is ``same_firm / firm_pairs``.

No table holds a name or an e-mail; firms appear by id and, in ``trailer_orgs``, by name.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from kota.adapters.base import NON_FIRMS, AffiliationAdapter, IdentityAdapter, SubsystemAdapter
from kota.metrics.core import effective_holders, elephant_factor, hhi
from kota.stages.history import PACK_LIMIT, _unquote
from kota.stages.measure import ALL, LAYERS, _lit, _table
from kota.stages.orgs import _copy, _flush

TRAILERS = ("Signed-off-by", "Co-developed-by", "Reviewed-by", "Acked-by", "Tested-by",
            "Reported-by", "Suggested-by")
REVIEWS = ("Reviewed-by", "Acked-by")
REVIEWS_ANY = "Reviewed-by|Acked-by"
RULES = ("maintainers-section", "maintainers-list", "top-dir-2")
TABLES = ("trailer_concentration", "trailer_monthly", "trailer_orgs", "trailer_self_review")
FORMAT = "%x1e%at%x00%ct%x00%an%x00%ae%x00%cn%x00%ce%x00%B%x1f"
_KEYS = {t.lower(): t for t in TRAILERS}
_FOOTER_KEY = re.compile(r"[A-Za-z0-9-]*")
_BRACKET = re.compile(r"<([^>]+)>")
_BARE = re.compile(r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+[.][A-Za-z]{2,})")
_BATCH = 200_000

Trailer = tuple[str, str]
Commit = tuple[int, int, str, str, str, str, list[Trailer], list[str]]


def footer_lines(message: str) -> list[Trailer]:
    """(key, value) of each footer line of ``message``, in order, as JGit ``getFooterLines``."""
    lines = message.rstrip("\n").split("\n")
    out: list[Trailer] = []
    for line in reversed(lines[1:]):
        if line == "":
            break
        key, colon, value = line.partition(":")
        if colon and _FOOTER_KEY.fullmatch(key):
            out.append((key, value.lstrip(" ")))
    out.reverse()
    return out


def trailers(message: str) -> list[Trailer]:
    """(canonical ``TRAILERS`` key, value) of the kept footer lines of ``message``."""
    return [(_KEYS[k.lower()], v) for k, v in footer_lines(message) if k.lower() in _KEYS]


def split_person(value: str) -> tuple[str, str]:
    """(name, e-mail) of a trailer value; the e-mail is '' when the value has no address."""
    m = _BRACKET.search(value)
    if m:
        return value[:m.start()].strip().strip('"').strip(), m.group(1).strip()
    m = _BARE.search(value)
    if m:
        return (value[:m.start()] + value[m.end():]).strip().strip('"').strip(), m.group(1)
    return value.strip().strip('"').strip(), ""


def log_argv(mirror: str | os.PathLike, rev: str) -> list[str]:
    return ["git", "--git-dir", str(mirror), "-c", "core.quotePath=false",
            "-c", f"core.packedGitLimit={PACK_LIMIT}", "log", "--no-merges", "--no-mailmap",
            "--no-renames", "--name-only", f"--format={FORMAT}", rev]


def parse_log(lines: Iterable[str]) -> Iterator[Commit]:
    """(author time, committer time, author name, author e-mail, committer name, committer
    e-mail, trailers, paths) per commit of a ``log_argv`` output."""
    head: tuple | None = None
    body: list[str] = []
    paths: list[str] = []
    in_body = False

    def done() -> Commit:
        return (*head, trailers("".join(body)), paths)

    for line in lines:
        if line.startswith("\x1e"):
            if head is not None:
                yield done()
            parts = line[1:].split("\0", 6) + [""] * 7
            head = (int(parts[0] or 0), int(parts[1] or 0), *parts[2:6])
            body, paths, in_body = [], [], True
            line = parts[6]
        if in_body:
            end = line.find("\x1f")
            if end >= 0:
                body.append(line[:end])
                in_body = False
            else:
                body.append(line)
        elif head is not None and (p := line.rstrip("\n")):
            paths.append(_unquote(p))
    if head is not None:
        yield done()


def git_commits(mirror: str | os.PathLike, rev: str, stats: dict) -> Iterator[Commit]:
    """Stream ``parse_log`` of ``rev`` from ``mirror`` (read only); raise if git fails."""
    proc = subprocess.Popen(log_argv(mirror, rev), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, errors="replace")
    try:
        yield from parse_log(proc.stdout)
    finally:
        proc.stdout.close()
        code = proc.wait()
        stats["git_exit"] = code
    if code != 0:
        raise RuntimeError(f"git log of {rev} failed with exit code {code}")


def load_log(con, commits: Iterable[Commit]) -> tuple[dict, list[tuple[str, str]], list[str]]:
    """Load ``commits`` into kota_tc, kota_tt and kota_tp; return the stats, devs and paths."""
    con.execute("CREATE OR REPLACE TEMP TABLE kota_tc (cid INTEGER, a_ts BIGINT, ct BIGINT, "
                "author INTEGER, committer INTEGER)")
    con.execute("CREATE OR REPLACE TEMP TABLE kota_tt (cid INTEGER, idx INTEGER, trailer VARCHAR, dev INTEGER)")
    con.execute("CREATE OR REPLACE TEMP TABLE kota_tp (cid INTEGER, path_id INTEGER)")
    devs: dict[tuple[str, str], int] = {}
    paths: dict[str, int] = {}
    cbuf: list[list] = [[], [], [], [], []]
    tbuf: list[list] = [[], [], [], []]
    pbuf: list[list] = [[], []]
    n = lines = no_address = 0
    for at, ct, an, ae, cn, ce, ts, ps in commits:
        for b, v in zip(cbuf, (n, at, ct, devs.setdefault((an, ae), len(devs)),
                               devs.setdefault((cn, ce), len(devs)))):
            b.append(v)
        for idx, (key, value) in enumerate(ts):
            name, email = split_person(value)
            no_address += not email
            for b, v in zip(tbuf, (n, idx, key, devs.setdefault((name, email), len(devs)))):
                b.append(v)
        lines += len(ts)
        for p in dict.fromkeys(ps):
            pbuf[0].append(n)
            pbuf[1].append(paths.setdefault(p, len(paths)))
        n += 1
        if len(cbuf[0]) >= _BATCH:
            _flush(con, "kota_tc", ("INTEGER", "BIGINT", "BIGINT", "INTEGER", "INTEGER"), cbuf)
        if len(tbuf[0]) >= _BATCH:
            _flush(con, "kota_tt", ("INTEGER", "INTEGER", "VARCHAR", "INTEGER"), tbuf)
        if len(pbuf[0]) >= _BATCH:
            _flush(con, "kota_tp", ("INTEGER", "INTEGER"), pbuf)
    _flush(con, "kota_tc", ("INTEGER", "BIGINT", "BIGINT", "INTEGER", "INTEGER"), cbuf)
    _flush(con, "kota_tt", ("INTEGER", "INTEGER", "VARCHAR", "INTEGER"), tbuf)
    _flush(con, "kota_tp", ("INTEGER", "INTEGER"), pbuf)
    stats = {"commits": n, "trailer_lines": lines, "trailer_lines_no_address": no_address,
             "devs": len(devs), "log_paths": len(paths)}
    return stats, list(devs), list(paths)


def _subsystem_map(con, subsystems: Sequence[SubsystemAdapter], paths: list[str]) -> None:
    sids: dict[tuple[str, str], int] = {}
    pid: list[int] = []
    sid: list[int] = []
    for a in subsystems:
        sids.setdefault((a.name, ALL), len(sids))
        for i, p in enumerate(paths):
            for s in dict.fromkeys(a.subsystems(p)):
                pid.append(i)
                sid.append(sids.setdefault((a.name, s), len(sids)))
    _table(con, "kota_tsub", {"sid": ("INTEGER", list(sids.values())),
                              "rule": ("VARCHAR", [k[0] for k in sids]),
                              "subsystem": ("VARCHAR", [k[1] for k in sids])})
    _table(con, "kota_tmap", {"path_id": ("INTEGER", pid), "sid": ("INTEGER", sid)})
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE kota_cs AS
        SELECT DISTINCT m.sid, p.cid FROM kota_tp p JOIN kota_tmap m USING (path_id)
        UNION ALL
        SELECT s.sid, c.cid FROM kota_tsub s, kota_tc c WHERE s.subsystem = {_lit(ALL)}""")
    con.execute("DROP TABLE kota_tmap")


def _concentration(con) -> None:
    """kota_tconc: one metrics row per subsystem, trailer and layer, over holder -> count."""
    rows: dict[str, list] = {c: [] for c in (
        "sid", "trailer", "layer", "trailers", "commits", "holders", "kept_trailers", "top_holder",
        "top_share", "hhi", "effective_holders", "elephant_factor", "pony_factor")}
    commits = {(s, t): c for s, t, c in con.execute(
        "SELECT sid, trailer, count(DISTINCT cid) FROM kota_te JOIN kota_cs USING (cid) GROUP BY ALL").fetchall()}
    for layer, exclude in LAYERS.items():
        col = "person" if layer == "person" else "org"
        cur = con.execute(f"""
            SELECT cs.sid, e.trailer, e.{col}, count(*) FROM kota_te e JOIN kota_cs cs USING (cid)
            GROUP BY ALL ORDER BY 1, 2""")
        group: tuple | None = None
        holders: dict[str, int] = {}

        def emit() -> None:
            kept = {h: v for h, v in holders.items() if h not in exclude and v}
            total = sum(kept.values())
            top = max(kept, key=lambda h: (kept[h], h)) if kept else None
            ef = elephant_factor(holders, exclude=exclude)
            for c, v in (("sid", group[0]), ("trailer", group[1]), ("layer", layer),
                         ("trailers", sum(holders.values())), ("commits", commits[group]),
                         ("holders", len(kept)), ("kept_trailers", total), ("top_holder", top),
                         ("top_share", kept[top] / total if top else None),
                         ("hhi", hhi(holders, exclude)),
                         ("effective_holders", effective_holders(holders, exclude)),
                         ("elephant_factor", ef), ("pony_factor", ef if layer == "person" else None)):
                rows[c].append(v)

        while batch := cur.fetchmany(100_000):
            for s, t, h, v in batch:
                if (s, t) != group:
                    if group is not None:
                        emit()
                    group, holders = (s, t), {}
                holders[h] = v
        if group is not None:
            emit()
    types = {"sid": "INTEGER", "trailer": "VARCHAR", "layer": "VARCHAR", "top_holder": "VARCHAR",
             "top_share": "DOUBLE", "hhi": "DOUBLE", "effective_holders": "DOUBLE"}
    _table(con, "kota_tconc", {c: (types.get(c, "BIGINT"), v) for c, v in rows.items()})


def _sqls(k: str) -> dict[str, str]:
    nf = ", ".join(_lit(h) for h in sorted(NON_FIRMS))
    pair = f"r2.person <> r2.author AND r2.org NOT IN ({nf})"
    return {
        "trailer_concentration": f"""
            SELECT {k}, s.rule, s.subsystem, c.* EXCLUDE (sid) FROM kota_tconc c JOIN kota_tsub s USING (sid)
            ORDER BY s.rule, s.subsystem = {_lit(ALL)} DESC, s.subsystem, c.trailer, c.layer""",
        "trailer_monthly": f"""
            SELECT {k}, s.rule, s.subsystem, m.trailer, m.month, m.trailers, m.commits
            FROM kota_tmonth m JOIN kota_tsub s USING (sid)
            ORDER BY s.rule, s.subsystem, m.trailer, m.month""",
        "trailer_orgs": f"""
            WITH g AS (
                SELECT org AS org_id, trailer, count(*)::BIGINT AS trailers, count(DISTINCT cid)::BIGINT AS commits,
                       count(DISTINCT person)::BIGINT AS persons, org IN ({nf}) AS pseudo
                FROM kota_te GROUP BY ALL)
            SELECT {k}, g.org_id, o.name AS org_name, g.trailer, g.trailers, g.commits, g.persons,
                   g.trailers / sum(g.trailers) OVER (PARTITION BY g.trailer) AS share,
                   CASE WHEN NOT g.pseudo THEN g.trailers / sum(CASE WHEN NOT g.pseudo THEN g.trailers END)
                        OVER (PARTITION BY g.trailer) END AS share_firm,
                   rank() OVER (PARTITION BY g.trailer ORDER BY g.trailers DESC)::BIGINT AS rank
            FROM g LEFT JOIN kota_odb o ON o.organization_id = g.org_id
            ORDER BY g.trailer, g.trailers DESC, g.org_id""",
        "trailer_self_review": f"""
            WITH r AS (
                SELECT e.cid, e.trailer, e.person, e.org, a.person AS author, a.org AS author_org
                FROM kota_te e JOIN kota_tc c USING (cid) JOIN kota_tdev a ON a.dev = c.author
                WHERE e.trailer IN ({", ".join(_lit(t) for t in REVIEWS)})),
            r2 AS (SELECT * FROM r UNION ALL SELECT * REPLACE ({_lit(REVIEWS_ANY)} AS trailer) FROM r),
            g AS (
                SELECT cs.sid, r2.trailer, count(*)::BIGINT AS reviews,
                       count(*) FILTER (WHERE r2.person = r2.author)::BIGINT AS own_reviews,
                       count(*) FILTER (WHERE {pair} AND r2.author_org NOT IN ({nf}))::BIGINT AS firm_pairs,
                       count(*) FILTER (WHERE {pair} AND r2.org = r2.author_org)::BIGINT AS same_firm
                FROM r2 JOIN kota_cs cs USING (cid) GROUP BY ALL)
            SELECT {k}, s.rule, s.subsystem, g.trailer, g.reviews, g.own_reviews, g.firm_pairs, g.same_firm,
                   CASE WHEN g.firm_pairs > 0 THEN g.same_firm / g.firm_pairs END AS self_review_share
            FROM g JOIN kota_tsub s USING (sid)
            ORDER BY s.rule, s.subsystem = {_lit(ALL)} DESC, s.subsystem, g.trailer""",
    }


def _kernel(con, out_dir: Path) -> dict:
    """Kernel-wide figures of one affiliation, from its tables (no person ids)."""
    conc = _lit(out_dir / "trailer_concentration.parquet")
    rule = f"(SELECT min(rule) FROM read_parquet({conc}))"
    out: dict = {"trailers": {}, "commits": {}, "holders": {}, "elephant_factor": {}, "top_share": {}}
    for t, layer, n, c, h, ef, top in con.execute(f"""
            SELECT trailer, layer, trailers, commits, holders, elephant_factor, top_share
            FROM read_parquet({conc}) WHERE subsystem = {_lit(ALL)} AND rule = {rule}""").fetchall():
        out["trailers"][t], out["commits"][t] = n, c
        out["holders"].setdefault(layer, {})[t] = h
        out["elephant_factor"].setdefault(layer, {})[t] = ef
        out["top_share"].setdefault(layer, {})[t] = top
    sr = _lit(out_dir / "trailer_self_review.parquet")
    out["self_review"] = {t: {"reviews": n, "own_reviews": o, "firm_pairs": p, "same_firm": s, "share": v}
                          for t, n, o, p, s, v in con.execute(f"""
        SELECT trailer, reviews, own_reviews, firm_pairs, same_firm, self_review_share FROM read_parquet({sr})
        WHERE subsystem = {_lit(ALL)} AND rule = {rule}""").fetchall()}
    return out


def trailer_views(
    *,
    release: str,
    subsystems: Sequence[SubsystemAdapter],
    identity: IdentityAdapter,
    affiliations: Sequence[AffiliationAdapter],
    organizations: str | os.PathLike | None,
    commits: Iterable[Commit],
    out_root: str | os.PathLike,
    memory_limit: str = "1GB",
) -> dict:
    """Write the ``TABLES`` of each affiliation under ``out_root/<affiliation>/``.

    ``commits`` are ``parse_log`` rows; ``organizations`` is the organizations Parquet of the
    organization database (``organization_id``, ``name``), or None for no firm names.
    Returns the log statistics, the kernel-wide figures and the row counts per affiliation.
    """
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    tmp = out_root / ".duckdb-tmp"
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        con.execute(f"SET temp_directory={_lit(tmp)}")
        con.execute("SET preserve_insertion_order=false")
        if organizations is not None:
            con.execute(f"CREATE TEMP VIEW kota_odb AS SELECT * FROM read_parquet({_lit(Path(organizations))})")
        else:
            con.execute("CREATE TEMP TABLE kota_odb (organization_id VARCHAR, name VARCHAR)")
        stats, devs, paths = load_log(con, commits)
        _subsystem_map(con, subsystems, paths)
        persons = {"dev": ("INTEGER", list(range(len(devs)))),
                   "person": ("VARCHAR", [identity.person(n, e) for n, e in devs])}
        _table(con, "kota_tdev", {**persons, "org": ("VARCHAR", [""] * len(devs))})
        con.execute("""
            CREATE OR REPLACE TEMP TABLE kota_tmonth AS
            WITH e AS (SELECT DISTINCT t.cid, t.trailer, d.person FROM kota_tt t JOIN kota_tdev d USING (dev))
            SELECT cs.sid, e.trailer, strftime(to_timestamp(c.ct), '%Y-%m') AS month,
                   count(*)::BIGINT AS trailers, count(DISTINCT e.cid)::BIGINT AS commits
            FROM e JOIN kota_cs cs USING (cid) JOIN kota_tc c USING (cid) GROUP BY ALL""")
        total, applied = con.execute("""
            SELECT count(*), count(*) FILTER (WHERE a.person <> m.person) FROM kota_tc c
            JOIN kota_tdev a ON a.dev = c.author JOIN kota_tdev m ON m.dev = c.committer""").fetchone()
        stats.update(committer_not_author=applied, committer_not_author_share=applied / total if total else None)
        result: dict = {"log": stats, "rows": {}, "kernel": {}}
        for aff in affiliations:
            keys = {"release": release, "identity": identity.name, "affiliation": aff.name}
            k = ", ".join(f"{_lit(v)} AS {c}" for c, v in keys.items())
            out_dir = out_root / aff.name
            out_dir.mkdir(parents=True, exist_ok=True)
            _table(con, "kota_tdev", {**persons, "org": ("VARCHAR", [aff.organization(e) for _, e in devs])})
            con.execute("""
                CREATE OR REPLACE TEMP TABLE kota_te AS
                SELECT t.cid, t.trailer, d.person, arg_min(d.org, t.idx) AS org
                FROM kota_tt t JOIN kota_tdev d USING (dev) GROUP BY ALL""")
            _concentration(con)
            result["rows"][aff.name] = {name: _copy(con, sql, out_dir / f"{name}.parquet")
                                        for name, sql in _sqls(k).items()}
            result["kernel"][aff.name] = _kernel(con, out_dir)
        return result
    finally:
        con.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    """Write ``runs/<tag>/history-views/trailers/<affiliation>/<table>.parquet``.

    The adapters come from the runner, as for ``kota run``; nothing else in the run changes.
    """
    import argparse
    import time

    from kota import cost
    from kota.runner import Runner, load_config

    ap = argparse.ArgumentParser(prog="python -m kota.stages.trailers", description=main.__doc__)
    ap.add_argument("tag")
    ap.add_argument("--identity", default="cregit-unify")
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--memory-limit", default="1GB")
    ap.add_argument("--min-available-gb", type=float, default=4.0)
    args = ap.parse_args(argv)
    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    while (avail := runner.system.mem_available_gb()) < args.min_available_gb:
        print(f"MemAvailable {avail:.1f} GB < {args.min_available_gb} GB, waiting", flush=True)
        time.sleep(60)
    out_root = runner.dir / "history-views" / "trailers"
    commit = runner.commit
    rules = [a for a in runner._subsystems_for(args.identity) if a.name in RULES]
    git_stats: dict = {}
    settings = {"memory_limit": args.memory_limit, "identity": args.identity, "rules": [a.name for a in rules]}
    with cost.measure(out_root / "cost", args.tag, "trailers", settings, out_dir=out_root) as row:
        result = trailer_views(release=args.tag, subsystems=rules, identity=runner._identity(args.identity),
                               affiliations=[runner._affiliation(a) for a in args.affiliations or config["affiliations"]],
                               organizations=Path(runner._orgdb_dir()) / "organizations.parquet",
                               commits=git_commits(runner.mirror, commit, git_stats), out_root=out_root,
                               memory_limit=args.memory_limit)
    result.update(commit=commit, wall_s=row["wall_s"], private_mb=row["private_mb"],
                  peak_child_rss_mb=row["peak_rss_mb"], **git_stats)
    (out_root / "stats.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
