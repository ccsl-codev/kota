"""The extra-rule stage merges its parts into tables/extra/ and keeps other rules' rows."""

from __future__ import annotations

import duckdb

from kota.stages import extra_rule


def _part(root, rule, attr, aff, n):
    d = root / "measure-extra" / rule / attr / "cregit-unify" / aff
    d.mkdir(parents=True)
    for t in extra_rule.TABLES:
        with duckdb.connect() as con:
            con.execute(f"COPY (SELECT '{rule}' AS subsystem_rule, '{attr}' AS attribution, '{aff}' AS affiliation, "
                        f"range AS units FROM range({n})) TO '{d / (t + '.parquet')}' (FORMAT parquet)")


def test_merge_unions_every_part(tmp_path):
    _part(tmp_path, "adaptive-dir-50k-2m", "cregit-tokens", "orgdb-4.9", 3)
    _part(tmp_path, "adaptive-dir-50k-2m", "cregit-tokens", "orgdb-4.9-parent", 2)
    _part(tmp_path, "adaptive-dir-25k-1m", "git-blame-lines-plain", "orgdb-4.9", 4)
    counts = extra_rule.merge(tmp_path, "adaptive-dir-50k-2m", "256MB")
    assert counts == {"holders": 9, "metrics": 9, "files": 9}
    with duckdb.connect() as con:
        rules = con.execute(f"SELECT subsystem_rule, count(*) FROM '{tmp_path / 'tables' / 'extra' / 'metrics.parquet'}' "
                            "GROUP BY 1 ORDER BY 1").fetchall()
    assert rules == [("adaptive-dir-25k-1m", 4), ("adaptive-dir-50k-2m", 5)]
    assert not list((tmp_path / "tables" / "extra").glob(".*.tmp"))


def test_merge_names_the_unit_filter(tmp_path):
    _part(tmp_path, "adaptive-dir-50k-2m", "cregit-tokens", "orgdb-4.9", 2)
    extra_rule.merge(tmp_path, "adaptive-dir-50k-2m", "256MB")
    out = tmp_path / "tables" / "extra" / "metrics.parquet"
    with duckdb.connect() as con:
        assert con.execute(f"SELECT DISTINCT unit_filter FROM '{out}'").fetchall() == [("all",)]
    d = tmp_path / "measure-extra" / "unit-filter-code" / "cregit-tokens" / "cregit-unify" / "orgdb-4.9"
    d.mkdir(parents=True)
    for t in extra_rule.TABLES:
        with duckdb.connect() as con:
            con.execute(f"COPY (SELECT 'maintainers-section' AS subsystem_rule, 'code' AS unit_filter, range AS units "
                        f"FROM range(3)) TO '{d / (t + '.parquet')}' (FORMAT parquet)")
    extra_rule.merge(tmp_path, "unit-filter-code", "256MB")
    with duckdb.connect() as con:
        got = con.execute(f"SELECT subsystem_rule, unit_filter, count(*) FROM '{out}' GROUP BY ALL ORDER BY ALL").fetchall()
    assert got == [("adaptive-dir-50k-2m", "all", 2), ("maintainers-section", "code", 3)]


def test_merge_names_the_date_window(tmp_path):
    _part(tmp_path, "adaptive-dir-50k-2m", "history-commits", "orgdb-4.9", 2)
    extra_rule.merge(tmp_path, "adaptive-dir-50k-2m", "256MB")
    out = tmp_path / "tables" / "extra" / "metrics.parquet"
    with duckdb.connect() as con:
        assert "date_window" not in [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM '{out}'").fetchall()]
    for name, uf in (("date-window-2020-01-01..", "all"), ("date-window-2020-01-01..-code", "code")):
        d = tmp_path / "measure-extra" / name / "history-commits" / "cregit-unify" / "orgdb-4.9"
        d.mkdir(parents=True)
        for t in extra_rule.TABLES:
            with duckdb.connect() as con:
                con.execute(f"COPY (SELECT 'maintainers-section' AS subsystem_rule, '{uf}' AS unit_filter, "
                            f"'2020-01-01..' AS date_window, range AS units FROM range(3)) "
                            f"TO '{d / (t + '.parquet')}' (FORMAT parquet)")
    extra_rule.merge(tmp_path, "date-window-2020-01-01..", "256MB")
    with duckdb.connect() as con:
        got = con.execute(f"SELECT subsystem_rule, unit_filter, date_window, count(*) FROM '{out}' "
                          "GROUP BY ALL ORDER BY ALL").fetchall()
    assert got == [("adaptive-dir-50k-2m", "all", "all", 2), ("maintainers-section", "all", "2020-01-01..", 3),
                   ("maintainers-section", "code", "2020-01-01..", 3)]
