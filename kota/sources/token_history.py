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
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    con = _connect(memory_limit)
    work = Path(tempfile.mkdtemp(prefix=out.name + ".", dir=out.parent))
    try:
        con.execute("SET preserve_insertion_order=false")
        con.execute(f"SET temp_directory={_lit(temp_directory or work / 'tmp')}")
        for k in range(chunks):
            where = f"hash(file_path) % {chunks} = {k}" if chunks > 1 else None
            q = units_query(history, commits, where=where, **kw)
            con.execute(f"COPY ({q}) TO {_lit(work / f'part-{k:03d}.parquet')} "
                        "(FORMAT parquet)")
        con.execute(f"COPY (SELECT * FROM read_parquet({_lit(work / 'part-*.parquet')})) "
                    f"TO {_lit(out)} (FORMAT parquet)")
    finally:
        con.close()
        shutil.rmtree(work, ignore_errors=True)
    return out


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
