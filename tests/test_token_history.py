import sqlite3
from datetime import datetime

import duckdb
import pytest

from kota.sources import token_history as th

HISTORY_COLUMNS = (
    "file_path VARCHAR, token_id BIGINT, token VARCHAR, born_sha VARCHAR, "
    "born_in_merge INTEGER, copy_of BIGINT, died_sha VARCHAR, tip_index BIGINT, "
    "mainline_in_sha VARCHAR, mainline_in_ts BIGINT, mainline_out_sha VARCHAR, "
    "mainline_out_ts BIGINT, origin_path VARCHAR, origin_token_id BIGINT, "
    "origin_born_sha VARCHAR, move_mode VARCHAR")

# (path, id, token, born, died, tip, in, out, origin born)
ROWS = [
    ("a.c", 0, "begin_unit|language=C", "c1", None, 0, "c1", None, "c1"),
    ("a.c", 1, "name|x", "c1", None, 1, "c1", None, "c1"),
    ("a.c", 2, "name|y", "c1", "c2", None, "c1", "c2", "c1"),
    ("a.c", 3, "literal|1", "c2", None, None, "c2", "c3", "c2"),
    ("a.c", 3, "literal|1", "c2", None, 2, "c4", None, "c2"),
    ("a.c", 4, "name|z", "s1", "s2", None, None, None, "s1"),
    ("a.c", 5, "|", "c1", None, 3, "c1", None, "c1"),
    ("a.c", 6, "end_function", "c1", None, 4, "c1", None, "c1"),
    ("a.c", 7, "DECL|f|int|f", "c1", None, 5, "c1", None, "c1"),
    ("a.c", 8, "name|w", "c1", "c2", None, "c1", "c2", "c1"),
    ("gpu_7_sh_mask.h", 0, "name|q", "c1", None, 0, "c1", None, "c1"),
    ("b.c", 0, "name|x", "c3", None, 0, "c3", None, "c1"),
]

COMMITS = [
    ("c1", "o1", "Ann", "ann@example.org", datetime(2020, 1, 1)),
    ("c2", "o2", "Bob", "bob@example.org", datetime(2021, 1, 1)),
    ("c3", "o3", "Bob", "bob@example.org", datetime(2022, 1, 1)),
    ("c4", "o4", "Ann", "ann@example.org", datetime(2023, 1, 1)),
    ("s1", "os1", "Cid", "cid@example.org", datetime(2021, 6, 1)),
    ("s2", "os2", "Ann", "ann@example.org", datetime(2021, 7, 1)),
]


@pytest.fixture
def data(tmp_path):
    con = duckdb.connect()
    con.execute(f"CREATE TABLE h ({HISTORY_COLUMNS})")
    for path, tid, tok, born, died, tip, m_in, m_out, origin in ROWS:
        con.execute("INSERT INTO h VALUES (?, ?, ?, ?, 0, NULL, ?, ?, ?, 1, ?, ?, ?, ?, ?, "
                    "'moves')", [path, tid, tok, born, died, tip, m_in, m_out,
                                 2 if m_out else None, path, tid, origin])
    con.execute("CREATE TABLE c (sha VARCHAR, original_sha VARCHAR, author_name VARCHAR, "
                "author_email VARCHAR, author_time TIMESTAMP)")
    con.executemany("INSERT INTO c VALUES (?, ?, ?, ?, ?)", COMMITS)
    history, commits = tmp_path / "history.parquet", tmp_path / "commits.parquet"
    con.execute(f"COPY h TO '{history}' (FORMAT parquet)")
    con.execute(f"COPY c TO '{commits}' (FORMAT parquet)")
    return history, commits


def fetch(rel):
    return sorted(rel.fetchall(), key=lambda r: (r[0], r[1], r[5] or ""))


def test_one_unit_per_path_added_and_removed_commit(data):
    history, commits = data
    con = duckdb.connect()
    rel = th.units(history, commits, con)
    assert rel.columns == ["path", "commit", "author_name", "author_email", "author_time",
                           "died_commit", "died_author_name", "died_author_email",
                           "died_time", "alive", "count"]
    assert fetch(rel) == [
        ("a.c", "o1", "Ann", "ann@example.org", datetime(2020, 1, 1),
         None, None, None, None, True, 1),
        ("a.c", "o1", "Ann", "ann@example.org", datetime(2020, 1, 1),
         "o2", "Bob", "bob@example.org", datetime(2021, 1, 1), False, 2),
        # two mainline intervals, one token
        ("a.c", "o2", "Bob", "bob@example.org", datetime(2021, 1, 1),
         None, None, None, None, True, 1),
        ("b.c", "o3", "Bob", "bob@example.org", datetime(2022, 1, 1),
         None, None, None, None, True, 1),
    ]


def test_origin_credits_moved_code_to_its_first_author(data):
    history, commits = data
    rows = fetch(th.units(history, commits, duckdb.connect(), origin=True))
    assert [r for r in rows if r[0] == "b.c"] == [
        ("b.c", "o1", "Ann", "ann@example.org", datetime(2020, 1, 1),
         None, None, None, None, True, 1)]


def test_side_branch_tokens_only_on_request(data):
    history, commits = data
    rows = fetch(th.units(history, commits, duckdb.connect(), mainline_only=False))
    assert ("a.c", "os1", "Cid", "cid@example.org", datetime(2021, 6, 1),
            "os2", "Ann", "ann@example.org", datetime(2021, 7, 1), False, 1) in rows
    assert len(rows) == 5


def test_a_sha_without_a_commit_row_keeps_the_cregit_sha(data, tmp_path):
    history, _ = data
    empty = tmp_path / "empty.parquet"
    duckdb.connect().execute(
        "COPY (SELECT ''::VARCHAR AS sha, ''::VARCHAR AS original_sha, ''::VARCHAR AS "
        "author_name, ''::VARCHAR AS author_email, NULL::TIMESTAMP AS author_time "
        f"WHERE false) TO '{empty}' (FORMAT parquet)")
    rows = fetch(th.units(history, empty, duckdb.connect()))
    assert {(r[1], r[5]) for r in rows} == {("c1", None), ("c1", "c2"), ("c2", None),
                                             ("c3", None)}


def test_write_units_in_chunks_matches_one_pass(data, tmp_path):
    history, commits = data
    out = th.write_units(history, commits, tmp_path / "out" / "units.parquet", chunks=3)
    con = duckdb.connect()
    assert fetch(con.sql(f"FROM read_parquet('{out}')")) == fetch(
        th.units(history, commits, con))
    assert [p.name for p in out.parent.iterdir()] == ["units.parquet"]


@pytest.mark.parametrize("token, is_structural", [
    ("begin_unit|language=C", True), ("begin_function", True), ("end_function", True),
    ("DECL|f|int|f", True), ("|", True), ("", True), ("begin_if", True),
    ("noseparator", True), ("x|", True), ("|x", True),
    ("name|x", False), ("literal|\"a|b\"", False), ("comment|/* begin_unit */", False),
    ("begin_if|x", False),
])
def test_structural_follows_classify_and_skip(token, is_structural):
    got, = duckdb.connect().execute(f"SELECT {th.structural('t')} FROM (SELECT ? AS t)",
                                    [token]).fetchone()
    assert got is is_structural


def test_write_commits_maps_the_cregit_sha_and_reads_the_author(tmp_path):
    db = tmp_path / "cregit.db"
    with sqlite3.connect(db) as src:
        src.execute("CREATE TABLE commits (cid, autname, autemail, autdate, comname, "
                    "comemail, comdate, summary, ismerge)")
        src.execute("CREATE TABLE commitmap (cid, originalcid, repo)")
        src.executemany("INSERT INTO commits VALUES (?, ?, ?, ?, '', '', '', '', 0)", [
            ("c1", "Ann, \"A\"", "ann@example.org", "2020-01-02 03:04:05"),
            ("c2", "Bob", "bob@example.org", "2021-01-01 00:00:00")])
        src.execute("INSERT INTO commitmap VALUES ('c1', 'o1', NULL)")
    out = th.write_commits(db, tmp_path / "commits.parquet")
    rows = duckdb.connect().sql(f"FROM read_parquet('{out}') ORDER BY sha").fetchall()
    assert rows == [("c1", "o1", "Ann, \"A\"", "ann@example.org", datetime(2020, 1, 2, 3, 4, 5)),
                    ("c2", "c2", "Bob", "bob@example.org", datetime(2021, 1, 1))]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["commits.parquet", "cregit.db"]
