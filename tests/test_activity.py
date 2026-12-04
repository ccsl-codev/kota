import os
import subprocess
from datetime import UTC, date, datetime

import duckdb
import pytest

from kota.adapters.base import INDEPENDENT, UNKNOWN
from kota.stages.activity import TABLES, TOP_N, activity, parse_numstat
from kota.stages.measure import ALL
from kota.stages.orgs import git_commits, log_argv, parse_log

TAG = datetime(2024, 6, 15, 12, 0, 0, tzinfo=UTC)
PEOPLE = {"Ann A": ("p-a", "ann@corp.test"), "Bob B": ("p-b", "bob@other.test"),
          "Cid C": ("p-c", "cid@corp.test"), "Dee D": ("p-d", "dee@home.test"),
          "Eve E": ("p-e", "eve@gone.test")}
ORGS = {"corp.test": "corp", "other.test": "other", "gone.test": UNKNOWN}
PARENTS = {"corp": "holdco"}


def at(*args):
    return int(datetime(*args, tzinfo=UTC).timestamp())


COMMITS = [
    (at(2024, 6, 14), "Dee D", ["1\t2\tnet/core/d.c"]),
    (at(2024, 6, 10), "Cid C", ["10\t0\tdrivers/gpu/a.c", "-\t-\tdrivers/gpu/fw.bin"]),
    (at(2024, 6, 1), "Ann A", ["3\t1\tdrivers/gpu/a.c", "4\t4\tnet/core/d.c"]),
    (at(2024, 5, 20), "Bob B", ["5\t5\tdrivers/gpu/b.c"]),
    (at(2024, 5, 2), "Ann A", ["2\t0\tdrivers/gpu/b.c"]),
    (at(2024, 5, 1), "Ann A", []),
    (at(2023, 1, 5), "Eve E", ["7\t1\tREADME"]),
    (at(2085, 1, 1), "Dee D", ["1\t1\tnet/core/d.c"]),
    (at(1970, 1, 1), "Dee D", ["1\t1\tnet/core/d.c"]),
]


class FakeIdentity:
    name = "fake-identity"

    def person(self, author_name, author_email):
        return PEOPLE[author_name][0]


class FakeAffiliation:
    def __init__(self, parents=False):
        self.parents = parents
        self.name = "fake-parent" if parents else "fake"

    def organization(self, author_email, when=None):
        org = ORGS.get(author_email.split("@")[1], INDEPENDENT)
        return PARENTS.get(org, org) if self.parents else org


class FakeRule:
    def __init__(self, name, table):
        self.name, self.table = name, table

    def subsystems(self, path):
        return [s for prefix, s in self.table if path.startswith(prefix)]


SUBSYSTEMS = [FakeRule("maintainers-section", [("drivers/gpu/", "GPU"), ("net/", "NET")]),
              FakeRule("maintainers-list", [("drivers/gpu/", "dri-devel"), ("net/", "netdev")]),
              FakeRule("top-dir-2", [("drivers/gpu/", "drivers/gpu"), ("net/core/", "net/core")])]


@pytest.fixture
def run(tmp_path):
    con = duckdb.connect()
    con.execute("CREATE TABLE t (organization_id VARCHAR, name VARCHAR)")
    con.executemany("INSERT INTO t VALUES (?, ?)", [("corp", "Corp Inc"), ("holdco", "HoldCo"),
                                                    ("other", "Other Ltd")])
    odb = tmp_path / "organizations.parquet"
    con.execute(f"COPY t TO '{odb}' (FORMAT parquet)")
    con.close()
    out = tmp_path / "activity"
    result = activity([(t, n, PEOPLE[n][1], ps) for t, n, ps in COMMITS], release="v0.1",
                      subsystems=SUBSYSTEMS, identity=FakeIdentity(),
                      affiliations=[FakeAffiliation(), FakeAffiliation(True)], tag_time=TAG,
                      out_root=out, organizations=odb, memory_limit="256MB")
    return out, result


def read(path):
    con = duckdb.connect()
    cur = con.execute(f"SELECT * FROM read_parquet('{path}')")
    names = [d[0] for d in cur.description]
    rows = [dict(zip(names, r)) for r in cur.fetchall()]
    con.close()
    return rows


def key(r):
    return r["period_start"], r["subsystem_rule"], r["subsystem"], r["layer"]


def test_parse_numstat():
    assert parse_numstat("3\t1\ta.c") == ("a.c", 3, 1)
    assert parse_numstat("-\t-\tfw.bin") == ("fw.bin", 0, 0)
    assert parse_numstat('1\t0\t"sp\\303\\251cial\\tx.c"') == ("spécial\tx.c", 1, 0)


def test_log_argv_numstat_only_when_asked():
    assert "--name-only" in log_argv("m", "v1") and "--numstat" not in log_argv("m", "v1")
    argv = log_argv("m", "v1", numstat=True)
    assert "--numstat" in argv and "--name-only" not in argv


def test_writes_every_table_per_affiliation(run):
    out, result = run
    assert result["log"] == {"commits": 7, "dropped_after_tag": 1, "dropped_before_git": 1, "authors": 5,
                             "log_paths": 5, "file_changes": 8}
    for aff in ("fake", "fake-parent"):
        for t in TABLES:
            rows = read(out / aff / f"{t}.parquet")
            assert len(rows) == result["rows"][aff][t] > 0
            assert {r["affiliation"] for r in rows} == {aff}


def test_monthly_counts(run):
    out, _ = run
    rows = {key(r): r for r in read(out / "fake" / "monthly.parquet")}
    june, may = date(2024, 6, 1), date(2024, 5, 1)
    gpu = rows[(june, "maintainers-section", "GPU", "person")]
    assert (gpu["commits"], gpu["files_changed"], gpu["lines_added"], gpu["lines_removed"]) == (2, 3, 13, 1)
    assert gpu["active_holders"] == 2 and gpu["commits_kept"] == 2 and gpu["top1_share"] == 0.5
    alls = rows[(may, "top-dir-2", ALL, "person")]
    assert (alls["commits"], alls["files_changed"], alls["lines_added"]) == (3, 2, 7)
    assert alls["active_holders"] == 2 and alls["top1_share"] == pytest.approx(2 / 3)
    net = rows[(june, "maintainers-list", "netdev", "firm")]
    assert net["commits"] == 2 and net["commits_kept"] == 1 and net["active_holders"] == 1
    old = rows[(date(2023, 1, 1), "top-dir-2", ALL, "firm")]
    assert old["commits"] == 1 and old["commits_kept"] == 0 and old["active_holders"] == 0
    assert old["top1_share"] is None
    assert not [k for k in rows if k[0] < date(2005, 4, 1) or k[0] > date(2024, 6, 15)]


def test_yearly_sums_the_months(run):
    out, _ = run
    months = read(out / "fake" / "monthly.parquet")
    years = {key(r): r for r in read(out / "fake" / "yearly.parquet")}
    for c in ("commits", "files_changed", "lines_added", "lines_removed", "commits_kept"):
        sums: dict = {}
        for r in months:
            k = (date(r["period_start"].year, 1, 1), *key(r)[1:])
            sums[k] = sums.get(k, 0) + r[c]
        assert {k: v[c] for k, v in years.items()} == sums, c
    gpu = years[(date(2024, 1, 1), "maintainers-section", "GPU", "person")]
    assert gpu["active_holders"] == 3 and gpu["top1_share"] == pytest.approx(2 / 4)


def test_top_tables(run):
    out, _ = run
    top = read(out / "fake" / "top_yearly.parquet")
    gpu = [r for r in top if key(r) == (date(2024, 1, 1), "maintainers-section", "GPU", "firm")]
    assert [(r["rank"], r["firm"], r["firm_name"], r["commits"]) for r in gpu] == [
        (1, "corp", "Corp Inc", 3), (2, "other", "Other Ltd", 1)]
    assert sum(r["share"] for r in gpu) == pytest.approx(1)
    person = [r for r in top if r["layer"] == "person"]
    assert person and all(r["firm"] is None and r["firm_name"] is None for r in person)
    assert max(r["rank"] for r in top) <= TOP_N
    parent = read(out / "fake-parent" / "top_yearly.parquet")
    assert {r["firm_name"] for r in parent if r["firm"] == "holdco"} == {"HoldCo"}


def test_no_person_ids_names_or_emails(run):
    out, _ = run
    secret = {s for n, (p, e) in PEOPLE.items() for s in (n, p, e)}
    for aff in ("fake", "fake-parent"):
        for t in TABLES:
            for row in read(out / aff / f"{t}.parquet"):
                assert not secret & {str(v) for v in row.values()}, t


def test_numstat_commits_from_a_repo(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()

    def git(*args, when="2024-01-02T03:04:05+00:00"):
        env = {**os.environ, "GIT_AUTHOR_NAME": "Ann A", "GIT_AUTHOR_EMAIL": "ann@corp.test",
               "GIT_COMMITTER_NAME": "Ann A", "GIT_COMMITTER_EMAIL": "ann@corp.test",
               "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)

    git("init", "-q", "-b", "main")
    (repo / "a.c").write_text("x\ny\n")
    (repo / "b.bin").write_bytes(b"\0\1\2")
    git("add", ".")
    git("commit", "-q", "-m", "one")
    (repo / "a.c").write_text("x\nz\nw\n")
    git("commit", "-q", "-am", "two", when="2024-02-03T04:05:06+00:00")
    got = [(t, n, e, [parse_numstat(x) for x in ps])
           for t, n, e, ps in git_commits(repo / ".git", "main", {}, numstat=True)]
    assert got == [(at(2024, 2, 3, 4, 5, 6), "Ann A", "ann@corp.test", [("a.c", 2, 1)]),
                   (at(2024, 1, 2, 3, 4, 5), "Ann A", "ann@corp.test", [("a.c", 2, 0), ("b.bin", 0, 0)])]
    assert list(parse_log(["\x00100\x00A\x00a@x\n", "\n", "1\t2\ta.c\n"])) == [(100, "A", "a@x", ["1\t2\ta.c"])]
