from datetime import datetime, timedelta

import duckdb
import pytest

from kota.adapters.subsystem import TopDirAdapter
from kota.datewindow import ALL as WHOLE, DateWindow, date_window
from kota.sources.token_history import COMMIT_ATTRIBUTION, LINEAGE_ATTRIBUTION
from kota.stages.measure import ALL, measure

from tests.test_measure import FakeAffiliation, FakeIdentity, NetOnly, read, write_units

START = datetime(2020, 1, 1)
END = datetime(2022, 1, 1)
SECOND = timedelta(seconds=1)

UNITS = [
    ("net/core/a.c", "c1", "Alice Example", "alice@corp.test", START - SECOND, 7),
    ("net/core/a.c", "c2", "Alice Example", "alice@corp.test", START, 11),
    ("net/core/a.c", "c3", "Bob Sample", "bob@free.test", START + SECOND, 13),
    ("net/core/b.c", "c4", "Carol Person", "carol@other.test", datetime(2021, 6, 1), 17),
    ("net/core/b.c", "c5", "Bob Sample", "bob@free.test", END, 19),
    ("drivers/x/c.c", "c6", "Dan Nobody", "dan@nowhere.test", END + SECOND, 23),
    ("drivers/x/c.c", "c7", "Carol Person", "carol@other.test", None, 29),
]
INSIDE = {"c3", "c4", "c5"}


def test_all_is_the_whole_history():
    assert date_window(WHOLE) is None


def test_window_parses_dates_and_times():
    w = date_window("2020-01-01..2022-01-01T12:30:00")
    assert w == DateWindow("2020-01-01..2022-01-01T12:30:00", START, datetime(2022, 1, 1, 12, 30))
    assert date_window("..2022-01-01") == DateWindow("..2022-01-01", None, END)
    assert date_window("2020-01-01..") == DateWindow("2020-01-01..", START, None)


@pytest.mark.parametrize("text", ["", "..", "2020-01-01", "2020-01-01...2022-01-01", "2020-1-1..2022-01-01",
                                  "2020-01-01..2022-01-01 00:00:00", "2022-01-01..2020-01-01",
                                  "2020-01-01..2020-01-01", "2020-01-01T00:00:00..2020-01-01", "x..y"])
def test_bad_or_empty_windows_are_refused(text):
    with pytest.raises(ValueError):
        date_window(text)


def test_start_is_out_and_end_is_in():
    w = date_window("2020-01-01..2022-01-01")
    assert not w.contains(START)
    assert w.contains(START + SECOND)
    assert w.contains(END)
    assert not w.contains(END + SECOND)
    assert not w.contains(START - SECOND)
    assert not w.contains(None)


def test_an_empty_side_is_open():
    before, after = date_window("..2022-01-01"), date_window("2020-01-01..")
    assert before.contains(datetime(1970, 1, 1)) and before.contains(END) and not before.contains(END + SECOND)
    assert after.contains(datetime(2085, 1, 1)) and after.contains(START + SECOND) and not after.contains(START)
    assert not before.contains(None) and not after.contains(None)


@pytest.mark.parametrize("text", ["2020-01-01..2022-01-01", "..2022-01-01", "2020-01-01..",
                                  "2020-01-01T00:00:01..2022-01-01"])
def test_sql_predicate_equals_contains(text):
    w = date_window(text)
    times = [None, datetime(1970, 1, 1), START - SECOND, START, START + SECOND, END - SECOND, END,
             END + SECOND, datetime(2085, 1, 1)]
    con = duckdb.connect()
    con.execute("CREATE TABLE t (i INTEGER, author_time TIMESTAMP)")
    con.executemany("INSERT INTO t VALUES (?, ?)", list(enumerate(times)))
    got = {r[0] for r in con.execute(f"SELECT i FROM t WHERE {w.sql()}").fetchall()}
    con.close()
    assert got == {i for i, t in enumerate(times) if w.contains(t)}


def _measure(tmp_path, name, rows=UNITS, attribution=COMMIT_ATTRIBUTION, **kw):
    units = write_units(tmp_path / f"{name}.parquet", rows)
    return measure(units, release="v0.1", attribution=attribution, subsystems=[NetOnly(), TopDirAdapter(1)],
                   identity=FakeIdentity(), affiliation=FakeAffiliation(), out_dir=tmp_path / name,
                   memory_limit="256MB", **kw)


def _strip(rows, drop=("date_window",)):
    return sorted((tuple(sorted((k, v) for k, v in r.items() if k not in drop)) for r in rows), key=repr)


def test_window_counts_only_the_units_inside(tmp_path):
    out = _measure(tmp_path, "w", date_window=date_window("2020-01-01..2022-01-01"))
    holders, metrics, files = read(out["holders"]), read(out["metrics"]), read(out["files"])
    assert list(metrics[0])[:6] == ["release", "attribution", "identity", "affiliation", "tie_break", "date_window"]
    assert {r["date_window"] for rows in (holders, metrics, files) for r in rows} == {"2020-01-01..2022-01-01"}
    kernel = sum(r["units"] for r in holders if r["subsystem"] == ALL and r["layer"] == "person"
                 and r["subsystem_rule"] == "net-only")
    assert kernel == 13 + 17 + 19
    assert sum(r["commits"] for r in files if r["subsystem_rule"] == "net-only") == len(INSIDE)
    assert {r["path"] for r in files} == {"net/core/a.c", "net/core/b.c"}


def test_window_equals_the_measure_of_the_units_inside(tmp_path):
    w = date_window("2020-01-01..2022-01-01")
    win = _measure(tmp_path, "w", date_window=w)
    pre = _measure(tmp_path, "pre", rows=[u for u in UNITS if w.contains(u[4])])
    for t in ("holders", "metrics", "files"):
        assert _strip(read(win[t])) == _strip(read(pre[t]))


def test_adjacent_windows_count_an_edge_unit_once(tmp_path):
    rows = UNITS[:6]
    a = _measure(tmp_path, "a", rows=rows, date_window=date_window("..2020-01-01"))
    b = _measure(tmp_path, "b", rows=rows, date_window=date_window("2020-01-01.."))

    def units(out):
        return {(r["subsystem_rule"], r["subsystem"], r["layer"], r["holder"]): r["units"]
                for r in read(out["holders"])}

    whole = units(_measure(tmp_path, "whole", rows=rows))
    ua, ub = units(a), units(b)
    assert {k: ua.get(k, 0) + ub.get(k, 0) for k in whole} == whole
    assert set(ua) | set(ub) == set(whole)


def test_whole_history_keeps_every_unit_and_has_no_column(tmp_path):
    out = _measure(tmp_path, "whole")
    holders = read(out["holders"])
    assert "date_window" not in holders[0]
    assert sum(r["units"] for r in holders if r["subsystem"] == ALL and r["layer"] == "person"
               and r["subsystem_rule"] == "net-only") == sum(u[5] for u in UNITS)


def test_null_author_time_is_in_no_named_window(tmp_path):
    out = _measure(tmp_path, "open", date_window=date_window("..2030-01-01"))
    paths = {r["path"]: r for r in read(out["files"]) if r["subsystem_rule"] == "top-dir-1"}
    assert paths["drivers/x/c.c"]["units"] == 23


def test_window_with_no_activity(tmp_path):
    out = _measure(tmp_path, "empty", date_window=date_window("2030-01-01..2031-01-01"))
    holders, metrics, files = read(out["holders"]), read(out["metrics"]), read(out["files"])
    assert holders == [] and files == []
    assert {(r["subsystem"], r["layer"]) for r in metrics} == {(ALL, "person"), (ALL, "firm")}
    assert all(r["units_all"] == 0 and r["holders_kept"] == 0 and r["truck_factor"] == 0 for r in metrics)


@pytest.mark.parametrize("attribution", [LINEAGE_ATTRIBUTION, COMMIT_ATTRIBUTION])
def test_history_attributions_take_a_window(tmp_path, attribution):
    out = _measure(tmp_path, attribution, attribution=attribution, date_window=date_window("2020-01-01.."))
    assert {r["date_window"] for r in read(out["metrics"])} == {"2020-01-01.."}


@pytest.mark.parametrize("attribution", ["cregit-tokens", "git-blame-lines-c100", "test-tokens"])
def test_surviving_code_values_get_no_window(tmp_path, attribution):
    with pytest.raises(ValueError, match="history attributions only"):
        _measure(tmp_path, "x", attribution=attribution, date_window=date_window("2020-01-01.."))
