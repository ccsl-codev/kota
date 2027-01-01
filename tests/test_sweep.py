import importlib.util
from pathlib import Path

import duckdb
import pytest

SWEEP_PY = Path(__file__).resolve().parents[1] / "scripts" / "sweep.py"


def _sweep():
    spec = importlib.util.spec_from_file_location("kota_sweep", SWEEP_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path, rows):
    con = duckdb.connect()
    con.execute("CREATE TABLE t (subsystem VARCHAR, expert_rule VARCHAR, tau DOUBLE, truck_factor BIGINT)")
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", rows)
    con.execute(f"COPY t TO '{path}' (FORMAT parquet)")


def test_fallback_is_on_up_to_tau_020_and_off_above():
    sweep = _sweep()
    assert sweep.expert_rules(sweep.SWEEP) == [
        ("share", 0.05, True), ("share", 0.10, True), ("share", 0.20, True),
        ("share", 0.50, False), ("share", 0.75, False), ("doa-avelino-2016", None, None)]
    with pytest.raises(ValueError):
        sweep.expert_rules({"expert_settings": [("share", 0.5, None)]})


def test_replace_rows_keeps_the_other_taus_and_adds_fallback(tmp_path):
    sweep = _sweep()
    rules = sweep.expert_rules(sweep.SWEEP)
    old_rows = [("(all)", "share", t, 9) for t in (0.05, 0.1, 0.2, 0.5, 0.75)] + [("(all)", "doa-avelino-2016", None, 3)]
    _write(tmp_path / "old.parquet", old_rows)
    con = duckdb.connect()
    con.execute("CREATE TABLE n (subsystem VARCHAR, expert_rule VARCHAR, tau DOUBLE, fallback BOOLEAN, "
                "truck_factor BIGINT)")
    con.executemany("INSERT INTO n VALUES (?, ?, ?, ?, ?)", [("(all)", "share", 0.5, False, 1),
                                                             ("(all)", "share", 0.75, False, 1)])
    con.execute(f"COPY n TO '{tmp_path / 'new.parquet'}' (FORMAT parquet)")
    out = tmp_path / "metrics.parquet"
    sweep.replace_rows(tmp_path / "old.parquet", tmp_path / "new.parquet", out, rules, {0.5, 0.75}, "256MB")
    rel = duckdb.sql(f"SELECT * FROM read_parquet('{out}') ORDER BY expert_rule, tau")
    assert rel.columns == ["subsystem", "expert_rule", "tau", "fallback", "truck_factor"]
    assert [r[1:] for r in rel.fetchall()] == [
        ("doa-avelino-2016", None, None, 3), ("share", 0.05, True, 9), ("share", 0.1, True, 9),
        ("share", 0.2, True, 9), ("share", 0.5, False, 1), ("share", 0.75, False, 1)]
    _write(tmp_path / "short.parquet", old_rows[:2])
    with pytest.raises(SystemExit):
        sweep.replace_rows(tmp_path / "short.parquet", tmp_path / "new.parquet", tmp_path / "x.parquet",
                           rules, {0.5, 0.75}, "256MB")


@pytest.mark.parametrize("attribution", ["history-token-lineages", "history-commits"])
def test_sweep_refuses_the_history_attributions(attribution):
    with pytest.raises(SystemExit, match=f"{attribution}: the sweep does not apply"):
        _sweep().main(["v7.3", "--attribution", attribution])
