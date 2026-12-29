import os
import subprocess
from datetime import UTC, datetime

import duckdb
import pytest

from kota.adapters.base import INDEPENDENT, NON_FIRMS, UNKNOWN
from kota.metrics.core import truck_factor
from kota.stages.orgs import TABLES, git_commits, months_before, orgs, parse_log

T = datetime(2024, 1, 2, 3, 4, 5)
TAG = datetime(2024, 6, 15, 12, 0, 0, tzinfo=UTC)
PEOPLE = {"Ann A": ("p-a", "ann@corp.test"), "Bob B": ("p-b", "bob@other.test"),
          "Cid C": ("p-c", "cid@corp.test"), "Dee D": ("p-d", "dee@home.test"),
          "Eve E": ("p-e", "eve@gone.test")}
ORGS = {"corp.test": "corp", "other.test": "other", "gone.test": UNKNOWN}
PARENTS = {"corp": "holdco"}

# path, author, count
UNITS = [
    ("drivers/gpu/a.c", "Ann A", 60),
    ("drivers/gpu/a.c", "Bob B", 40),
    ("drivers/gpu/b.c", "Bob B", 30),
    ("drivers/gpu/b.c", "Cid C", 30),
    ("net/core/d.c", "Ann A", 5),
    ("net/core/d.c", "Dee D", 15),
    ("README", "Cid C", 20),
]

# path, author, fa, dl, ac
HISTORY = [
    ("drivers/gpu/a.c", "Ann A", 1, 5, 1),
    ("drivers/gpu/a.c", "Bob B", 0, 1, 5),
    ("drivers/gpu/b.c", "Bob B", 1, 3, 0),
    ("README", "Cid C", 1, 1, 0),
    ("gone.c", "Ann A", 1, 1, 0),
]


def at(*args):
    return int(datetime(*args, tzinfo=UTC).timestamp())


COMMITS = [
    (at(2024, 6, 14), "Dee D", ["net/core/d.c", "net/core/d.c"]),
    (at(2024, 6, 10), "Cid C", ["drivers/gpu/a.c"]),
    (at(2024, 6, 1), "Ann A", ["drivers/gpu/a.c", "net/core/d.c"]),
    (at(2024, 5, 20), "Bob B", ["drivers/gpu/b.c"]),
    (at(2023, 6, 15, 12), "Ann A", ["drivers/gpu/b.c"]),
    (at(2023, 1, 5), "Ann A", ["README"]),
    (at(2022, 3, 1), "Eve E", ["old/x.c"]),
    (at(2085, 1, 1), "Dee D", ["net/core/d.c"]),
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


SUBSYSTEMS = [FakeRule("maintainers-list", [("drivers/gpu/", "dri-devel"), ("net/", "netdev")]),
              FakeRule("maintainers-section", [("drivers/gpu/", "GPU"), ("net/", "NET")])]


def write(con, path, ddl, rows):
    con.execute(f"CREATE OR REPLACE TABLE t ({ddl})")
    con.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(rows[0]))})", rows)
    con.execute(f"COPY t TO '{path}' (FORMAT parquet)")
    return path


@pytest.fixture
def run(tmp_path):
    return _run(tmp_path)


def _run(tmp_path):
    con = duckdb.connect()
    units = write(con, tmp_path / "units.parquet",
                  "path VARCHAR, commit VARCHAR, author_name VARCHAR, author_email VARCHAR, "
                  "author_time TIMESTAMP, count BIGINT",
                  [(p, "c1", n, PEOPLE[n][1], T, c) for p, n, c in UNITS])
    hist = write(con, tmp_path / "history.parquet",
                 "path VARCHAR, author_name VARCHAR, author_email VARCHAR, fa INTEGER, dl BIGINT, ac BIGINT",
                 [(p, n, PEOPLE[n][1], fa, dl, ac) for p, n, fa, dl, ac in HISTORY])
    odb = write(con, tmp_path / "organizations.parquet",
                "organization_id VARCHAR, name VARCHAR, kind VARCHAR, sna_sector VARCHAR, "
                "parent_company_id VARCHAR, country VARCHAR",
                [("corp", "Corp Inc", "company", "S11", "holdco", "US"),
                 ("holdco", "HoldCo", "company", "S11", None, "US"),
                 ("other", "Other Ltd", "company", "S11", None, "DE"),
                 ("independent", "Independent", "independent", None, None, None)])
    con.close()
    out = tmp_path / "orgs"
    result = orgs(units, release="v0.1", attribution="test-tokens", subsystems=SUBSYSTEMS,
                  identity=FakeIdentity(), affiliations=[FakeAffiliation(), FakeAffiliation(True)],
                  organizations=odb, commits=[(t, n, PEOPLE[n][1], ps) for t, n, ps in COMMITS],
                  tag_time=TAG, out_root=out, history=hist, memory_limit="256MB")
    return out, result


def read(path, key):
    con = duckdb.connect()
    cur = con.execute(f"SELECT * FROM read_parquet('{path}')")
    names = [d[0] for d in cur.description]
    rows = [dict(zip(names, r)) for r in cur.fetchall()]
    con.close()
    return {key(r): r for r in rows}


def test_writes_every_table_per_affiliation(run):
    out, result = run
    for aff in ("fake", "fake-parent"):
        for t in TABLES:
            assert (out / aff / f"{t}.parquet").is_file()
        assert set(result["rows"][aff]) == set(TABLES)
    assert result["log"] == {"commits": 7, "dropped_after_tag": 1, "authors": 5, "log_paths": 5}
    assert not (out / ".duckdb-tmp").exists()


def test_org_summary(run):
    out, _ = run
    s = read(out / "fake" / "org_summary.parquet", lambda r: r["org_id"])
    assert set(s) == {"corp", "other", INDEPENDENT, UNKNOWN}
    corp = s["corp"]
    assert (corp["name"], corp["kind"], corp["sector"], corp["country"], corp["parent_id"]) == \
        ("Corp Inc", "company", "S11", "US", "holdco")
    assert (corp["release"], corp["attribution"], corp["identity"], corp["affiliation"]) == \
        ("v0.1", "test-tokens", "fake-identity", "fake")
    assert (corp["tokens"], corp["persons"], corp["files"]) == (115, 2, 4)
    assert corp["share"] == pytest.approx(115 / 200)
    assert corp["share_firm"] == pytest.approx(115 / 185)
    assert s["other"]["share_firm"] == pytest.approx(70 / 185)
    assert s[INDEPENDENT]["share_firm"] is None and s[INDEPENDENT]["is_firm"] is False
    assert [s[o]["rank"] for o in ("corp", "other", INDEPENDENT, UNKNOWN)] == [1, 2, 3, None]
    assert [s[o]["rank_firm"] for o in ("corp", "other", INDEPENDENT)] == [1, 2, None]
    assert [s[o]["subsystems_maintainers_section"] for o in ("corp", "other", INDEPENDENT)] == [2, 1, 1]
    assert [s[o]["subsystems_maintainers_list"] for o in ("corp", "other", INDEPENDENT)] == [2, 1, 1]
    assert [s[o]["doa_files"] for o in ("corp", "other", INDEPENDENT)] == [2, 1, 0]
    assert s[UNKNOWN]["tokens"] == 0 and s[UNKNOWN]["name"] is None


def test_subsystem_counts_at_exactly_the_minimum_share(tmp_path, monkeypatch):
    import kota.stages.orgs as orgs_stage

    for share_min, corp in ((0.25, 2), (0.2500001, 1)):
        monkeypatch.setattr(orgs_stage, "SHARE_MIN", share_min)
        (tmp_path / str(share_min)).mkdir()
        out, _ = _run(tmp_path / str(share_min))
        s = read(out / "fake" / "org_summary.parquet", lambda r: r["org_id"])
        assert s["corp"]["subsystems_maintainers_section"] == corp
        assert s["other"]["subsystems_maintainers_section"] == 1
        assert s[INDEPENDENT]["subsystems_maintainers_section"] == 1


def test_firm_truck_factor_set(run):
    out, _ = run
    s = read(out / "fake" / "org_summary.parquet", lambda r: r["org_id"])
    fh = {"drivers/gpu/a.c": {"corp": 60, "other": 40}, "drivers/gpu/b.c": {"other": 30, "corp": 30},
          "net/core/d.c": {"corp": 5, INDEPENDENT: 15}, "README": {"corp": 20}}
    _, removed = truck_factor(fh, exclude=NON_FIRMS)
    assert removed == ["corp", "other"]
    assert {o: r["firm_tf_order"] for o, r in s.items() if r["in_firm_tf"]} == {"corp": 1, "other": 2}
    assert s[INDEPENDENT]["firm_tf_order"] is None


def test_parent_affiliation(run):
    out, _ = run
    s = read(out / "fake-parent" / "org_summary.parquet", lambda r: r["org_id"])
    assert "corp" not in s
    assert (s["holdco"]["name"], s["holdco"]["tokens"], s["holdco"]["parent_id"]) == ("HoldCo", 115, None)
    a = read(out / "fake-parent" / "org_activity.parquet", lambda r: (r["org_id"], str(r["month"])))
    assert a[("holdco", "2024-06-01")]["commits"] == 2


def test_org_subsystems(run):
    out, _ = run
    s = read(out / "fake" / "org_subsystems.parquet", lambda r: (r["subsystem_rule"], r["subsystem"], r["org_id"]))
    assert "(all)" not in {k[1] for k in s}
    net = s[("maintainers-section", "NET", "corp")]
    assert (net["tokens"], net["share"], net["share_firm"], net["rank"], net["rank_firm"], net["persons"]) == \
        (5, 0.25, 1.0, 2, 1, 1)
    gpu = s[("maintainers-section", "GPU", "corp")]
    assert (gpu["tokens"], gpu["rank"], gpu["persons"]) == (90, 1, 2)
    assert gpu["share"] == pytest.approx(90 / 160)
    assert s[("maintainers-section", "NET", INDEPENDENT)]["share_firm"] is None
    assert {k[0] for k in s} == {"maintainers-list", "maintainers-section"}


def test_org_activity(run):
    out, _ = run
    a = read(out / "fake" / "org_activity.parquet", lambda r: (r["org_id"], str(r["month"])))
    pick = {k: (r["commits"], r["files"], r["persons"]) for k, r in a.items()}
    assert pick == {
        ("corp", "2024-06-01"): (2, 2, 2),
        ("corp", "2023-06-01"): (1, 1, 1),
        ("corp", "2023-01-01"): (1, 1, 1),
        ("other", "2024-05-01"): (1, 1, 1),
        (INDEPENDENT, "2024-06-01"): (1, 1, 1),
        (UNKNOWN, "2022-03-01"): (1, 1, 1),
    }


def test_org_recent(run):
    out, result = run
    assert result["recent_start"] == at(2023, 6, 15, 12)
    r = read(out / "fake" / "org_recent.parquet", lambda r: (r["org_id"], r["dimension"], r["area"]))
    pick = {k: (v["commits"], v["files"]) for k, v in r.items() if k[0] == "corp"}
    assert pick == {
        ("corp", "(all)", "(all)"): (2, 2),
        ("corp", "top-dir-2", "drivers/gpu"): (2, 1),
        ("corp", "top-dir-2", "net/core"): (1, 1),
        ("corp", "maintainers-section", "GPU"): (2, 1),
        ("corp", "maintainers-section", "NET"): (1, 1),
    }
    assert r[("other", "(all)", "(all)")]["commits"] == 1
    assert not any(k[0] == UNKNOWN for k in r)


def test_no_person_in_any_table(run):
    out, _ = run
    secret = {v for n, (p, e) in PEOPLE.items() for v in (n, p, e)}
    con = duckdb.connect()
    for f in out.rglob("*.parquet"):
        for row in con.execute(f"SELECT * FROM read_parquet('{f}')").fetchall():
            assert not secret & {str(v) for v in row}, f
    con.close()


def test_parse_log():
    lines = ["\x00100\x00Ann A\x00ann@corp.test\n", "\n", "a.c\n", '"sp\\303\\251cial.c"\n',
             "\x00200\x00Bob B\x00bob@other.test\n", "\x00300\x00Cid C\x00cid@corp.test\n", "\n", "b.c\n"]
    assert list(parse_log(lines)) == [(100, "Ann A", "ann@corp.test", ["a.c", "spécial.c"]),
                                      (200, "Bob B", "bob@other.test", []),
                                      (300, "Cid C", "cid@corp.test", ["b.c"])]


def test_months_before():
    assert months_before(datetime(2024, 3, 31), 1) == datetime(2024, 2, 29)
    assert months_before(datetime(2024, 6, 15, 12), 12) == datetime(2023, 6, 15, 12)
    assert months_before(datetime(2024, 1, 10), 1) == datetime(2023, 12, 10)


def test_git_commits_from_a_repo(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()

    def git(*args, when="2024-01-02T03:04:05+00:00"):
        env = {**os.environ, "GIT_AUTHOR_NAME": "Ann A", "GIT_AUTHOR_EMAIL": "ann@corp.test",
               "GIT_COMMITTER_NAME": "Ann A", "GIT_COMMITTER_EMAIL": "ann@corp.test",
               "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)

    git("init", "-q", "-b", "main")
    (repo / "a.c").write_text("x\n")
    (repo / "b.c").write_text("y\n")
    git("add", ".")
    git("commit", "-q", "-m", "one")
    git("mv", "a.c", "c.c")
    git("commit", "-q", "-m", "two", when="2024-02-03T04:05:06+00:00")
    stats = {}
    got = list(git_commits(repo / ".git", "main", stats))
    assert got == [(at(2024, 2, 3, 4, 5, 6), "Ann A", "ann@corp.test", ["a.c", "c.c"]),
                   (at(2024, 1, 2, 3, 4, 5), "Ann A", "ann@corp.test", ["a.c", "b.c"])]
    assert stats["git_exit"] == 0
    with pytest.raises(RuntimeError):
        list(git_commits(repo / ".git", "no-such-rev", {}))
