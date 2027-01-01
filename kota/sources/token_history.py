"""The full token history of cregit-history (``history-<mode>.parquet``) as a KOTA source.
Read only.

The history has one row per token and mainline interval, with cregit SHAs. A unit row here is
one (path, added commit, removed commit) with its token count: the tokens of ``path`` that
``commit`` added and ``died_commit`` removed. ``died_commit`` is NULL for the tokens alive at
the tag of the history (``tip_index`` set). The SHAs are mapped to the original SHAs, and each
commit gets its author, through a commits table (``write_commits`` makes it from the cregit
database).

The ICSME content rule applies: the structural tokens (the rule of ``classify_and_skip`` of
``cregit-history/generate_dataset``, on the token text) and the generated AMD register headers
are left out. By default the tokens that never reached the mainline (born and removed on a side
branch) are left out too.

The author times are as git records them: one kernel commit is dated 2085 and some 1970-01
(Unix time 0). A time series must drop both.

Two attribution values for contribution concentration come from the history. They count the
whole history up to the tag: deleted code counts the same as surviving code.

- ``history-token-lineages`` (``write_lineage_units``): one unit is one token lineage of
  ``kota.stages.history_measures.write_lineages`` (a token and its moves count once), alive or
  deleted, credited to the commit of its first birth. Its path is the path of the alive token, or
  the last path of a deleted one.
- ``history-commits`` (``write_commit_units``): one unit is one file change, a pair of a path and
  a commit that added or removed at least one token of that path (moves too). A commit that
  changes n files counts n times; ``count`` is always 1.

Both unit tables have the columns of the measure stage (path, commit, author_name,
author_email, author_time, count) and ``at_tag``: true when the path holds a token that is alive
at the tag.
"""

from __future__ import annotations

import csv
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

import duckdb

from kota.sources.ctp_dataset import GENERATED_HEADER_SUFFIXES, _connect, _lit

COMMIT_COLUMNS = ("sha", "original_sha", "author_name", "author_email", "author_time")
LINEAGE_ATTRIBUTION = "history-token-lineages"
COMMIT_ATTRIBUTION = "history-commits"
HISTORY_ATTRIBUTIONS = (LINEAGE_ATTRIBUTION, COMMIT_ATTRIBUTION)


def structural(token: str = "token") -> str:
    """SQL: true for a structural token of the cregit token text."""
    return (f"({token} LIKE 'begin\\_unit%' ESCAPE '\\' OR {token} LIKE 'DECL|%' "
            f"OR {token} = '|' OR coalesce({token}, '') = '' "
            f"OR regexp_full_match({token}, '(begin|end)_[a-z_]+') "
            f"OR NOT regexp_full_match({token}, '.+?\\|.+'))")


def content_filter(path: str = "file_path", token: str = "token") -> str:
    preds = [f"NOT {structural(token)}"] + [
        f"{path} NOT LIKE " + _lit("%" + s.replace("_", "\\_")) + " ESCAPE '\\'"
        for s in GENERATED_HEADER_SUFFIXES
    ]
    return " AND ".join(preds)


def units_query(history: str | os.PathLike, commits: str | os.PathLike, *,
                origin: bool = False, mainline_only: bool = True,
                where: str | None = None) -> str:
    """origin: credit moved code to the author of its first birth (``origin_born_sha``),
    not to the commit that moved it. where: an extra predicate on the history rows."""
    born = "origin_born_sha" if origin else "born_sha"
    preds = [content_filter()] + ([where] if where else [])
    keep = "WHERE on_mainline" if mainline_only else ""
    return f"""
        WITH tok AS (
            SELECT file_path, token_id, any_value({born}) AS born_sha,
                   any_value(died_sha) AS died_sha,
                   bool_or(tip_index IS NOT NULL) AS alive,
                   bool_or(mainline_in_sha IS NOT NULL) AS on_mainline
            FROM read_parquet({_lit(Path(history))})
            WHERE {" AND ".join(preds)}
            GROUP BY file_path, token_id
        ), c AS (SELECT * FROM read_parquet({_lit(Path(commits))}))
        SELECT t.file_path AS path,
               coalesce(b.original_sha, t.born_sha) AS "commit",
               b.author_name, b.author_email, b.author_time,
               CASE WHEN NOT t.alive THEN coalesce(d.original_sha, t.died_sha) END
                   AS died_commit,
               d.author_name AS died_author_name, d.author_email AS died_author_email,
               d.author_time AS died_time,
               t.alive,
               count(*)::BIGINT AS "count"
        FROM (SELECT * FROM tok {keep}) t
        LEFT JOIN c b ON b.sha = t.born_sha
        LEFT JOIN c d ON d.sha = t.died_sha AND NOT t.alive
        GROUP BY ALL"""


def units(history: str | os.PathLike, commits: str | os.PathLike,
          con: duckdb.DuckDBPyConnection, **kw) -> duckdb.DuckDBPyRelation:
    return con.sql(units_query(history, commits, **kw))


def write_units(history: str | os.PathLike, commits: str | os.PathLike,
                out: str | os.PathLike, *, memory_limit: str = "4GB", chunks: int = 1,
                temp_directory: str | os.PathLike | None = None, **kw) -> Path:
    """Write the units to one parquet. chunks > 1 groups the paths in that many hash chunks,
    one at a time, so that the grouping of the whole kernel fits the memory limit."""
    return _write_chunks(lambda where: units_query(history, commits, where=where, **kw), out,
                         memory_limit=memory_limit, chunks=chunks, temp_directory=temp_directory)


def _write_chunks(query, out: str | os.PathLike, *, memory_limit: str, chunks: int,
                  temp_directory: str | os.PathLike | None) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    con = _connect(memory_limit)
    work = Path(tempfile.mkdtemp(prefix=out.name + ".", dir=out.parent))
    try:
        con.execute("SET preserve_insertion_order=false")
        con.execute(f"SET temp_directory={_lit(temp_directory or work / 'tmp')}")
        for k in range(chunks):
            where = f"hash(file_path) % {chunks} = {k}" if chunks > 1 else None
            con.execute(f"COPY ({query(where)}) TO {_lit(work / f'part-{k:03d}.parquet')} "
                        "(FORMAT parquet)")
        con.execute(f"COPY (SELECT * FROM read_parquet({_lit(work / 'part-*.parquet')})) "
                    f"TO {_lit(out)} (FORMAT parquet)")
    finally:
        con.close()
        shutil.rmtree(work, ignore_errors=True)
    return out


def lineage_units_query(lineages: str | os.PathLike, commits: str | os.PathLike) -> str:
    """The ``history-token-lineages`` units of the lineage parts (a file or a glob)."""
    return f"""
        WITH l AS (
            SELECT path, born_sha, "count",
                   bool_or(alive) OVER (PARTITION BY path) AS at_tag
            FROM read_parquet({_lit(lineages)})
        ), c AS (SELECT * FROM read_parquet({_lit(Path(commits))}))
        SELECT l.path, coalesce(c.original_sha, l.born_sha) AS "commit",
               c.author_name, c.author_email, c.author_time,
               sum(l."count")::BIGINT AS "count", l.at_tag
        FROM l LEFT JOIN c ON c.sha = l.born_sha
        GROUP BY ALL"""


def write_lineage_units(lineages: str | os.PathLike, commits: str | os.PathLike,
                        out: str | os.PathLike, *, memory_limit: str = "4GB",
                        temp_directory: str | os.PathLike | None = None) -> Path:
    return _write_chunks(lambda _: lineage_units_query(lineages, commits), out,
                         memory_limit=memory_limit, chunks=1, temp_directory=temp_directory)


def commit_units_query(history: str | os.PathLike, commits: str | os.PathLike, *,
                       where: str | None = None) -> str:
    """The ``history-commits`` units: one row per path and original commit that added
    (``born_sha``) or removed (``died_sha``, for a token not alive at the tag) a token of that
    path. Only tokens that reached the mainline count, as in ``units_query``."""
    preds = [content_filter()] + ([where] if where else [])
    return f"""
        WITH tok AS (
            SELECT file_path, any_value(born_sha) AS born_sha, any_value(died_sha) AS died_sha,
                   bool_or(tip_index IS NOT NULL) AS alive
            FROM read_parquet({_lit(Path(history))})
            WHERE {" AND ".join(preds)}
            GROUP BY file_path, token_id
            HAVING bool_or(mainline_in_sha IS NOT NULL)
        ), p AS (
            SELECT file_path, bool_or(alive) AS at_tag FROM tok GROUP BY file_path
        ), ch AS (
            SELECT file_path, born_sha AS sha FROM tok WHERE born_sha IS NOT NULL
            UNION
            SELECT file_path, died_sha AS sha FROM tok WHERE NOT alive AND died_sha IS NOT NULL
        ), c AS (SELECT * FROM read_parquet({_lit(Path(commits))}))
        SELECT DISTINCT ch.file_path AS path, coalesce(c.original_sha, ch.sha) AS "commit",
               c.author_name, c.author_email, c.author_time, 1::BIGINT AS "count", p.at_tag
        FROM ch JOIN p USING (file_path) LEFT JOIN c ON c.sha = ch.sha"""


def write_commit_units(history: str | os.PathLike, commits: str | os.PathLike,
                       out: str | os.PathLike, *, memory_limit: str = "4GB", chunks: int = 1,
                       temp_directory: str | os.PathLike | None = None) -> Path:
    """Write the ``history-commits`` units to one parquet; chunks as in ``write_units``."""
    return _write_chunks(lambda where: commit_units_query(history, commits, where=where), out,
                         memory_limit=memory_limit, chunks=chunks, temp_directory=temp_directory)


def write_commits(cregit_db: str | os.PathLike, out: str | os.PathLike,
                  memory_limit: str = "2GB") -> Path:
    """The commits table of the history: cregit SHA, original SHA and author, from the
    ``commits`` and ``commitmap`` tables of a cregit database. Read only on the database."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"file:{Path(cregit_db)}?mode=ro", uri=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        tsv = Path(tmp) / "commits.csv"
        try:
            rows = src.execute("""
                SELECT c.cid, coalesce(m.originalcid, c.cid), c.autname, c.autemail, c.autdate
                FROM commits c LEFT JOIN commitmap m ON m.cid = c.cid""")
            with open(tsv, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                while batch := rows.fetchmany(100_000):
                    w.writerows(batch)
        finally:
            src.close()
        con = _connect(memory_limit)
        try:
            cols = dict(zip(COMMIT_COLUMNS, ["VARCHAR"] * 5))
            con.execute(f"""
                COPY (SELECT sha, original_sha, author_name, author_email,
                             try_strptime(author_time, '%Y-%m-%d %H:%M:%S') AS author_time
                      FROM read_csv({_lit(tsv)}, header=false, quote='"', escape='"',
                                    auto_detect=false, columns={cols!r}))
                TO {_lit(out)} (FORMAT parquet)""")
        finally:
            con.close()
    return out
