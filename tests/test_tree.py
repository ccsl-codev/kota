import random
from collections import defaultdict
from datetime import datetime

import duckdb
import pytest

from kota.adapters.base import INDEPENDENT, NON_FIRMS, UNKNOWN
from kota.metrics.core import elephant_factor
from kota.stages.tree import COLUMNS, pf_class, tree

T = datetime(2024, 1, 2, 3, 4, 5)
PERSONS = {"Ann A": "p-a", "Bob B": "p-b", "Cid C": "p-c", "Dee D": "p-d", "Eve E": "p-e"}
ORGS = {"corp.test": "corp", "other.test": "other", "gone.test": UNKNOWN}

# path, author, e-mail, count
UNITS = [
    ("drivers/gpu/a.c", "Ann A", "ann@corp.test", 60),
    ("drivers/gpu/a.c", "Bob B", "bob@other.test", 40),
    ("drivers/gpu/b.c", "Bob B", "bob@other.test", 30),
    ("drivers/gpu/b.c", "Cid C", "cid@corp.test", 30),
    ("drivers/gpu/drm/e.c", "Eve E", "eve@corp.test", 4),
    ("drivers/net/c.c", "Dee D", "dee@home.test", 10),
    ("net/core/d.c", "Ann A", "ann@corp.test", 5),
    ("README", "Cid C", "cid@corp.test", 7),
]


class FakeIdentity:
    name = "fake-identity"

    def person(self, author_name, author_email):
        return PERSONS[author_name]


class FakeAffiliation:
    name = "fake-affiliation"

    def organization(self, author_email, when=None):
        return ORGS.get(author_email.split("@")[1], INDEPENDENT)


def write_units(path, rows):
    con = duckdb.connect()
    con.execute("CREATE TABLE u (path VARCHAR, commit VARCHAR, author_name VARCHAR, author_email VARCHAR, "
                "author_time TIMESTAMP, count BIGINT)")
    con.executemany("INSERT INTO u VALUES (?, 'c1', ?, ?, ?, ?)", [(p, n, e, T, c) for p, n, e, c in rows])
    con.execute(f"COPY u TO '{path}' (FORMAT parquet)")
    con.close()
    return path


def run_tree(tmp_path, rows=UNITS, depth=3):
    out = tree(write_units(tmp_path / "units.parquet", rows), release="v0.1", attribution="test-tokens",
               identity=FakeIdentity(), affiliation=FakeAffiliation(), out=tmp_path / "t" / "tree.parquet",
               depth=depth, memory_limit="256MB")
    con = duckdb.connect()
    cur = con.execute(f"SELECT * FROM read_parquet('{out}')")
    names = [d[0] for d in cur.description]
    return {r[names.index("node")]: dict(zip(names, r)) for r in cur.fetchall()}, names


@pytest.fixture
def nodes(tmp_path):
    return run_tree(tmp_path)


def test_columns_and_keys(nodes):
    rows, names = nodes
    assert tuple(names) == COLUMNS
    r = rows["/"]
    assert (r["release"], r["attribution"], r["identity"], r["affiliation"]) == (
        "v0.1", "test-tokens", "fake-identity", "fake-affiliation")


def test_nodes_depths_and_parents(nodes):
    rows, _ = nodes
    assert {n: (r["depth"], r["parent"]) for n, r in rows.items()} == {
        "/": (0, None),
        "drivers": (1, "/"), "net": (1, "/"),
        "drivers/gpu": (2, "drivers"), "drivers/net": (2, "drivers"), "net/core": (2, "net"),
        "drivers/gpu/drm": (3, "drivers/gpu"),
    }


def test_units_are_summed_over_every_file_below(nodes):
    rows, _ = nodes
    assert rows["/"]["units"] == 186
    assert rows["drivers"]["units"] == 174
    assert rows["drivers/gpu"]["units"] == 164


def test_person_and_firm_pf(nodes):
    rows, _ = nodes
    gpu = rows["drivers/gpu"]
    # persons b 70, a 60, c 30, e 4: 70 < 82, 130 >= 82; firms corp 94, other 70: 94 >= 82
    assert (gpu["person_pf"], gpu["firm_pf"], gpu["person_holders"], gpu["firm_holders"]) == (2, 1, 4, 2)
    assert (gpu["person_pf_class"], gpu["firm_pf_class"]) == ("Transitioning", "Hoarded")
    assert gpu["top_firm"] == "corp" and gpu["top_firm_share"] == pytest.approx(94 / 164)
    root = rows["/"]
    assert (root["person_pf"], root["firm_pf"], root["person_holders"], root["firm_holders"]) == (2, 1, 5, 2)


def test_non_firms_leave_the_firm_pf_and_lower_the_coverage(nodes):
    rows, _ = nodes
    assert rows["drivers"]["firm_coverage"] == pytest.approx(164 / 174)
    net = rows["drivers/net"]
    assert (net["person_pf"], net["firm_pf"], net["firm_holders"], net["firm_coverage"]) == (1, 0, 0, 0)
    assert net["firm_pf_class"] is None and net["top_firm"] is None and net["person_pf_class"] == "Hoarded"


def test_depth_cuts_the_nodes_not_the_units(tmp_path):
    rows, _ = run_tree(tmp_path, depth=2)
    assert "drivers/gpu/drm" not in rows and rows["drivers/gpu"]["units"] == 164
    with pytest.raises(ValueError):
        run_tree(tmp_path, depth=0)


def test_exact_half_is_one_owner(tmp_path):
    rows, _ = run_tree(tmp_path, [("x/a.c", "Ann A", "ann@corp.test", 50), ("x/a.c", "Bob B", "bob@other.test", 50)])
    assert (rows["x"]["person_pf"], rows["x"]["firm_pf"]) == (1, 1)


@pytest.mark.parametrize("pf, cls", [(0, None), (None, None), (1, "Hoarded"), (2, "Transitioning"),
                                     (3, "Team"), (5, "Team"), (6, "Community"), (40, "Community")])
def test_pf_class(pf, cls):
    assert pf_class(pf) == cls


def test_pf_equals_the_elephant_factor_of_the_summed_units(tmp_path):
    rng = random.Random(7)
    names = list(PERSONS)
    emails = {n: f"{n.split()[0].lower()}@{rng.choice(list(ORGS) + ['home.test'])}" for n in names}
    paths = [f"{a}/{b}/f{i}.c" for a in ("d", "e") for b in ("x", "y", "z") for i in range(3)]
    rows = [(p, n, emails[n], rng.randint(1, 30)) for p in paths for n in rng.sample(names, rng.randint(1, 5))]
    got, _ = run_tree(tmp_path, rows)
    aff = FakeAffiliation()
    want = defaultdict(lambda: (defaultdict(int), defaultdict(int)))
    for p, n, e, c in rows:
        parts = p.split("/")[:-1]
        for node in ["/"] + ["/".join(parts[:k]) for k in range(1, len(parts) + 1)]:
            want[node][0][PERSONS[n]] += c
            want[node][1][aff.organization(e)] += c
    assert set(got) == set(want)
    for node, (persons, firms) in want.items():
        assert got[node]["person_pf"] == elephant_factor(persons), node
        assert got[node]["firm_pf"] == elephant_factor(firms, exclude=NON_FIRMS), node
        assert got[node]["person_holders"] == len(persons)
        assert got[node]["firm_holders"] == len(set(firms) - NON_FIRMS)


def test_no_person_ids_names_or_emails(nodes):
    rows, _ = nodes
    text = repr(rows)
    for needle in [*PERSONS, *PERSONS.values(), "@", "ann", "bob"]:
        assert needle not in text
