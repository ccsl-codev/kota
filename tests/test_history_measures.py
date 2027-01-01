from datetime import UTC, datetime

import duckdb
import pytest

from kota.adapters.base import INDEPENDENT
from kota.stages import history_measures as hm
from kota.stages.measure import ALL

TAG = datetime(2026, 10, 18, 12, 0, 0, tzinfo=UTC)
PEOPLE = {"Ann A": "p-a", "Bob B": "p-b", "Cid C": "p-c", "Dan D": "p-d"}
ORGS = {"corp.test": "corp", "other.test": "other", "home.test": INDEPENDENT}
SUBS = {"drv/a.c": ["A"], "drv/b.c": ["A"], "drv/sub/d.c": ["B"], "lib/c.c": ["L"]}
PATHS_AT_TAG = {"drv/a.c", "drv/b.c", "drv/sub/d.c", "lib/c.c"}

# sha, author, e-mail, author time
COMMITS = [
    ("s1", "Ann A", "ann@corp.test", datetime(2020, 1, 1)),
    ("s6", "Ann A", "ann@corp.test", datetime(2020, 2, 1)),
    ("s2", "Bob B", "bob@other.test", datetime(2026, 6, 1)),
    ("s3", "Cid C", "cid@home.test", datetime(2019, 1, 1)),
    ("s4", "Cid C", "cid@home.test", datetime(2085, 1, 1)),
    ("s5", "Dan D", "dan@corp.test", datetime(1970, 1, 1, 0, 0, 1)),
]


def tok(path, tid, born, died=None, alive=False, mainline=True, origin=None, text="name|x", out_ts=None):
    op, ot, ob = origin or (path, tid, born)
    return {"file_path": path, "token_id": tid, "token": text, "born_sha": born, "died_sha": died,
            "tip_index": tid if alive else None, "mainline_in_sha": born if mainline else None,
            "mainline_out_ts": out_ts if out_ts is not None else (None if alive else 100),
            "origin_path": op, "origin_token_id": ot, "origin_born_sha": ob}


ROWS = (
    [tok("drv/a.c", i, "s1", alive=True) for i in range(1, 5)]
    + [tok("drv/a.c", 1, "s1", alive=True)]
    + [tok("drv/a.c", i, "s1", died="s2") for i in (5, 6)]
    + [tok("drv/a.c", 7, "s1", died="s6")]
    + [tok("old/x.c", i, "s3", died="s2", out_ts=50) for i in (1, 2, 3)]
    + [tok("drv/b.c", i + 10, "s2", alive=True, origin=("old/x.c", i, "s3")) for i in (1, 2, 3)]
    + [tok("old/x.c", i, "s3", died="s2") for i in (4, 5)]
    + [tok("drv/gone.c", i, "s1", died="s2") for i in (1, 2)]
    + [tok("drv/sub/old.c", 1, "s2", died="s4")]
    + [tok("drv/sub/d.c", i, "s2", alive=True) for i in (1, 2)]
    + [tok("lib/c.c", 1, "s5", alive=True)]
    + [tok("drv/a.c", 8, "s1", alive=True, text="begin_unit|x")]
    + [tok("drv/a.c", 9, "s3", died="s3", mainline=False)]
    + [tok("lib/c.c", 2, "s1")]
)


class FakeIdentity:
    name = "fake-identity"

    def person(self, author_name, author_email):
        return PEOPLE[author_name]


class FakeAffiliation:
    name = "fake-affiliation"

    def organization(self, author_email, when=None):
        return ORGS[author_email.split("@")[1]]


class FileMap:
    name = "file-map"

    def subsystems(self, path):
        return SUBS.get(path, [])


def _write(con, rows, out, types):
    cols = list(types)
    con.execute(f"CREATE OR REPLACE TABLE t ({', '.join(f'{c} {types[c]}' for c in cols)})")
    con.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(cols))})", [[r[c] for c in cols] for r in rows])
    con.execute(f"COPY t TO '{out}' (FORMAT parquet)")


@pytest.fixture
def inputs(tmp_path):
    con = duckdb.connect()
    history, commits = tmp_path / "history.parquet", tmp_path / "commits.parquet"
    _write(con, ROWS, history, {
        "file_path": "VARCHAR", "token_id": "BIGINT", "token": "VARCHAR", "born_sha": "VARCHAR",
        "died_sha": "VARCHAR", "tip_index": "BIGINT", "mainline_in_sha": "VARCHAR", "mainline_out_ts": "BIGINT",
        "origin_path": "VARCHAR", "origin_token_id": "BIGINT", "origin_born_sha": "VARCHAR"})
    rows = [{"sha": s, "original_sha": "o" + s, "author_name": n, "author_email": e, "author_time": t}
            for s, n, e, t in COMMITS]
    _write(con, rows, commits, {"sha": "VARCHAR", "original_sha": "VARCHAR", "author_name": "VARCHAR",
                                "author_email": "VARCHAR", "author_time": "TIMESTAMP"})
    return history, commits


def run(history, commits, out, chunks=1):
    lineages = hm.write_lineages(history, out / "lineages", chunks=chunks, memory_limit="1GB", threads=1)
    stats = hm.history_measures(lineages, commits, release="v-test", subsystems=[FileMap()],
                                identity=FakeIdentity(), affiliations=[FakeAffiliation()], tag_time=TAG,
                                out_root=out, memory_limit="1GB", threads=1)
    return stats, out / "fake-affiliation"


@pytest.fixture
def result(inputs, tmp_path):
    return run(*inputs, tmp_path / "out")


def read(path, where="true"):
    con = duckdb.connect()
    cur = con.execute(f"SELECT * FROM read_parquet('{path}') WHERE {where}")
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def by(rows, *keys):
    return {tuple(r[k] for k in keys) if len(keys) > 1 else r[keys[0]]: r for r in rows}


def test_lineages_count_a_moved_token_once_and_drop_structural_and_side_branch(result):
    stats, _ = result
    assert stats["tokens"] == {"added": 19, "alive": 10, "no_remover": 1}
    assert stats["paths"] == {"all": 7, "at_tag": 4}


def test_lineages_do_not_depend_on_the_chunks(inputs, tmp_path):
    one = run(*inputs, tmp_path / "one", chunks=1)[1]
    three = run(*inputs, tmp_path / "three", chunks=3)[1]
    for table in ("contribution", "deletions", "fate_holders"):
        a, b = read(one / f"{table}.parquet"), read(three / f"{table}.parquet")
        assert sorted(map(str, a)) == sorted(map(str, b))


def test_deleted_paths_take_the_nearest_existing_folder():
    resolve = hm.subsystem_resolver(FileMap(), PATHS_AT_TAG)
    assert resolve("drv/a.c") == (["A"], "tag", None)
    assert resolve("drv/gone.c") == (["A"], "folder", "drv")
    assert resolve("drv/sub/old.c") == (["B"], "folder", "drv/sub")
    assert resolve("drv/sub/deep/z.c") == (["B"], "folder", "drv/sub")
    assert resolve("old/x.c") == ([hm.DELETED_PATH], "none", None)
    assert resolve("top.c") == ([hm.DELETED_PATH], "none", None)


def test_paths_table_states_the_source(result):
    rows = by(read(result[1].parent / "paths.parquet"), "path")
    assert rows["drv/gone.c"]["source"] == "folder" and rows["drv/gone.c"]["subsystems"] == ["A"]
    assert rows["old/x.c"]["subsystems"] == [hm.DELETED_PATH] and not rows["old/x.c"]["at_tag"]
    assert rows["drv/b.c"]["at_tag"]


def test_contribution_per_holder(result):
    rows = by(read(result[1] / "contribution.parquet"), "subsystem", "layer", "holder")
    ann = rows[ALL, "person", "p-a"]
    assert (ann["added"], ann["alive"], ann["deleted"]) == (10, 4, 6)
    assert ann["deleted_share"] == pytest.approx(0.6)
    assert ann["added_share"] == pytest.approx(10 / 19) and ann["alive_share"] == pytest.approx(0.4)
    cid = rows[ALL, "person", "p-c"]
    assert (cid["added"], cid["alive"]) == (5, 3)
    corp = rows[ALL, "firm", "corp"]
    assert (corp["added"], corp["alive"], corp["is_firm"]) == (11, 5, True)
    assert rows[ALL, "firm", INDEPENDENT]["is_firm"] is False
    assert rows[ALL, "person", "p-a"]["is_firm"] is None
    a = [r for r in rows.values() if r["subsystem"] == "A" and r["layer"] == "person"]
    assert sum(r["added"] for r in a) == 12 and sum(r["alive"] for r in a) == 7
    assert rows[hm.DELETED_PATH, "person", "p-c"]["added"] == 2
    assert rows[hm.DELETED_PATH, "person", "p-c"]["alive_share"] is None
    assert {r["attribution"] for r in rows.values()} == {hm.ATTRIBUTION}


def test_deletion_matrix_and_self_deletion(result):
    rows = by(read(result[1] / "deletions.parquet", f"subsystem = '{ALL}'"), "remover", "original")
    assert {k: r["removed"] for k, r in rows.items()} == {
        ("other", "corp"): 4, ("other", INDEPENDENT): 2, ("corp", "corp"): 1,
        (INDEPENDENT, "other"): 1, (hm.NO_REMOVER, "corp"): 1}
    assert rows["other", "corp"]["share_of_original"] == pytest.approx(4 / 6)
    assert rows["other", INDEPENDENT]["original_is_firm"] is False
    assert rows[hm.NO_REMOVER, "corp"]["remover_is_firm"] is False
    assert rows[INDEPENDENT, "other"]["remover_is_firm"] is False
    s = by(read(result[1] / "self_deletion.parquet"), "subsystem")[ALL]
    assert (s["removed"], s["removed_firm_code"], s["same_firm"], s["same_person"], s["no_remover"]) == (9, 7, 1, 1, 1)
    assert s["same_firm_share"] == pytest.approx(1 / 7)


def test_fate_holders_use_valid_dates_and_the_leaver_rule(result):
    rows = by(read(result[1] / "fate_holders.parquet"), "layer", "holder")
    assert rows["person", "p-a"]["leaver"] is True
    assert rows["person", "p-a"]["last_commit"] == datetime(2020, 2, 1)
    assert rows["person", "p-b"]["leaver"] is False
    assert rows["person", "p-c"]["leaver"] is True
    assert rows["person", "p-c"]["last_commit"] == datetime(2019, 1, 1)
    assert rows["person", "p-d"]["leaver"] is None and rows["person", "p-d"]["last_commit"] is None
    assert rows["firm", "corp"]["leaver"] is True
    assert rows["firm", INDEPENDENT]["leaver"] is None
    a = rows["person", "p-a"]
    assert [a[f] for f in hm.FATES] == [4, 1, 4, 0, 1] and a["removed_same_person"] == 1
    assert rows["firm", "corp"]["removed_same_person"] is None


def test_fate_shares_of_leavers(result):
    rows = by(read(result[1] / "fate.parquet", f"subsystem = '{ALL}'"), "layer", "group")
    p = rows["person", "leaver"]
    assert (p["holders"], p["units"]) == (2, 15)
    assert [p[f] for f in hm.FATES] == [7, 1, 6, 0, 1]
    assert p["alive_share"] == pytest.approx(7 / 15) and p["other_firm_share"] == pytest.approx(6 / 15)
    active = rows["person", "active"]
    assert (active["units"], active["alive"], active["unaffiliated"]) == (3, 2, 1)
    f = rows["firm", "leaver"]
    assert (f["holders"], f["units"], f["alive"], f["same_firm"], f["other_firm"], f["no_remover"]) == (1, 11, 5, 1, 4, 1)
    assert sum(f[x + "_share"] for x in hm.FATES) == pytest.approx(1.0)


def test_metrics_put_alltime_next_to_surviving(result):
    rows = by(read(result[1] / "metrics.parquet"), "subsystem", "layer")
    person, firm = rows[ALL, "person"], rows[ALL, "firm"]
    assert (person["alltime_units"], person["surviving_units"]) == (19, 10)
    assert (person["alltime_holders"], person["surviving_holders"]) == (4, 4)
    assert (person["alltime_files"], person["surviving_files"]) == (7, 4)
    assert (firm["alltime_units"], firm["surviving_units"]) == (14, 7)
    assert firm["alltime_units_all"] == 19
    assert person["alltime_pony_factor"] == person["alltime_elephant_factor"] and firm["alltime_pony_factor"] is None
    assert person["alltime_tf_ratio"] is None
    assert firm["alltime_tf_ratio"] == pytest.approx(person["alltime_truck_factor"] / firm["alltime_truck_factor"])
    assert rows[hm.DELETED_PATH, "person"]["surviving_units"] == 0
    assert rows[hm.DELETED_PATH, "person"]["alltime_units"] == 2


def test_no_output_holds_a_name_or_an_email(result):
    out = result[1]
    con = duckdb.connect()
    for p in [*out.glob("*.parquet"), *out.parent.glob("*.parquet"), *(out.parent / "lineages").glob("*.parquet")]:
        text = str(con.execute(f"SELECT * FROM read_parquet('{p}')").fetchall())
        assert "@" not in text and not any(name in text for name in PEOPLE), p


def test_lineages_are_reused_when_the_history_is_the_same(inputs, tmp_path):
    history, _ = inputs
    out = tmp_path / "lin"
    hm.write_lineages(history, out, chunks=2, memory_limit="1GB", threads=1)
    first = (out / "part-000.parquet").stat().st_mtime_ns
    hm.write_lineages(history, out, chunks=2, memory_limit="1GB", threads=1)
    assert (out / "part-000.parquet").stat().st_mtime_ns == first
    hm.write_lineages(history, out, chunks=3, memory_limit="1GB", threads=1)
    assert len(list(out.glob("part-*.parquet"))) == 3


def test_a_stopped_run_keeps_its_parts(inputs, tmp_path):
    history, _ = inputs
    out = tmp_path / "lin"
    hm.write_lineages(history, out, chunks=3, memory_limit="1GB", threads=1)
    (out / "done.json").unlink()
    (out / "part-002.parquet").unlink()
    kept = (out / "part-000.parquet").stat().st_mtime_ns
    seen = []
    hm.write_lineages(history, out, chunks=3, memory_limit="1GB", threads=1, before_chunk=seen.append)
    assert seen == [2] and (out / "part-000.parquet").stat().st_mtime_ns == kept
    assert (out / "done.json").is_file() and not list(out.glob(".part-*"))


def test_held_memory_adds_the_process_memory():
    class System:
        def mem_available_gb(self):
            return 1.0

    assert hm.HeldMemory(System()).mem_available_gb() > 1.0


# The attribution values of contribution concentration (kota.sources.token_history).

from kota.sources import token_history as th  # noqa: E402
from kota.stages.measure import measure  # noqa: E402

COMPARED = [m for m in hm.METRICS] + ["pony_factor", "tf_ratio", "log2_ratio"]


def units_of(path):
    return read(path)


def measure_units(units, attribution, out):
    existing = sorted({r["path"] for r in units_of(units) if r["at_tag"]})
    return measure(units, release="v-test", attribution=attribution,
                   subsystems=[hm.HistoryPathAdapter(FileMap(), existing)], identity=FakeIdentity(),
                   affiliation=FakeAffiliation(), out_dir=out, memory_limit="1GB")


def test_lineage_units_give_the_alltime_measures_of_the_history_stage(inputs, tmp_path):
    history, commits = inputs
    _, out = run(history, commits, tmp_path / "hm")
    units = th.write_lineage_units(tmp_path / "hm" / "lineages" / "part-*.parquet", commits,
                                   tmp_path / "lineage-units.parquet", memory_limit="1GB")
    rows = units_of(units)
    assert sum(r["count"] for r in rows) == 19
    assert {r["commit"] for r in rows} == {"os1", "os2", "os3", "os5"}
    assert by([r for r in rows if r["path"] == "drv/b.c"], "commit")["os3"]["count"] == 3
    assert {r["path"]: r["at_tag"] for r in rows} == {
        "drv/a.c": True, "drv/b.c": True, "drv/sub/d.c": True, "lib/c.c": True,
        "old/x.c": False, "drv/gone.c": False, "drv/sub/old.c": False}
    paths = measure_units(units, th.LINEAGE_ATTRIBUTION, tmp_path / "m")
    got = by(read(paths["metrics"]), "subsystem", "layer")
    want = by(read(out / "metrics.parquet"), "subsystem", "layer")
    assert set(got) == set(want) and (hm.DELETED_PATH, "person") in got
    for k, w in want.items():
        for m in COMPARED:
            assert got[k][m] == w[f"alltime_{m}"], (k, m)


def test_commit_units_are_file_changes_of_added_and_removed_tokens(inputs, tmp_path):
    history, commits = inputs
    units = th.write_commit_units(history, commits, tmp_path / "commit-units.parquet", memory_limit="1GB")
    rows = units_of(units)
    assert sorted((r["path"], r["commit"], r["count"], r["at_tag"]) for r in rows) == sorted([
        ("drv/a.c", "os1", 1, True), ("drv/a.c", "os2", 1, True), ("drv/a.c", "os6", 1, True),
        ("drv/b.c", "os2", 1, True), ("drv/sub/d.c", "os2", 1, True),
        ("lib/c.c", "os5", 1, True), ("lib/c.c", "os1", 1, True),
        ("old/x.c", "os3", 1, False), ("old/x.c", "os2", 1, False),
        ("drv/gone.c", "os1", 1, False), ("drv/gone.c", "os2", 1, False),
        ("drv/sub/old.c", "os2", 1, False), ("drv/sub/old.c", "os4", 1, False)])
    assert by([r for r in rows if r["path"] == "drv/a.c"], "commit")["os6"]["author_name"] == "Ann A"


def test_commit_units_do_not_depend_on_the_chunks(inputs, tmp_path):
    history, commits = inputs
    one = units_of(th.write_commit_units(history, commits, tmp_path / "one.parquet", memory_limit="1GB"))
    three = units_of(th.write_commit_units(history, commits, tmp_path / "three.parquet",
                                           memory_limit="1GB", chunks=3))
    assert sorted(map(str, one)) == sorted(map(str, three))


def test_the_measures_run_on_commit_units(inputs, tmp_path):
    history, commits = inputs
    units = th.write_commit_units(history, commits, tmp_path / "commit-units.parquet", memory_limit="1GB")
    paths = measure_units(units, th.COMMIT_ATTRIBUTION, tmp_path / "m")
    holders = read(paths["holders"])
    person = {(r["subsystem"], r["holder"]): r["units"] for r in holders if r["layer"] == "person"}
    assert {h: u for (s, h), u in person.items() if s == ALL} == {"p-a": 4, "p-b": 6, "p-c": 2, "p-d": 1}
    assert {h: u for (s, h), u in person.items() if s == "A"} == {"p-a": 3, "p-b": 3}
    assert {h: u for (s, h), u in person.items() if s == "B"} == {"p-b": 2, "p-c": 1}
    firm = {r["holder"]: r["units"] for r in holders if r["layer"] == "firm" and r["subsystem"] == ALL}
    assert firm == {"corp": 5, "other": 6, INDEPENDENT: 2}
    rows = by(read(paths["metrics"]), "subsystem", "layer")
    a = rows["A", "person"]
    assert (a["files"], a["units"], a["holders"], a["attribution"]) == (3, 6, 2, th.COMMIT_ATTRIBUTION)
    assert a["hhi"] == pytest.approx(0.5) and a["effective_holders"] == pytest.approx(2.0)
    assert a["elephant_factor"] == 1 and a["pony_factor"] == 1
    assert (a["major_owners"], a["minor_owners"]) == (2, 0)
    assert rows[ALL, "firm"]["units"] == 11 and rows[ALL, "firm"]["units_all"] == 13
    files = by(read(paths["files"]), "path")
    assert files["drv/gone.c"]["subsystems"] == ["A"] and files["drv/gone.c"]["commits"] == 2
    assert files["old/x.c"]["subsystems"] == [hm.DELETED_PATH]


def test_history_path_adapter_keeps_the_rule_name_and_resolves_deleted_paths():
    adapter = hm.HistoryPathAdapter(FileMap(), PATHS_AT_TAG)
    assert adapter.name == FileMap.name
    assert adapter.subsystems("drv/a.c") == ["A"]
    assert adapter.subsystems("drv/gone.c") == ["A"]
    assert adapter.subsystems("drv/sub/old.c") == ["B"]
    assert adapter.subsystems("old/x.c") == [hm.DELETED_PATH]


@pytest.mark.parametrize("attribution", th.HISTORY_ATTRIBUTIONS)
def test_doa_does_not_apply_to_the_history_attributions(inputs, tmp_path, attribution):
    history, commits = inputs
    units = th.write_commit_units(history, commits, tmp_path / "u.parquet", memory_limit="1GB")
    with pytest.raises(ValueError, match="does not apply"):
        measure(units, release="v-test", attribution=attribution, subsystems=[FileMap()],
                identity=FakeIdentity(), affiliation=FakeAffiliation(), out_dir=tmp_path / "m",
                expert_rules=[("doa-avelino-2016", None)], history=tmp_path / "history.parquet")


def test_history_units_hold_no_other_columns_than_the_measure_stage_and_at_tag(inputs, tmp_path):
    history, commits = inputs
    _, _ = run(history, commits, tmp_path / "hm")
    want = ["path", "commit", "author_name", "author_email", "author_time", "count", "at_tag"]
    for units in (th.write_commit_units(history, commits, tmp_path / "c.parquet", memory_limit="1GB"),
                  th.write_lineage_units(tmp_path / "hm" / "lineages" / "part-*.parquet", commits,
                                         tmp_path / "l.parquet", memory_limit="1GB")):
        assert list(units_of(units)[0]) == want
