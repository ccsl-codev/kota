from datetime import UTC, datetime

import duckdb
import pytest

from kota.adapters.base import INDEPENDENT, NON_FIRMS, UNKNOWN
from kota.metrics.core import summary
from kota.stages.ages import ALL, BAD_DATE, GIT_START, PRE_GIT, age_slices, ages
from kota.stages.measure import measure

TAG = datetime(2024, 6, 15, 12, 0, 0, tzinfo=UTC)
PEOPLE = {"Ann A": ("p-a", "ann@corp.test"), "Bob B": ("p-b", "bob@other.test"),
          "Cid C": ("p-c", "cid@corp.test"), "Dee D": ("p-d", "dee@home.test"),
          "Eve E": ("p-e", "eve@gone.test")}
ORGS = {"corp.test": "corp", "other.test": "other", "gone.test": UNKNOWN}
PARENTS = {"corp": "holdco"}

# path, author, author time, count
UNITS = [
    ("drivers/gpu/a.c", "Ann A", datetime(2024, 3, 1), 60),
    ("drivers/gpu/a.c", "Bob B", datetime(2023, 3, 1), 40),
    ("drivers/gpu/b.c", "Bob B", datetime(2021, 1, 1), 30),
    ("drivers/gpu/b.c", "Cid C", datetime(2016, 1, 1), 30),
    ("net/core/d.c", "Ann A", datetime(2010, 1, 1), 5),
    ("net/core/d.c", "Dee D", datetime(2024, 6, 1), 15),
    ("net/core/d.c", "Eve E", datetime(2002, 1, 1), 7),
    ("README", "Cid C", datetime(1970, 1, 1), 20),
    ("README", "Dee D", datetime(2085, 6, 18), 3),
]
SLICE = {datetime(2024, 3, 1): "last 1 year", datetime(2024, 6, 1): "last 1 year",
         datetime(2023, 3, 1): "1-2 years", datetime(2021, 1, 1): "2-5 years",
         datetime(2016, 1, 1): "5-10 years", datetime(2010, 1, 1): "older than 10 years",
         datetime(2002, 1, 1): PRE_GIT, datetime(1970, 1, 1): PRE_GIT, datetime(2085, 6, 18): BAD_DATE}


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
              FakeRule("maintainers-list", [("drivers/gpu/", "dri-devel"), ("net/", "netdev"),
                                            ("drivers/", "drivers")]),
              FakeRule("top-dir-2", [("drivers/gpu/", "drivers/gpu"), ("net/core/", "net/core")])]


@pytest.fixture
def units(tmp_path):
    con = duckdb.connect()
    con.execute("CREATE TABLE t (path VARCHAR, commit VARCHAR, author_name VARCHAR, author_email VARCHAR, "
                "author_time TIMESTAMP, count BIGINT)")
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?, ?, ?)",
                    [(p, f"c{i}", n, PEOPLE[n][1], t, c) for i, (p, n, t, c) in enumerate(UNITS)])
    path = tmp_path / "units.parquet"
    con.execute(f"COPY t TO '{path}' (FORMAT parquet)")
    con.close()
    return path


@pytest.fixture
def run(tmp_path, units):
    out = tmp_path / "ages"
    result = ages(units, release="v0.1", attribution="test-tokens", subsystems=SUBSYSTEMS,
                  identity=FakeIdentity(), affiliations=[FakeAffiliation(), FakeAffiliation(True)],
                  tag_time=TAG, out_root=out, memory_limit="256MB")
    return out, result


def read(path):
    con = duckdb.connect()
    cur = con.execute(f"SELECT * FROM read_parquet('{path}')")
    names = [d[0] for d in cur.description]
    rows = [dict(zip(names, r)) for r in cur.fetchall()]
    con.close()
    return rows


def by_key(rows):
    return {(r["age_slice"], r["subsystem_rule"], r["subsystem"], r["layer"]): r for r in rows}


def holders(label, layer, paths):
    aff, fh = FakeAffiliation(), {}
    for p, n, t, c in UNITS:
        if p in paths and (label == ALL or SLICE[t] == label):
            h = PEOPLE[n][0] if layer == "person" else aff.organization(PEOPLE[n][1], t)
            fh.setdefault(p, {})[h] = fh.get(p, {}).get(h, 0) + c
    return fh


def test_age_slices_default():
    got = age_slices(TAG)
    assert [s for s, _, _ in got] == [ALL, "last 1 year", "1-2 years", "2-5 years", "5-10 years",
                                      "older than 10 years", PRE_GIT, BAD_DATE]
    tag = datetime(2024, 6, 15, 12)
    assert got[1] == ("last 1 year", datetime(2023, 6, 15, 12), tag)
    assert got[3] == ("2-5 years", datetime(2019, 6, 15, 12), datetime(2022, 6, 15, 12))
    assert got[5] == ("older than 10 years", GIT_START, datetime(2014, 6, 15, 12))
    assert got[6] == (PRE_GIT, None, GIT_START)
    assert got[7] == (BAD_DATE, tag, None)


def test_age_slices_configurable_and_clipped_at_git_start():
    got = age_slices(datetime(2010, 1, 1), [3, 8])
    assert [s for s, _, _ in got][1:4] == ["last 3 years", "3-8 years", "older than 8 years"]
    assert got[2][1] == GIT_START
    for bad in ([], [0, 1], [2, 1], [1, 1]):
        with pytest.raises(ValueError):
            age_slices(TAG, bad)


def test_writes_one_table_per_affiliation(run):
    out, result = run
    for aff in ("fake", "fake-parent"):
        rows = read(out / aff / "test-tokens.parquet")
        assert len(rows) == result["rows"][aff]
        assert {r["affiliation"] for r in rows} == {aff}
        assert {r["subsystem_rule"] for r in rows} == {s.name for s in SUBSYSTEMS}
        assert {r["layer"] for r in rows} == {"person", "firm"}
        assert len({r["age_slice"] for r in rows}) == 8


def test_units_fall_in_their_slice(run):
    out, result = run
    rows = by_key(read(out / "fake" / "test-tokens.parquet"))
    for label in set(SLICE.values()):
        want = sum(c for _, _, t, c in UNITS if SLICE[t] == label)
        assert rows[(label, "top-dir-2", ALL, "person")]["units_all"] == want, label
        assert result["units"][label] == want
    assert rows[(ALL, "top-dir-2", ALL, "person")]["units_all"] == sum(c for *_, c in UNITS)


def test_metrics_are_core_summary(run):
    out, _ = run
    rows = by_key(read(out / "fake" / "test-tokens.parquet"))
    paths = {"drivers/gpu/a.c", "drivers/gpu/b.c"}
    for label in (ALL, "last 1 year", "1-2 years", "2-5 years", "5-10 years"):
        for layer in ("person", "firm"):
            want = summary(holders(label, layer, paths), exclude=NON_FIRMS if layer == "firm" else ())
            got = rows[(label, "maintainers-section", "GPU", layer)]
            for c in ("units", "holders", "units_all", "truck_factor", "elephant_factor", "hhi",
                      "effective_holders", "gini", "files"):
                assert got[c] == pytest.approx(want[c]), (label, layer, c)


def test_shares_top_firm_and_ratios(run):
    out, _ = run
    rows = by_key(read(out / "fake" / "test-tokens.parquet"))
    gpu = rows[("last 1 year", "maintainers-section", "GPU", "firm")]
    assert gpu["subsystem_share"] == pytest.approx(60 / 160)
    assert gpu["top_firm"] == "corp" and gpu["top_firm_share"] == pytest.approx(1.0)
    whole = rows[(ALL, "maintainers-section", "GPU", "firm")]
    assert whole["top_firm"] == "corp" and whole["top_firm_share"] == pytest.approx(90 / 160)
    person = rows[(ALL, "maintainers-section", "GPU", "person")]
    assert person["top_firm"] is None and person["pony_factor"] == person["elephant_factor"]
    assert whole["pony_factor"] is None
    assert whole["tf_ratio"] == pytest.approx(person["truck_factor"] / whole["truck_factor"])
    empty = rows[("older than 10 years", "maintainers-section", "GPU", "person")]
    assert empty["units_all"] == 0 and empty["subsystem_share"] == 0 and empty["truck_factor"] == 0
    parent = by_key(read(out / "fake-parent" / "test-tokens.parquet"))
    assert parent[(ALL, "maintainers-section", "GPU", "firm")]["top_firm"] == "holdco"


def test_all_slice_equals_measure(tmp_path, units, run):
    out, _ = run
    paths = measure(units, release="v0.1", attribution="test-tokens", subsystems=SUBSYSTEMS,
                    identity=FakeIdentity(), affiliation=FakeAffiliation(), out_dir=tmp_path / "m",
                    files=False, memory_limit="256MB")
    want = {(r["subsystem_rule"], r["subsystem"], r["layer"]): r for r in read(paths["metrics"])}
    got = {k[1:]: r for k, r in by_key(read(out / "fake" / "test-tokens.parquet")).items() if k[0] == ALL}
    assert got.keys() == want.keys()
    for k, r in got.items():
        for c in ("units", "holders", "truck_factor", "elephant_factor", "hhi", "gini", "pony_factor",
                  "tf_ratio", "files"):
            assert r[c] == pytest.approx(want[k][c]), (k, c)


def test_no_person_ids_names_or_emails(run):
    out, _ = run
    secret = {s for n, (p, e) in PEOPLE.items() for s in (n, p, e)}
    for aff in ("fake", "fake-parent"):
        for row in read(out / aff / "test-tokens.parquet"):
            assert not secret & {str(v) for v in row.values()}
