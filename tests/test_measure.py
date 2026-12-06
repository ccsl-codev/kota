from collections import defaultdict
from datetime import datetime

import duckdb
import pytest

from kota.adapters.base import INDEPENDENT, NON_FIRMS, PRE_GIT_IMPORT, UNKNOWN
from kota.adapters.subsystem import TopDirAdapter
from kota.metrics.core import summary, tf_ratio
from kota.sources import ctp_dataset
from kota.sources.ctp_dataset import DatasetFirm, DatasetPerson
from kota.stages.measure import ALL, measure

KEY = b"kota-test-key-not-secret"
T = datetime(2024, 1, 2, 3, 4, 5)

UNITS = [
    ("net/core/a.c", "c1", "Alice Example", "alice@corp.test", T, 60),
    ("net/core/a.c", "c2", "Bob Sample", "bob@free.test", T, 40),
    ("net/core/b.c", "c3", "Alice Example", "alice@corp.test", T, 10),
    ("net/core/b.c", "c4", "Carol Person", "carol@other.test", T, 90),
    ("drivers/x/c.c", "c5", "Bob Sample", "bob@free.test", T, 30),
    ("drivers/x/c.c", "c6", "Dan Nobody", "dan@nowhere.test", T, 70),
    ("README", "c7", "Carol Person", "carol@other.test", T, 5),
]
NAMES_AND_EMAILS = {s for u in UNITS for s in (u[2], u[3])}
PERSONS = {"Alice Example": "p-a", "Bob Sample": "p-b", "Carol Person": "p-c", "Dan Nobody": "p-d"}
ORGS = {"corp.test": "corp", "other.test": "other", "free.test": "free-provider"}


class FakeIdentity:
    name = "fake-identity"

    def person(self, author_name, author_email):
        return PERSONS[author_name]


class FakeAffiliation:
    name = "fake-affiliation"

    def __init__(self):
        self.calls = []

    def organization(self, author_email, when=None):
        self.calls.append(when)
        return ORGS.get(author_email.split("@")[1], INDEPENDENT)


class NetOnly:
    name = "net-only"

    def subsystems(self, path):
        if path.startswith("net/"):
            return ["netdev", "core"] if path.endswith("a.c") else ["netdev"]
        return []


def write_units(path, rows=UNITS):
    con = duckdb.connect()
    con.execute('CREATE TABLE u (path VARCHAR, "commit" VARCHAR, author_name VARCHAR, '
                'author_email VARCHAR, author_time TIMESTAMP, "count" BIGINT)')
    con.executemany("INSERT INTO u VALUES (?, ?, ?, ?, ?, ?)", rows)
    con.execute(f"COPY u TO '{path}' (FORMAT parquet)")
    con.close()
    return path


def read(path):
    con = duckdb.connect()
    rel = con.sql(f"SELECT * FROM read_parquet('{path}')")
    cols = rel.columns
    rows = [dict(zip(cols, r)) for r in rel.fetchall()]
    con.close()
    return rows


def file_holders(layer, paths):
    fh = defaultdict(lambda: defaultdict(int))
    for p, _, name, email, _, n in UNITS:
        if p in paths:
            h = PERSONS[name] if layer == "person" else ORGS.get(email.split("@")[1], INDEPENDENT)
            fh[p][h] += n
    return {p: dict(hc) for p, hc in fh.items()}


@pytest.fixture
def run(tmp_path):
    units = write_units(tmp_path / "units.parquet")
    aff = FakeAffiliation()
    out = measure(units, release="v0.1", attribution="test-tokens",
                  subsystems=[NetOnly(), TopDirAdapter(1)], identity=FakeIdentity(),
                  affiliation=aff, out_dir=tmp_path / "out", memory_limit="256MB", files=True)
    return out, aff


def test_outputs_have_the_columns(run):
    out, _ = run
    holders, metrics, files = read(out["holders"]), read(out["metrics"]), read(out["files"])
    keys = ["release", "attribution", "identity", "affiliation", "tie_break", "subsystem_rule",
            "subsystem", "layer"]
    assert list(holders[0]) == keys + ["holder", "units", "share", "share_firm"]
    assert list(metrics[0]) == keys + list(summary({"f": {"h": 1}})) + [
        "pony_factor", "tf_ratio", "log2_ratio", "fold_ratio", "gdi"]
    assert list(files[0]) == keys[:6] + [
        "path", "subsystems", "units", "person_holders", "person_top_share", "firm_units",
        "firm_holders", "firm_top_share", "first_author_time", "last_author_time", "commits"]
    for rows in (holders, metrics, files):
        assert {(r["release"], r["attribution"], r["identity"], r["affiliation"], r["tie_break"])
                for r in rows} == {("v0.1", "test-tokens", "fake-identity", "fake-affiliation", "units")}


def test_one_row_per_rule_subsystem_and_layer(run):
    metrics = read(run[0]["metrics"])
    keys = sorted((m["subsystem_rule"], m["subsystem"], m["layer"]) for m in metrics)
    expected = sorted((r, s, layer) for r, subs in [
        ("net-only", [ALL, "netdev", "core"]),
        ("top-dir-1", [ALL, "net", "drivers", "(root)"]),
    ] for s in subs for layer in ("person", "firm"))
    assert keys == expected


@pytest.mark.parametrize("rule,subsystem,paths", [
    ("net-only", ALL, {u[0] for u in UNITS}),
    ("top-dir-1", ALL, {u[0] for u in UNITS}),
    ("net-only", "netdev", {"net/core/a.c", "net/core/b.c"}),
    ("net-only", "core", {"net/core/a.c"}),
    ("top-dir-1", "drivers", {"drivers/x/c.c"}),
])
def test_metrics_equal_summary(run, rule, subsystem, paths):
    metrics = read(run[0]["metrics"])
    got = {m["layer"]: m for m in metrics if (m["subsystem_rule"], m["subsystem"]) == (rule, subsystem)}
    for layer, exclude in (("person", frozenset()), ("firm", NON_FIRMS)):
        want = summary(file_holders(layer, paths), exclude=exclude)
        row = got[layer]
        for k, v in want.items():
            assert row[k] == pytest.approx(v), (layer, k)


def test_holders_units_and_shares(run):
    holders = read(run[0]["holders"])
    sel = {(h["layer"], h["holder"]): h for h in holders
           if (h["subsystem_rule"], h["subsystem"]) == ("net-only", "netdev")}
    assert sel[("person", "p-a")]["units"] == 70
    assert sel[("person", "p-c")]["units"] == 90
    assert sel[("firm", "corp")]["units"] == 70
    assert sel[("firm", "free-provider")]["units"] == 40
    assert sel[("firm", "corp")]["share"] == pytest.approx(70 / 200)
    assert sel[("firm", "corp")]["share_firm"] == pytest.approx(70 / 160)
    assert sel[("firm", "other")]["share_firm"] == pytest.approx(90 / 160)
    assert sel[("firm", "free-provider")]["share_firm"] is None
    assert sel[("person", "p-a")]["share_firm"] is None
    totals = defaultdict(float)
    for h in holders:
        totals[(h["subsystem_rule"], h["subsystem"], h["layer"])] += h["share"]
    assert all(v == pytest.approx(1.0) for v in totals.values())
    firm = defaultdict(float)
    for h in holders:
        if h["share_firm"] is not None:
            firm[(h["subsystem_rule"], h["subsystem"])] += h["share_firm"]
    assert firm and all(v == pytest.approx(1.0) for v in firm.values())


def _metrics_by_person(tmp_path, secret, tie_break):
    from kota.adapters.identity import CregitUnify
    units = tmp_path / "units.parquet"
    if not units.exists():
        write_units(units, TIE_UNITS)
    ident = CregitUnify([(u[2], u[3]) for u in TIE_UNITS], secret=secret)
    back = {ident.person(u[2], u[3]): u[2] for u in TIE_UNITS}
    out = measure(units, release="r", attribution="a", subsystems=[TopDirAdapter(1)],
                  identity=ident, affiliation=FakeAffiliation(), tie_break=tie_break,
                  out_dir=tmp_path / f"out-{secret.decode()}-{tie_break}")
    rows = []
    for m in read(out["metrics"]):
        if m["layer"] == "person":
            m["truck_factor_removed"] = [back[h] for h in m["truck_factor_removed"]]
            rows.append(m)
    return sorted(rows, key=lambda m: m["subsystem"])


TIE_UNITS = [(f"d/f{i}.c", f"c{i}", f"Person {i}", f"p{i}@corp.test", T, 10 + i) for i in range(6)]


def test_two_pseudonym_keys_give_the_same_metrics_under_units(tmp_path):
    a = _metrics_by_person(tmp_path, b"kota-key-one", "units")
    b = _metrics_by_person(tmp_path, b"kota-key-two", "units")
    assert a == b
    assert a[0]["truck_factor_removed"] == ["Person 5", "Person 4", "Person 3", "Person 2"]


def test_unknown_tie_break_is_refused(tmp_path):
    with pytest.raises(ValueError):
        measure(write_units(tmp_path / "u.parquet"), release="r", attribution="a", subsystems=[],
                identity=FakeIdentity(), affiliation=FakeAffiliation(), tie_break="name",
                out_dir=tmp_path / "out")


def test_affiliation_gets_the_author_time(run):
    assert set(run[1].calls) == {T}


def test_no_names_or_emails_in_outputs(run):
    for path in run[0].values():
        for row in read(path):
            for v in row.values():
                vals = v if isinstance(v, list) else [v]
                assert not any(isinstance(s, str) and s in NAMES_AND_EMAILS for s in vals)


def test_relation_input(tmp_path):
    units = write_units(tmp_path / "units.parquet")
    con = duckdb.connect()
    rel = con.sql(f"SELECT * FROM read_parquet('{units}') WHERE path LIKE 'net/%'")
    out = measure(rel, release="r", attribution="a", subsystems=[NetOnly()],
                  identity=FakeIdentity(), affiliation=FakeAffiliation(),
                  out_dir=tmp_path / "out", con=con, files=False)
    metrics = read(out["metrics"])
    assert set(out) == {"holders", "metrics"} and not (tmp_path / "out" / "files.parquet").exists()
    kernel = next(m for m in metrics if m["subsystem"] == ALL and m["layer"] == "person")
    assert kernel["units"] == 200
    assert kernel["files"] == 2


def test_relation_input_needs_its_connection(tmp_path):
    units = write_units(tmp_path / "units.parquet")
    rel = duckdb.connect().sql(f"SELECT * FROM read_parquet('{units}')")
    with pytest.raises(ValueError):
        measure(rel, release="r", attribution="a", subsystems=[NetOnly()],
                identity=FakeIdentity(), affiliation=FakeAffiliation(), out_dir=tmp_path / "out")


DATASET_ROWS = [
    ("net/a.c", 0, "c1", "Alice Example", "Alice@Corp.test", "2024-01-02 03:04:05", "Alice Example", "alice@corp.test", "pid-alice", "Corp"),
    ("net/a.c", 0, "c1", "Alice Example", "Alice@Corp.test", "2024-01-02 03:04:05", "Alice Example", "alice@corp.test", "pid-alice", "Corp"),
    ("net/a.c", 1, "c1", "Alice Example", "Alice@Corp.test", "2024-01-02 03:04:05", "Alice Example", "alice@corp.test", "pid-alice", "Corp"),
    ("net/a.c", 0, "c2", "Bob Sample", "bob@free.test", "2024-02-01 00:00:00", "Eve Committer", "eve@maint.test", None, "(Independent)"),
    ("gpu/regs_sh_mask.h", 0, "c1", "Alice Example", "Alice@Corp.test", "2024-01-02 03:04:05", "Alice Example", "alice@corp.test", "pid-alice", "Corp"),
    ("gpu/regs_offset.h", 0, "c1", "Alice Example", "Alice@Corp.test", "2024-01-02 03:04:05", "Alice Example", "alice@corp.test", "pid-alice", "Corp"),
    ("gpu/regs_enum.h", 0, "c1", "Alice Example", "Alice@Corp.test", "2024-01-02 03:04:05", "Alice Example", "alice@corp.test", "pid-alice", "Corp"),
    ("gpu/xenum.h", 0, "c3", "Carol Person", "carol@old.test", "2005-04-16 00:00:00", "Carol Person", "carol@old.test", "pid-carol", "(Pre-git import)"),
    ("gpu/xenum.h", 0, "c4", "Dan Nobody", "dan@none.test", "2010-01-01 00:00:00", "Dan Nobody", "dan@none.test", "pid-dan", ""),
]


@pytest.fixture
def dataset(tmp_path):
    path = tmp_path / "fake-dataset.parquet"
    con = duckdb.connect()
    con.execute("CREATE TABLE d (file_path VARCHAR, is_structural BIGINT, original_commit_sha VARCHAR, "
                "author_name VARCHAR, author_email VARCHAR, author_date VARCHAR, committer_name VARCHAR, "
                "committer_email VARCHAR, personid VARCHAR, firm VARCHAR)")
    con.executemany("INSERT INTO d VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", DATASET_ROWS)
    con.execute(f"COPY d TO '{path}' (FORMAT parquet)")
    con.close()
    return path


def test_dataset_units_follow_the_icsme_rules(dataset, tmp_path):
    out = ctp_dataset.write_units(dataset, tmp_path / "units.parquet", memory_limit="256MB")
    rows = sorted((r["path"], r["commit"], r["count"], r["author_time"]) for r in read(out))
    assert rows == [
        ("gpu/xenum.h", "c3", 1, datetime(2005, 4, 16)),
        ("gpu/xenum.h", "c4", 1, datetime(2010, 1, 1)),
        ("net/a.c", "c1", 2, datetime(2024, 1, 2, 3, 4, 5)),
        ("net/a.c", "c2", 1, datetime(2024, 2, 1)),
    ]
    assert list(read(out)[0]) == ["path", "commit", "author_name", "author_email", "author_time", "count"]


def test_dataset_identity_pairs_include_committers(dataset):
    pairs = ctp_dataset.identity_pairs(dataset)
    assert ("Eve Committer", "eve@maint.test") in pairs
    assert ("Alice Example", "Alice@Corp.test") in pairs


def test_dataset_person_and_firm(dataset):
    person = DatasetPerson.from_dataset(dataset, secret=KEY)
    firm = DatasetFirm.from_dataset(dataset)
    assert person.name == "dataset-person" and firm.name == "dataset-firm"
    a = person.person("Alice Example", "Alice@Corp.test")
    assert a not in ("pid-alice", "Alice Example") and len(a) == 16
    assert a == DatasetPerson({("Alice Example", "Alice@Corp.test"): "pid-alice"}, secret=KEY).person(
        "Alice Example", "Alice@Corp.test")
    assert person.person("Bob Sample", "bob@free.test") == person.person("Other Name", "BOB@free.test")
    assert firm.organization("ALICE@corp.test") == "Corp"
    assert firm.organization("bob@free.test") == INDEPENDENT
    assert firm.organization("carol@old.test") == PRE_GIT_IMPORT
    assert firm.organization("dan@none.test") == UNKNOWN
    assert firm.organization("missing@nowhere.test") == UNKNOWN


def test_pony_factor_is_the_person_elephant_factor(run):
    for m in read(run[0]["metrics"]):
        if m["layer"] == "person":
            assert m["pony_factor"] == m["elephant_factor"]
        else:
            assert m["pony_factor"] is None


def test_tf_ratio_and_log2_ratio_on_firm_rows(run):
    import math
    metrics = read(run[0]["metrics"])
    tf = {(m["subsystem_rule"], m["subsystem"], m["layer"]): m["truck_factor"] for m in metrics}
    checked = 0
    for m in metrics:
        if m["layer"] == "person":
            assert m["tf_ratio"] is None and m["log2_ratio"] is None
            continue
        p, f = tf[(m["subsystem_rule"], m["subsystem"], "person")], m["truck_factor"]
        if f:
            checked += 1
            assert m["tf_ratio"] == pytest.approx(p / f)
            assert m["log2_ratio"] == pytest.approx(math.log2(p / f))
        else:
            assert m["tf_ratio"] is None and m["log2_ratio"] is None
    assert checked


def test_deprecated_columns_repeat_the_new_ones(run):
    for m in read(run[0]["metrics"]):
        assert m["fold_ratio"] == m["tf_ratio"]
        assert m["gdi"] == m["log2_ratio"]


def test_files_table(run):
    files = {(r["subsystem_rule"], r["path"]): r for r in read(run[0]["files"])}
    assert len(files) == 2 * 4
    a = files[("net-only", "net/core/a.c")]
    assert a["subsystems"] == ["core", "netdev"]
    assert (a["units"], a["person_holders"], a["person_top_share"]) == (100, 2, pytest.approx(0.6))
    assert (a["firm_units"], a["firm_holders"], a["firm_top_share"]) == (60, 1, 1.0)
    b = files[("net-only", "net/core/b.c")]
    assert (b["firm_units"], b["firm_holders"], b["firm_top_share"]) == (100, 2, pytest.approx(0.9))
    c = files[("net-only", "drivers/x/c.c")]
    assert c["subsystems"] == []
    assert (c["firm_units"], c["firm_holders"], c["firm_top_share"]) == (0, 0, None)
    assert files[("top-dir-1", "README")]["subsystems"] == ["(root)"]
    assert files[("top-dir-1", "drivers/x/c.c")]["subsystems"] == ["drivers"]


def test_files_local_metrics(tmp_path):
    t1, t2, t3 = datetime(2020, 1, 1), datetime(2022, 6, 1), datetime(2024, 3, 3)
    rows = [
        ("a.c", "c1", "Alice Example", "alice@corp.test", t2, 3),
        ("a.c", "c2", "Bob Sample", "bob@free.test", t1, 4),
        ("a.c", "c3", "Alice Example", "alice@corp.test", t3, 1),
        ("a.c", "c3", "Carol Person", "carol@other.test", t3, 2),
        ("b.c", "c1", "Alice Example", "alice@corp.test", t2, 5),
    ]
    out = measure(write_units(tmp_path / "u.parquet", rows), release="r", attribution="a",
                  subsystems=[TopDirAdapter(1)], identity=FakeIdentity(),
                  affiliation=FakeAffiliation(), out_dir=tmp_path / "out", files=True)
    files = {r["path"]: r for r in read(out["files"])}
    assert (files["a.c"]["first_author_time"], files["a.c"]["last_author_time"]) == (t1, t3)
    assert (files["a.c"]["commits"], files["a.c"]["units"], files["a.c"]["person_holders"]) == (3, 10, 3)
    assert (files["b.c"]["first_author_time"], files["b.c"]["last_author_time"]) == (t2, t2)
    assert files["b.c"]["commits"] == 1


def test_default_rows_name_the_share_rule(run):
    metrics = read(run[0]["metrics"])
    assert {(m["expert_rule"], m["tau"]) for m in metrics} == {("share", 0.05)}


def _history(tmp_path):
    from kota.stages.history import write_history

    alice, bob, carol, dan = (("Alice Example", "alice@corp.test"), ("Bob Sample", "bob@free.test"),
                              ("Carol Person", "carol@other.test"), ("Dan Nobody", "dan@nowhere.test"))
    rows = ([("net/core/a.c", *alice, 1), ("net/core/a.c", *bob, 0)]
            + [("net/core/b.c", *carol, 1)] + [("net/core/b.c", *alice, 0)] * 9
            + [("drivers/x/c.c", *dan, 1), ("README", *carol, 1)])
    return write_history(rows, tmp_path / "history.parquet", memory_limit="256MB") and (
        tmp_path / "history.parquet")


def test_expert_rules_give_one_row_each(tmp_path):
    units = write_units(tmp_path / "units.parquet")
    rules = [("share", 0.05), ("share", 0.5), ("doa-avelino-2016", None)]
    out = measure(units, release="v0.1", attribution="test-tokens", subsystems=[TopDirAdapter(1)],
                  identity=FakeIdentity(), affiliation=FakeAffiliation(), out_dir=tmp_path / "out",
                  memory_limit="256MB", files=False, expert_rules=rules, history=_history(tmp_path))
    metrics = read(out["metrics"])
    assert len(metrics) == 4 * 2 * 3
    by = {(m["subsystem"], m["layer"], m["expert_rule"], m["tau"]): m for m in metrics}
    for sub in (ALL, "net", "drivers", "(root)"):
        for layer, exclude in (("person", frozenset()), ("firm", NON_FIRMS)):
            paths = {p for p, *_ in UNITS if sub == ALL or p.split("/")[0] == sub
                     or (sub == "(root)" and "/" not in p)}
            for tau in (0.05, 0.5):
                m = by[(sub, layer, "share", tau)]
                assert m["truck_factor"] == summary(file_holders(layer, paths), tau=tau,
                                                    exclude=exclude)["truck_factor"]
    doa_all = by[(ALL, "person", "doa-avelino-2016", None)]
    # a.c: p-a 4.33, p-b 3.23 < 3.293; b.c: p-a 4.55 (DL 9), p-c 3.82 (FA, AC 9) is 0.84 of it
    assert doa_all["truck_factor"] == 2 == summary(
        file_holders("person", {p for p, *_ in UNITS}), experts={
            "net/core/a.c": {"p-a"}, "net/core/b.c": {"p-a", "p-c"}, "drivers/x/c.c": {"p-d"},
            "README": {"p-c"}}, expert_rule="doa-avelino-2016")["truck_factor"]
    firm = by[(ALL, "firm", "doa-avelino-2016", None)]
    assert firm["tf_ratio"] == tf_ratio(doa_all["truck_factor"], firm["truck_factor"])


def test_fallback_is_a_column_of_each_expert_setting(tmp_path):
    units = write_units(tmp_path / "units.parquet")
    rules = [("share", 0.5, True), ("share", 0.5, False), ("share", 0.05), ("doa-avelino-2016", None)]
    out = measure(units, release="v0.1", attribution="test-tokens", subsystems=[TopDirAdapter(1)],
                  identity=FakeIdentity(), affiliation=FakeAffiliation(), out_dir=tmp_path / "out",
                  memory_limit="256MB", files=False, expert_rules=rules, history=_history(tmp_path))
    metrics = read(out["metrics"])
    cols = list(metrics[0])
    assert cols[cols.index("tau") + 1] == "fallback"
    assert {(m["expert_rule"], m["tau"], m["fallback"]) for m in metrics} == {
        ("share", 0.5, True), ("share", 0.5, False), ("share", 0.05, True), ("doa-avelino-2016", None, None)}
    by = {(m["subsystem"], m["layer"], m["tau"], m["fallback"]): m for m in metrics if m["expert_rule"] == "share"}
    for (sub, layer, tau, fallback), m in by.items():
        paths = {p for p, *_ in UNITS if sub == ALL or p.split("/")[0] == sub
                 or (sub == "(root)" and "/" not in p)}
        exclude = NON_FIRMS if layer == "firm" else frozenset()
        assert m["truck_factor"] == summary(file_holders(layer, paths), tau=tau, exclude=exclude,
                                            fallback_largest=fallback)["truck_factor"]
    for bad in ([("share", 0.5, "no")], [("share", 0.5, None)], [("doa-avelino-2016", None, True)]):
        with pytest.raises(ValueError):
            measure(units, release="v0.1", attribution="t", subsystems=[TopDirAdapter(1)],
                    identity=FakeIdentity(), affiliation=FakeAffiliation(), out_dir=tmp_path / "bad",
                    memory_limit="256MB", expert_rules=bad, history=tmp_path / "none.parquet")


def test_doa_needs_history_and_known_rules(tmp_path):
    units = write_units(tmp_path / "units.parquet")
    kw = dict(release="v0.1", attribution="t", subsystems=[TopDirAdapter(1)], identity=FakeIdentity(),
              affiliation=FakeAffiliation(), out_dir=tmp_path / "out", memory_limit="256MB")
    with pytest.raises(ValueError):
        measure(units, expert_rules=[("doa-avelino-2016", None)], **kw)
    for bad in ([("share", None)], [("share", 0)], [("doa-avelino-2016", 0.1)], [("x", 0.1)], []):
        with pytest.raises(ValueError):
            measure(units, expert_rules=bad, history=tmp_path / "none.parquet", **kw)


def test_unit_filter_keeps_only_the_accepted_files(tmp_path):
    from kota.filetypes import unit_filter

    units = write_units(tmp_path / "units.parquet")
    out = measure(units, release="v0.1", attribution="test-tokens", subsystems=[NetOnly(), TopDirAdapter(1)],
                  identity=FakeIdentity(), affiliation=FakeAffiliation(), out_dir=tmp_path / "out",
                  memory_limit="256MB", unit_filter=unit_filter("code"))
    holders, metrics, files = read(out["holders"]), read(out["metrics"]), read(out["files"])
    assert list(metrics[0])[:6] == ["release", "attribution", "identity", "affiliation", "tie_break", "unit_filter"]
    assert {r["unit_filter"] for rows in (holders, metrics, files) for r in rows} == {"code"}
    assert {r["path"] for r in files} == {"net/core/a.c", "net/core/b.c", "drivers/x/c.c"}  # README is documentation
    top = {(r["subsystem_rule"], r["subsystem"]) for r in metrics}
    assert ("top-dir-1", "(root)") not in top and ("top-dir-1", "net") in top
    kernel = sum(r["units"] for r in holders if r["subsystem"] == ALL and r["layer"] == "person"
                 and r["subsystem_rule"] == "net-only")
    assert kernel == 300
