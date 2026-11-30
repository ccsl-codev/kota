"""The cregit-token-pipeline dataset (``*-dataset.parquet``) as a KOTA source. Read only.

The units follow the ICSME rules: content tokens only (``is_structural = 0``), and the
generated AMD register headers (``*_enum.h``, ``*_offset.h``, ``*_sh_mask.h``) left out.
A unit row is one (file, commit, author) with its token count.

``dataset-person`` and ``dataset-firm`` read the dataset's own ``personid`` and ``firm``
columns, for parity with the ICSME page: a person is ``personid`` (the lower-cased e-mail
when it is NULL), keyed into a pseudonym; a firm is ``firm`` of the lower-cased e-mail, with
``''``, ``(Unknown)``, ``(Independent)`` and ``(Pre-git import)`` mapped to the KOTA pseudo ids.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

import duckdb

from kota.adapters.base import INDEPENDENT, PRE_GIT_IMPORT, UNKNOWN
from kota.adapters.identity import _resolve, pseudonym

GENERATED_HEADER_SUFFIXES = ("_enum.h", "_offset.h", "_sh_mask.h")
DATASET_PSEUDO_FIRMS = {
    "": UNKNOWN,
    "(Unknown)": UNKNOWN,
    "(Independent)": INDEPENDENT,
    "(Pre-git import)": PRE_GIT_IMPORT,
}


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _source(dataset: str | os.PathLike) -> str:
    return f"read_parquet({_lit(Path(dataset))})"


def _connect(memory_limit: str) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute(f"SET memory_limit={_lit(memory_limit)}")
    return con


def content_filter() -> str:
    preds = ["is_structural = 0"] + [
        "file_path NOT LIKE " + _lit("%" + s.replace("_", "\\_")) + " ESCAPE '\\'"
        for s in GENERATED_HEADER_SUFFIXES
    ]
    return " AND ".join(preds)


def units_query(dataset: str | os.PathLike) -> str:
    return f"""
        SELECT file_path AS path, original_commit_sha AS "commit", author_name, author_email,
               try_strptime(author_date, '%Y-%m-%d %H:%M:%S') AS author_time,
               count(*)::BIGINT AS "count"
        FROM {_source(dataset)}
        WHERE {content_filter()}
        GROUP BY ALL"""


def units(dataset: str | os.PathLike, con: duckdb.DuckDBPyConnection) -> duckdb.DuckDBPyRelation:
    return con.sql(units_query(dataset))


def write_units(dataset: str | os.PathLike, out: str | os.PathLike,
                memory_limit: str = "2GB") -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    con = _connect(memory_limit)
    try:
        con.execute(f"COPY ({units_query(dataset)}) TO {_lit(out)} (FORMAT parquet)")
    finally:
        con.close()
    return out


def _fetch(dataset: str | os.PathLike, sql: str, con: duckdb.DuckDBPyConnection | None,
           memory_limit: str) -> list[tuple]:
    own = con is None
    con = _connect(memory_limit) if own else con
    try:
        return con.execute(sql.format(src=_source(dataset))).fetchall()
    finally:
        if own:
            con.close()


def identity_pairs(dataset: str | os.PathLike, con: duckdb.DuckDBPyConnection | None = None,
                   memory_limit: str = "2GB") -> list[tuple[str, str]]:
    """Every (name, e-mail) of the authors and committers, as ``CregitUnify`` reads them."""
    rows = _fetch(dataset, """
        SELECT coalesce(author_name, ''), coalesce(author_email, '') FROM {src}
        UNION
        SELECT coalesce(committer_name, ''), coalesce(committer_email, '') FROM {src}""",
                  con, memory_limit)
    return sorted(rows)


class DatasetPerson:
    name = "dataset-person"

    def __init__(self, persons: Mapping[tuple[str, str], str | None],
                 secret: bytes | None = None) -> None:
        self._secret = _resolve(secret)
        self._ids = {
            (n, e): pseudonym(pid or e.lower(), self._secret) for (n, e), pid in persons.items()
        }

    def person(self, author_name: str, author_email: str) -> str:
        pid = self._ids.get((author_name, author_email))
        return pid if pid is not None else pseudonym((author_email or "").lower(), self._secret)

    @classmethod
    def from_dataset(cls, dataset: str | os.PathLike, con: duckdb.DuckDBPyConnection | None = None,
                     secret: bytes | None = None, memory_limit: str = "2GB") -> DatasetPerson:
        rows = _fetch(dataset, """
            SELECT DISTINCT coalesce(author_name, ''), coalesce(author_email, ''), personid
            FROM {src}""", con, memory_limit)
        return cls({(n, e): pid for n, e, pid in rows}, secret)


class DatasetFirm:
    name = "dataset-firm"

    def __init__(self, firms: Mapping[str, str | None]) -> None:
        self._firms = {e.lower(): DATASET_PSEUDO_FIRMS.get(f or "", f) for e, f in firms.items()}

    def organization(self, author_email: str, when: datetime | None = None) -> str:
        return self._firms.get((author_email or "").lower(), UNKNOWN)

    @classmethod
    def from_dataset(cls, dataset: str | os.PathLike, con: duckdb.DuckDBPyConnection | None = None,
                     memory_limit: str = "2GB") -> DatasetFirm:
        rows = _fetch(dataset, """
            SELECT DISTINCT lower(coalesce(author_email, '')), firm FROM {src}""",
                      con, memory_limit)
        return cls(dict(rows))

