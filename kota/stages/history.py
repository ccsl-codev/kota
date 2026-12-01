"""The history stage: the change history of each file of a release, for the DOA expert rule.

Avelino et al. 2016 (section III-A, step 3) trace each file of the snapshot with
``git log --find-renames``. Here: ``git log --no-merges --no-mailmap --topo-order
--find-renames --name-status`` from the release commit (git's default rename similarity, 50%,
and rename limit; pack mmaps capped at ``PACK_LIMIT``). The log is read newest first and each
path of the tag is followed back through its renames: ``R old new`` moves the trace from ``new`` to ``old`` and counts as a
change; ``A`` is the creating commit (FA = 1) and ends the trace, so an older file of the same
name is another file; ``M`` and ``T`` are changes; ``D`` and every path that does not reach a
path of the tag are ignored. Lookups within one commit use the state after it. Merges are left
out, so a rename made only in a merge resolution breaks the trace. Only paths of the tag
are kept.

The ``history`` table has one row per path of the tag and git author (name, e-mail):
``fa`` (1 if that author made the creating commit), ``dl`` (the author's changes), ``ac``
(the other authors' changes). It holds names and e-mails, as the units table does; the
metrics built from it do not. ``doa_experts`` maps the authors to persons and firms with the
identity and affiliation adapters (firms by e-mail, with no date) and returns the DOA
authors of each file per layer.
"""

from __future__ import annotations

import codecs
import os
import shutil
import subprocess
from collections.abc import Iterable, Iterator
from pathlib import Path

import duckdb

from kota.adapters.base import AffiliationAdapter, IdentityAdapter
from kota.metrics.doa import authors
from kota.stages.measure import LAYERS, _lit, _table

FORMAT = "%x00%an%x00%ae"
PACK_LIMIT = "512m"
_BATCH = 200_000

Change = tuple[str, ...]
Commit = tuple[str, str, list[Change]]


def log_argv(mirror: str | os.PathLike, rev: str) -> list[str]:
    return ["git", "--git-dir", str(mirror), "-c", "core.quotePath=false",
            "-c", f"core.packedGitLimit={PACK_LIMIT}", "log", "--no-merges",
            "--no-mailmap", "--topo-order", "--find-renames", "--name-status",
            f"--format={FORMAT}", rev]


def _unquote(path: str) -> str:
    if len(path) > 1 and path[0] == path[-1] == '"':
        return codecs.escape_decode(path[1:-1].encode("utf-8"))[0].decode("utf-8", "replace")
    return path


def parse_log(lines: Iterable[str]) -> Iterator[Commit]:
    """(author name, author e-mail, changes) per commit of a ``log_argv`` output."""
    head: tuple[str, str] | None = None
    changes: list[Change] = []
    for line in lines:
        line = line.rstrip("\n")
        if line.startswith("\0"):
            if head is not None:
                yield (*head, changes)
            parts = line.split("\0")
            head, changes = (parts[1], parts[2] if len(parts) > 2 else ""), []
        elif "\t" in line and head is not None:
            status, *paths = line.split("\t")
            changes.append((status, *map(_unquote, paths)))
    if head is not None:
        yield (*head, changes)


def trace(commits: Iterable[Commit], paths: Iterable[str]) -> Iterator[tuple[str, str, str, int]]:
    """(path at the tag, author name, author e-mail, FA) per change, newest commit first."""
    alive = {p: p for p in paths}
    for name, email, changes in commits:
        drop: list[str] = []
        moves: list[tuple[str, str]] = []
        for status, *ps in changes:
            kind = status[:1]
            if kind == "R" and len(ps) == 2:
                final = alive.get(ps[1])
                if final is not None:
                    yield final, name, email, 0
                    drop.append(ps[1])
                    moves.append((ps[0], final))
            elif kind in ("A", "M", "T") and ps:
                final = alive.get(ps[0])
                if final is not None:
                    yield final, name, email, int(kind == "A")
                    if kind == "A":
                        drop.append(ps[0])
        for p in drop:
            alive.pop(p, None)
        alive.update(moves)


def tag_paths(mirror: str | os.PathLike, rev: str) -> list[str]:
    out = subprocess.run(["git", "--git-dir", str(mirror), "ls-tree", "-r", "-z", "--name-only", rev],
                         check=True, capture_output=True).stdout
    return [p.decode("utf-8", "replace") for p in out.split(b"\0") if p]


def _flush(con, buf: tuple[list, list, list]) -> None:
    if buf[0]:
        con.execute("INSERT INTO kota_hc SELECT unnest(?::INTEGER[]), unnest(?::INTEGER[]), "
                    "unnest(?::TINYINT[])", list(buf))
        for b in buf:
            b.clear()


def write_history(
    changes: Iterable[tuple[str, str, str, int]],
    out: str | os.PathLike,
    *,
    memory_limit: str = "2GB",
) -> dict:
    """Write the ``history`` Parquet file from ``trace`` rows; return row counts."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.parent / f".{out.name}.tmp"
    tmp_dir = out.parent / f".{out.stem}.duckdb-tmp"
    paths: dict[str, int] = {}
    devs: dict[tuple[str, str], int] = {}
    n = 0
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        con.execute(f"SET temp_directory={_lit(tmp_dir)}")
        con.execute("CREATE TEMP TABLE kota_hc (path_id INTEGER, dev_id INTEGER, fa TINYINT)")
        buf: tuple[list, list, list] = ([], [], [])
        for path, name, email, fa in changes:
            buf[0].append(paths.setdefault(path, len(paths)))
            buf[1].append(devs.setdefault((name, email), len(devs)))
            buf[2].append(fa)
            n += 1
            if len(buf[0]) >= _BATCH:
                _flush(con, buf)
        _flush(con, buf)
        _table(con, "kota_hp", {"path_id": ("INTEGER", list(paths.values())),
                                "path": ("VARCHAR", list(paths))})
        _table(con, "kota_hd", {"dev_id": ("INTEGER", list(devs.values())),
                                "author_name": ("VARCHAR", [d[0] for d in devs]),
                                "author_email": ("VARCHAR", [d[1] for d in devs])})
        con.execute(f"""
            COPY (
              WITH g AS (SELECT path_id, dev_id, max(fa)::INTEGER AS fa, count(*)::BIGINT AS dl
                         FROM kota_hc GROUP BY ALL)
              SELECT p.path, d.author_name, d.author_email, g.fa, g.dl,
                     (sum(g.dl) OVER (PARTITION BY g.path_id) - g.dl)::BIGINT AS ac
              FROM g JOIN kota_hp p USING (path_id) JOIN kota_hd d USING (dev_id)
              ORDER BY p.path, g.dl DESC, g.dev_id
            ) TO {_lit(tmp)} (FORMAT parquet)""")
        rows = con.execute(f"SELECT count(*) FROM read_parquet({_lit(tmp)})").fetchone()[0]
        os.replace(tmp, out)
        return {"changes": n, "rows": rows, "paths": len(paths), "authors": len(devs)}
    finally:
        con.close()
        tmp.unlink(missing_ok=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)


def history(
    mirror: str | os.PathLike,
    rev: str,
    out: str | os.PathLike,
    *,
    memory_limit: str = "2GB",
    stderr: str | os.PathLike | None = None,
) -> dict:
    """Stream the log of ``rev`` from ``mirror`` (read only) into the ``history`` table at ``out``."""
    paths = tag_paths(mirror, rev)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    err = open(stderr, "w") if stderr else subprocess.DEVNULL
    try:
        proc = subprocess.Popen(log_argv(mirror, rev), stdout=subprocess.PIPE, stderr=err,
                                text=True, errors="replace")
        commits = 0

        def counted():
            nonlocal commits
            for c in parse_log(proc.stdout):
                commits += 1
                yield c

        try:
            stats = write_history(trace(counted(), paths), out, memory_limit=memory_limit)
        finally:
            proc.stdout.close()
            code = proc.wait()
        if code != 0:
            raise RuntimeError(f"git log of {rev} failed with exit code {code}")
    finally:
        if stderr:
            err.close()
    return {**stats, "commits": commits, "tag_paths": len(paths)}


def doa_experts(
    history_table: str | os.PathLike,
    identity: IdentityAdapter,
    affiliation: AffiliationAdapter,
    *,
    con: duckdb.DuckDBPyConnection | None = None,
    memory_limit: str = "2GB",
) -> dict[str, dict[str, set[str]]]:
    """DOA authors per layer and path: persons by ``identity``, firms by ``affiliation``.

    A holder's FA is 1 if one of its git authors created the file and its DL sums theirs; AC
    is every other change to the file. ``LAYERS`` holders are excluded as authors.
    """
    own = con is None
    con = duckdb.connect() if own else con
    try:
        if own:
            con.execute(f"SET memory_limit={_lit(memory_limit)}")
        con.execute(f"CREATE OR REPLACE TEMP VIEW kota_hist AS SELECT * FROM read_parquet({_lit(Path(history_table))})")
        pairs = con.execute("SELECT DISTINCT coalesce(author_name, ''), coalesce(author_email, '') "
                            "FROM kota_hist").fetchall()
        _table(con, "kota_hperson", {
            "author_name": ("VARCHAR", [n for n, _ in pairs]),
            "author_email": ("VARCHAR", [e for _, e in pairs]),
            "holder": ("VARCHAR", [identity.person(n, e) for n, e in pairs]),
        })
        emails = sorted({e for _, e in pairs})
        _table(con, "kota_horg", {
            "author_email": ("VARCHAR", emails),
            "holder": ("VARCHAR", [affiliation.organization(e) for e in emails]),
        })
        cur = con.execute("""
            SELECT 'person' AS layer, h.path, p.holder, max(h.fa) AS fa, sum(h.dl)::BIGINT AS dl
            FROM kota_hist h JOIN kota_hperson p
              ON coalesce(h.author_name, '') = p.author_name AND coalesce(h.author_email, '') = p.author_email
            GROUP BY ALL
            UNION ALL
            SELECT 'firm' AS layer, h.path, o.holder, max(h.fa) AS fa, sum(h.dl)::BIGINT AS dl
            FROM kota_hist h JOIN kota_horg o ON coalesce(h.author_email, '') = o.author_email
            GROUP BY ALL
            ORDER BY layer, path""")
        out: dict[str, dict[str, set[str]]] = {layer: {} for layer in LAYERS}
        key, group = None, {}
        while batch := cur.fetchmany(_BATCH):
            for layer, path, holder, fa, dl in batch:
                if (layer, path) != key:
                    if key is not None:
                        out[key[0]][key[1]] = authors(group, LAYERS[key[0]])
                    key, group = (layer, path), {}
                group[holder] = (fa, dl)
        if key is not None:
            out[key[0]][key[1]] = authors(group, LAYERS[key[0]])
        for t in ("kota_hperson", "kota_horg"):
            con.execute(f"DROP TABLE IF EXISTS {t}")
        con.execute("DROP VIEW IF EXISTS kota_hist")
        return out
    finally:
        if own:
            con.close()
