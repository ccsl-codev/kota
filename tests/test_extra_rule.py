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
