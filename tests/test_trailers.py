import os
import subprocess
from datetime import UTC, datetime

import duckdb
import pytest

from kota.adapters.base import INDEPENDENT, UNKNOWN
from kota.stages.trailers import (
    REVIEWS_ANY,
    TABLES,
    footer_lines,
    git_commits,
    parse_log,
    split_person,
    trailer_views,
    trailers,
)

PEOPLE = {"ann@corp.test": "p-ann", "bob@other.test": "p-bob", "cid@corp.test": "p-cid",
          "dee@home.test": "p-dee", "max@kern.test": "p-max"}
NAMES = {"Ann A": "p-ann", "Bob B": "p-bob", "Cid C": "p-cid", "Dee D": "p-dee", "Max M": "p-max",
         "syzbot": "p-syz"}
ORGS = {"corp.test": "corp", "other.test": "other", "kern.test": "kern"}
PARENTS = {"other": "corp"}


class FakeIdentity:
    name = "fake-identity"

    def person(self, author_name, author_email):
        return PEOPLE.get(author_email.lower()) or NAMES[author_name]


class FakeAffiliation:
    def __init__(self, parents=False):
        self.parents = parents
        self.name = "fake-parent" if parents else "fake"

    def organization(self, author_email, when=None):
        if "@" not in author_email:
            return UNKNOWN
        org = ORGS.get(author_email.split("@")[1].lower(), INDEPENDENT)
        return PARENTS.get(org, org) if self.parents else org


class FakeRule:
    def __init__(self, name, table):
        self.name, self.table = name, table

    def subsystems(self, path):
        return [s for prefix, s in self.table if path.startswith(prefix)]


RULES = [FakeRule("maintainers-section", [("drivers/gpu/", "GPU"), ("net/", "NET")]),
         FakeRule("top-dir-2", [("drivers/gpu/", "drivers/gpu"), ("net/core/", "net/core")])]


def at(*args):
    return int(datetime(*args, tzinfo=UTC).timestamp())


ANN, BOB, CID, DEE, MAX = (f"{n} <{e}>" for n, e in (
    ("Ann A", "ann@corp.test"), ("Bob B", "bob@other.test"), ("Cid C", "cid@corp.test"),
    ("Dee D", "dee@home.test"), ("Max M", "max@kern.test")))

COMMITS = [
    (at(2024, 1, 9), at(2024, 1, 10), "Ann A", "ann@corp.test", "Max M", "max@kern.test",
     [("Signed-off-by", ANN), ("Reviewed-by", CID), ("Reviewed-by", BOB), ("Signed-off-by", MAX)],
     ["drivers/gpu/a.c"]),
    (at(2024, 2, 1), at(2024, 2, 5), "Bob B", "bob@other.test", "Bob B", "bob@other.test",
     [("Signed-off-by", BOB), ("Acked-by", ANN), ("Acked-by", "Ann A <ANN@corp.test> # v2"),
      ("Reported-by", "syzbot")],
     ["net/core/d.c", "net/core/d.c"]),
    (at(2024, 2, 18), at(2024, 2, 20), "Dee D", "dee@home.test", "Max M", "max@kern.test",
     [("Signed-off-by", DEE), ("Reviewed-by", DEE), ("Reviewed-by", CID), ("Signed-off-by", MAX)],
     ["drivers/gpu/b.c", "net/core/d.c"]),
]


def test_footer_lines_follow_jgit():
    msg = ("subject: not a footer\n\nBody text.\nKey: in the body\n\n"
           "Signed-off-by: A <a@x.test>\n[fixed a typo]\nbad key: x\nReviewed-by:B <b@x.test>\n"
           "Link: https://l.test/1\n\n\n")
    assert footer_lines(msg) == [("Signed-off-by", "A <a@x.test>"), ("Reviewed-by", "B <b@x.test>"),
                                 ("Link", "https://l.test/1")]
    assert footer_lines("only: a subject\n") == []
    assert trailers("s\n\nsigned-off-by: A <a@x.test>\nLink: x\nACKED-BY: B\n") == [
        ("Signed-off-by", "A <a@x.test>"), ("Acked-by", "B")]


def test_split_person():
    assert split_person("Ann A <ann@corp.test> # v6.1+") == ("Ann A", "ann@corp.test")
    assert split_person('"Ann, A" <ann@corp.test>') == ("Ann, A", "ann@corp.test")
    assert split_person("syzbot+123@sk.appspot.test") == ("", "syzbot+123@sk.appspot.test")
    assert split_person("Some Bot") == ("Some Bot", "")


def test_parse_log_stream():
    lines = ["\x1e1\x002\x00Ann A\x00ann@corp.test\x00Max M\x00max@kern.test\x00subject\n",
             "\n", "Signed-off-by: Ann A <ann@corp.test>\n", "\x1f\n", "\n", "a.c\n", '"q\\303\\251.c"\n',
             "\x1e3\x004\x00Bob B\x00bob@other.test\x00Bob B\x00bob@other.test\x00one line\x1f\n"]
    assert list(parse_log(lines)) == [
        (1, 2, "Ann A", "ann@corp.test", "Max M", "max@kern.test",
         [("Signed-off-by", "Ann A <ann@corp.test>")], ["a.c", "qé.c"]),
        (3, 4, "Bob B", "bob@other.test", "Bob B", "bob@other.test", [], [])]


def test_git_commits_from_a_repo(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()

    def git(*args, when="2024-01-02T03:04:05+00:00"):
        env = {**os.environ, "GIT_AUTHOR_NAME": "Ann A", "GIT_AUTHOR_EMAIL": "ann@corp.test",
               "GIT_COMMITTER_NAME": "Max M", "GIT_COMMITTER_EMAIL": "max@kern.test",
               "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": "2024-03-04T05:06:07+00:00"}
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)

    git("init", "-q", "-b", "main")
    (repo / "a.c").write_text("x\n")
    git("add", ".")
    git("commit", "-q", "-m", "one", "-m", "Body.", "-m",
        "Reviewed-by: Bob B <bob@other.test>\nSigned-off-by: Ann A <ann@corp.test>")
    (repo / "b.c").write_text("y\n")
    git("add", ".")
    git("commit", "-q", "-m", "two")
    stats = {}
    got = list(git_commits(repo / ".git", "main", stats))
    ct = at(2024, 3, 4, 5, 6, 7)
    assert got == [(at(2024, 1, 2, 3, 4, 5), ct, "Ann A", "ann@corp.test", "Max M", "max@kern.test", [], ["b.c"]),
                   (at(2024, 1, 2, 3, 4, 5), ct, "Ann A", "ann@corp.test", "Max M", "max@kern.test",
                    [("Reviewed-by", "Bob B <bob@other.test>"), ("Signed-off-by", "Ann A <ann@corp.test>")],
                    ["a.c"])]
    assert stats["git_exit"] == 0
    with pytest.raises(RuntimeError):
        list(git_commits(repo / ".git", "no-such-rev", {}))


@pytest.fixture
def run(tmp_path):
    con = duckdb.connect()
    con.execute("CREATE TABLE o (organization_id VARCHAR, name VARCHAR)")
    con.executemany("INSERT INTO o VALUES (?, ?)", [("corp", "Corp Inc"), ("other", "Other Ltd"),
                                                     ("kern", "Kern Org")])
    odb = tmp_path / "organizations.parquet"
    con.execute(f"COPY o TO '{odb}' (FORMAT parquet)")
    con.close()
    out = tmp_path / "out"
    result = trailer_views(release="v1", subsystems=RULES, identity=FakeIdentity(),
                           affiliations=[FakeAffiliation(), FakeAffiliation(parents=True)],
                           organizations=odb, commits=iter(COMMITS), out_root=out, memory_limit="256MB")
    return out, result


def read(out, aff, table, where="true"):
    con = duckdb.connect()
    rel = con.execute(f"SELECT * FROM read_parquet('{out / aff / table}.parquet') WHERE {where}")
    cols = [d[0] for d in rel.description]
    rows = [dict(zip(cols, r)) for r in rel.fetchall()]
    con.close()
    return rows


def one(rows):
    assert len(rows) == 1, rows
    return rows[0]


def test_tables_and_log_stats(run):
    out, result = run
    for aff in ("fake", "fake-parent"):
        assert sorted(result["rows"][aff]) == sorted(TABLES)
        for t in TABLES:
            assert (out / aff / f"{t}.parquet").is_file()
            assert result["rows"][aff][t] == len(read(out, aff, t))
    log = result["log"]
    assert log["commits"] == 3 and log["trailer_lines"] == 12 and log["trailer_lines_no_address"] == 1
    assert log["committer_not_author"] == 2
    assert log["committer_not_author_share"] == pytest.approx(2 / 3)
    assert not (out / ".duckdb-tmp").exists()


def test_concentration_person_and_firm(run):
    out, _ = run
    where = "rule = 'maintainers-section' AND subsystem = '(all)' AND trailer = 'Signed-off-by'"
    p = one(read(out, "fake", "trailer_concentration", where + " AND layer = 'person'"))
    assert (p["release"], p["identity"], p["affiliation"]) == ("v1", "fake-identity", "fake")
    assert (p["trailers"], p["commits"], p["holders"], p["kept_trailers"]) == (5, 3, 4, 5)
    assert p["top_holder"] == "p-max" and p["top_share"] == pytest.approx(0.4)
    assert p["hhi"] == pytest.approx(7 / 25) and p["effective_holders"] == pytest.approx(25 / 7)
    assert p["elephant_factor"] == 2 and p["pony_factor"] == 2
    f = one(read(out, "fake", "trailer_concentration", where + " AND layer = 'firm'"))
    assert (f["trailers"], f["holders"], f["kept_trailers"]) == (5, 3, 4)
    assert f["top_holder"] == "kern" and f["top_share"] == pytest.approx(0.5)
    assert f["elephant_factor"] == 1 and f["pony_factor"] is None
    ack = one(read(out, "fake", "trailer_concentration",
                   "rule = 'maintainers-section' AND subsystem = 'NET' AND trailer = 'Acked-by' AND layer = 'person'"))
    assert ack["trailers"] == 1
    gpu = one(read(out, "fake", "trailer_concentration",
                   "rule = 'top-dir-2' AND subsystem = 'drivers/gpu' AND trailer = 'Reviewed-by' AND layer = 'person'"))
    assert (gpu["trailers"], gpu["commits"], gpu["top_holder"]) == (4, 2, "p-cid")
    assert not read(out, "fake", "trailer_concentration", "subsystem = 'GPU' AND trailer = 'Acked-by'")


def test_monthly(run):
    out, _ = run
    rows = read(out, "fake", "trailer_monthly",
                "rule = 'maintainers-section' AND subsystem = '(all)' AND trailer = 'Signed-off-by'")
    assert [(r["month"], r["trailers"], r["commits"]) for r in sorted(rows, key=lambda r: r["month"])] == [
        ("2024-01", 2, 1), ("2024-02", 3, 2)]
    net = read(out, "fake", "trailer_monthly", "rule = 'maintainers-section' AND subsystem = 'NET'")
    assert {(r["trailer"], r["month"], r["trailers"]) for r in net} == {
        ("Signed-off-by", "2024-02", 3), ("Acked-by", "2024-02", 1), ("Reported-by", "2024-02", 1),
        ("Reviewed-by", "2024-02", 2)}


def test_orgs(run):
    out, _ = run
    sob = {r["org_id"]: r for r in read(out, "fake", "trailer_orgs", "trailer = 'Signed-off-by'")}
    assert set(sob) == {"kern", "corp", "other", INDEPENDENT}
    k = sob["kern"]
    assert (k["org_name"], k["trailers"], k["commits"], k["persons"], k["rank"]) == ("Kern Org", 2, 2, 1, 1)
    assert k["share"] == pytest.approx(0.4) and k["share_firm"] == pytest.approx(0.5)
    assert sob[INDEPENDENT]["share_firm"] is None and sob[INDEPENDENT]["share"] == pytest.approx(0.2)
    rep = one(read(out, "fake", "trailer_orgs", "trailer = 'Reported-by'"))
    assert rep["org_id"] == UNKNOWN and rep["share"] == 1.0


def test_self_review(run):
    out, result = run
    rows = {(r["subsystem"], r["trailer"]): r for r in read(out, "fake", "trailer_self_review",
                                                            "rule = 'maintainers-section'")}
    r = rows[("(all)", "Reviewed-by")]
    assert (r["reviews"], r["own_reviews"], r["firm_pairs"], r["same_firm"]) == (4, 1, 2, 1)
    assert r["self_review_share"] == pytest.approx(0.5)
    a = rows[("(all)", "Acked-by")]
    assert (a["reviews"], a["firm_pairs"], a["same_firm"], a["self_review_share"]) == (1, 1, 0, 0.0)
    both = rows[("(all)", REVIEWS_ANY)]
    assert (both["reviews"], both["firm_pairs"], both["same_firm"]) == (5, 3, 1)
    net = rows[("NET", "Reviewed-by")]
    assert (net["reviews"], net["firm_pairs"], net["self_review_share"]) == (2, 0, None)
    parent = {(r["subsystem"], r["trailer"]): r for r in read(out, "fake-parent", "trailer_self_review",
                                                              "rule = 'maintainers-section'")}
    assert parent[("(all)", "Reviewed-by")]["self_review_share"] == pytest.approx(1.0)
    k = result["kernel"]["fake"]
    assert k["trailers"] == {"Signed-off-by": 5, "Reviewed-by": 4, "Acked-by": 1, "Reported-by": 1}
    assert k["elephant_factor"]["firm"]["Signed-off-by"] == 1
    assert k["self_review"][REVIEWS_ANY]["share"] == pytest.approx(1 / 3)


def test_no_names_or_emails_in_tables(run):
    out, _ = run
    secrets = {s.lower() for s in list(PEOPLE) + list(NAMES)}
    for aff in ("fake", "fake-parent"):
        for t in TABLES:
            for row in read(out, aff, t):
                for v in row.values():
                    if isinstance(v, str):
                        assert v.lower() not in secrets and "@" not in v, (t, v)
