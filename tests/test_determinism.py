"""Determinism: the same tables give the same bytes twice."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from test_measure import FakeAffiliation, FakeIdentity, NetOnly, write_units
from test_site import decode, make_run

from kota.adapters.subsystem import TopDirAdapter
from kota.site import build as site
from kota.stages.measure import measure

EPOCH = "946684800"
REPO = Path(__file__).resolve().parents[1]
BUILD = ("import sys; from pathlib import Path; from kota.site import build as s; "
         "s.build(['vt'], Path(sys.argv[2]), [Path(sys.argv[1])], mirror=None)")


def _bundle_free(html: str) -> str:
    return re.sub(r'(id="kota-bundle">)[^<]+<', r"\1<", html)


def test_site_build_gives_the_same_bytes_twice(tmp_path, monkeypatch):
    make_run(tmp_path / "runs")
    monkeypatch.setenv("KOTA_SOURCE_DATE_EPOCH", EPOCH)
    pages = []
    for name in ("a", "b"):
        out = tmp_path / name / "x.html"
        site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
        pages.append(out.read_bytes())
    assert pages[0] == pages[1]
    assert decode(pages[0].decode())["built"] == "2000-01-01T00:00:00Z"


def test_without_kota_source_date_epoch_only_the_build_time_differs(tmp_path, monkeypatch):
    make_run(tmp_path / "runs")
    monkeypatch.delenv("KOTA_SOURCE_DATE_EPOCH", raising=False)
    pages = []
    for name in ("a", "b"):
        out = tmp_path / name / "x.html"
        site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
        pages.append(out.read_text())
    a, b = (decode(p) for p in pages)
    a.pop("built"), b.pop("built")
    assert a == b
    assert _bundle_free(pages[0]) == _bundle_free(pages[1])


def _built(tmp_path: Path) -> datetime:
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    return datetime.strptime(decode(out.read_text())["built"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)


def test_source_date_epoch_alone_does_not_fix_the_build_time(tmp_path, monkeypatch):
    make_run(tmp_path / "runs")
    monkeypatch.delenv("KOTA_SOURCE_DATE_EPOCH", raising=False)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "315532800")
    before = datetime.now(timezone.utc).replace(microsecond=0)
    built = _built(tmp_path)
    assert before <= built <= datetime.now(timezone.utc)


def test_kota_source_date_epoch_fixes_the_build_time(tmp_path, monkeypatch):
    make_run(tmp_path / "runs")
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "315532800")
    monkeypatch.setenv("KOTA_SOURCE_DATE_EPOCH", EPOCH)
    assert _built(tmp_path) == datetime(2000, 1, 1, tzinfo=timezone.utc)


def test_measure_tables_give_the_same_bytes_twice(tmp_path):
    units = write_units(tmp_path / "units.parquet")
    digests = []
    for name in ("a", "b"):
        out = measure(units, release="v0.1", attribution="test-tokens",
                      subsystems=[NetOnly(), TopDirAdapter(1)], identity=FakeIdentity(),
                      affiliation=FakeAffiliation(), out_dir=tmp_path / name, memory_limit="256MB",
                      files=True)
        digests.append({k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in out.items()})
    assert set(digests[0]) == {"holders", "metrics", "files"}
    assert digests[0] == digests[1]


def _reverse_rows(run: Path) -> None:
    with duckdb.connect() as con:
        for p in sorted(run.rglob("*.parquet")):
            tmp = p.with_suffix(".rev")
            con.execute(f"COPY (SELECT * EXCLUDE (file_row_number) FROM read_parquet('{p}', "
                        f"file_row_number = true) ORDER BY file_row_number DESC) TO '{tmp}' (FORMAT parquet)")
            tmp.replace(p)


def _disagreeing_org_columns(p: Path) -> None:
    tmp = p.with_suffix(".tmp")
    with duckdb.connect() as con:
        con.execute(f"""COPY (SELECT * REPLACE (
            CASE org_id WHEN 'acme' THEN 30 WHEN 'globex' THEN 10 ELSE 20 END AS tokens,
            CASE org_id WHEN 'acme' THEN 2 WHEN 'globex' THEN 3 ELSE 1 END AS rank,
            CASE org_id WHEN 'acme' THEN 3 WHEN 'globex' THEN 1 ELSE 2 END AS firm_tf_order)
            FROM read_parquet('{p}')) TO '{tmp}' (FORMAT parquet)""")
    tmp.replace(p)


def _build_in_process(root: Path, out: Path, seed: str) -> bytes:
    env = {**os.environ, "PYTHONHASHSEED": seed, "KOTA_SOURCE_DATE_EPOCH": EPOCH}
    subprocess.run([sys.executable, "-c", BUILD, str(root), str(out)], cwd=REPO, env=env, check=True)
    return out.read_bytes()


def test_site_build_does_not_depend_on_hash_seed_or_row_order(tmp_path):
    """Two sections of one list have the same units (a tie), the columns of ``org_summary``
    sort the firms in different orders, and every table has rows in a given order. Builds in new processes with other hash seeds, and from the same tables with
    the rows in reverse order, must give the same bytes."""
    run = make_run(tmp_path / "runs")
    _disagreeing_org_columns(run / "orgs" / "orgdb-4.9" / "org_summary.parquet")
    shutil.copytree(tmp_path / "runs", tmp_path / "rev")
    _reverse_rows(tmp_path / "rev" / "vt")
    pages = {(root, seed): _build_in_process(tmp_path / root, tmp_path / f"{root}-{seed}.html", seed)
             for root in ("runs", "rev") for seed in ("1", "2", "3", "4", "5")}
    first = pages[("runs", "1")]
    assert decode(first.decode())["releases"][0]["community_map"]["netdev@x"] == [
        ["NET CORE", 100], ["NET DRIVERS", 100]]
    assert all(p == first for p in pages.values()), [k for k, p in pages.items() if p != first]
