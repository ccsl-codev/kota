import os
import subprocess

import duckdb
import pytest

from kota.adapters.base import INDEPENDENT, UNKNOWN
from kota.stages.history import doa_experts, history, parse_log, trace, write_history

A = ("Alice Example", "alice@corp.test")
B = ("Bob Sample", "bob@other.test")
C = ("Carol Person", "carol@nowhere.test")


def read(path):
    con = duckdb.connect()
    rel = con.sql(f"SELECT * FROM read_parquet('{path}')")
    rows = {(r[0], r[1]): r[2:] for r in rel.fetchall()}
    con.close()
    return rows


def test_parse_log():
    text = ("\0Alice Example\0alice@corp.test\n\nM\tnet/a.c\nR087\told.c\tnew.c\n"
            "\0Bob Sample\0bob@other.test\n\nA\t\"sp\\303\\251cial.c\"\n"
            "\0Carol Person\0carol@nowhere.test\n")
    assert list(parse_log(text.splitlines(keepends=True))) == [
        (*A, [("M", "net/a.c"), ("R087", "old.c", "new.c")]),
        (*B, [("A", "spécial.c")]),
        (*C, []),
    ]


def test_trace_follows_renames_and_stops_at_creation():
    commits = [  # newest first
        (*A, [("M", "b.c"), ("M", "gone.c")]),
        (*B, [("R100", "a.c", "b.c")]),
        (*C, [("M", "a.c")]),
        (*A, [("A", "a.c")]),
        (*B, [("D", "a.c")]),
        (*B, [("M", "a.c")]),
    ]
    assert list(trace(commits, ["b.c"])) == [
        ("b.c", *A, 0), ("b.c", *B, 0), ("b.c", *C, 0), ("b.c", *A, 1)]


def test_trace_uses_the_state_after_each_commit():
    commits = [(*A, [("A", "a.c"), ("R090", "a.c", "b.c")]), (*B, [("M", "a.c")])]
    assert list(trace(commits, ["a.c", "b.c"])) == [("a.c", *A, 1), ("b.c", *A, 0), ("b.c", *B, 0)]


def test_write_history(tmp_path):
    rows = [("x.c", *A, 0), ("x.c", *B, 0), ("x.c", *A, 1), ("y.c", *C, 1)]
    stats = write_history(rows, tmp_path / "h.parquet", memory_limit="256MB")
    assert stats == {"changes": 4, "rows": 3, "paths": 2, "authors": 3}
    assert read(tmp_path / "h.parquet") == {
        ("x.c", A[0]): (A[1], 1, 2, 1), ("x.c", B[0]): (B[1], 0, 1, 2), ("y.c", C[0]): (C[1], 1, 1, 0)}


def _git(repo, *args, who=A):
    env = {**os.environ, "GIT_AUTHOR_NAME": who[0], "GIT_AUTHOR_EMAIL": who[1],
           "GIT_COMMITTER_NAME": who[0], "GIT_COMMITTER_EMAIL": who[1],
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    body = "".join(f"line {i}\n" for i in range(40))
    (repo / "a.c").write_text(body)
    (repo / "gone.c").write_text("x\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "one")
    (repo / "a.c").write_text(body + "more\n")
    _git(repo, "commit", "-q", "-am", "two", who=B)
    _git(repo, "rm", "-q", "gone.c", who=B)
    _git(repo, "mv", "a.c", "b.c", who=C)
    _git(repo, "commit", "-q", "-m", "three", who=C)
    _git(repo, "tag", "v1")
    (repo / "b.c").write_text(body + "after the tag\n")
    _git(repo, "commit", "-q", "-am", "four", who=C)
    return repo


def test_history_end_to_end(repo, tmp_path):
    out = tmp_path / "out" / "history.parquet"
    stats = history(repo / ".git", "v1", out, memory_limit="256MB", stderr=out.parent / "git.stderr")
    assert stats["commits"] == 3 and stats["tag_paths"] == 1 and stats["rows"] == 3
    assert read(out) == {("b.c", A[0]): (A[1], 1, 1, 2), ("b.c", B[0]): (B[1], 0, 1, 2),
                         ("b.c", C[0]): (C[1], 0, 1, 2)}


class FakeIdentity:
    name = "fake-identity"

    def person(self, author_name, author_email):
        return {"Alice Example": "p-a", "Bob Sample": "p-b", "Alice Again": "p-a"}.get(author_name, "p-c")


class FakeAffiliation:
    name = "fake-affiliation"

    def organization(self, author_email, when=None):
        return {"corp.test": "corp", "corp2.test": "corp", "other.test": "other"}.get(
            author_email.split("@")[1], UNKNOWN if author_email.endswith(".nowhere") else INDEPENDENT)


def test_doa_experts_per_person_and_firm(tmp_path):
    again = ("Alice Again", "alice@corp2.test")
    rows = ([("x.c", *A, 1)] + [("x.c", *again, 0)] * 3 + [("x.c", *B, 0)] * 2
            + [("y.c", "Dan", "dan@x.nowhere", 1)] + [("y.c", *B, 0)] * 4)
    write_history(rows, tmp_path / "h.parquet", memory_limit="256MB")
    got = doa_experts(tmp_path / "h.parquet", FakeIdentity(), FakeAffiliation(), memory_limit="256MB")
    # x.c: p-a FA 1, DL 4, AC 2 -> 4.694; p-b DL 2, AC 4 -> 3.104 < 3.293
    # y.c: p-c FA 1, DL 1, AC 4 -> 4.038; p-b DL 4, AC 1 -> 3.727, 0.92 of the maximum
    assert got["person"] == {"x.c": {"p-a"}, "y.c": {"p-b", "p-c"}}
    # firm y.c: unknown is out, so other is the maximum: DL 4, AC 1 -> 3.727
    assert got["firm"] == {"x.c": {"corp"}, "y.c": {"other"}}
