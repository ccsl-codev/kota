import json
import subprocess
import sys

import pytest

import os

from kota.cost import descendants, measure, read_cost, tree_bytes, tree_private_mb

CHILD = (
    "import time\n"
    "block = bytearray(64 * 1024 * 1024)\n"
    "for i in range(0, len(block), 4096): block[i] = 1\n"
    "end = time.process_time() + 0.2\n"
    "while time.process_time() < end: pass\n"
)


def test_measure_writes_one_cost_row(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "old.bin").write_bytes(b"x" * 1000)
    cost = tmp_path / "cost"
    settings = {"adapter": "git-blame-lines-c100", "jobs": 4}
    with measure(cost, "v6.18", "lines", settings, out_dir=out) as row:
        subprocess.run([sys.executable, "-c", CHILD], check=True)
        (out / "new.bin").write_bytes(b"x" * (2 * 1024 * 1024))
    assert row["wall_s"] >= 0.2
    assert row["cpu_s"] >= 0.2
    assert row["peak_rss_mb"] >= 64
    assert row["disk_mb"] == pytest.approx(2.0)
    rows = read_cost(cost)
    assert len(rows) == 1
    stored = rows[0]
    assert set(stored) == {"release", "step", "settings", "wall_s", "cpu_s", "peak_rss_mb",
                           "private_mb", "disk_mb"}
    assert stored["private_mb"] == pytest.approx(row["private_mb"])
    assert (stored["release"], stored["step"]) == ("v6.18", "lines")
    assert json.loads(stored["settings"]) == settings
    assert stored["wall_s"] == pytest.approx(row["wall_s"])


def test_rows_accumulate_and_failed_steps_write_none(tmp_path):
    cost = tmp_path / "cost"
    with measure(cost, "v6.18", "tokens", {}):
        pass
    with pytest.raises(RuntimeError):
        with measure(cost, "v6.18", "lines", {}):
            raise RuntimeError("boom")
    with measure(cost, "v6.17", "lines", {}):
        pass
    assert [(r["release"], r["step"]) for r in read_cost(cost)] == [("v6.17", "lines"), ("v6.18", "tokens")]


def test_tree_bytes(tmp_path):
    assert tree_bytes(None) == 0
    assert tree_bytes(tmp_path / "missing") == 0
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f").write_bytes(b"abc")
    assert tree_bytes(tmp_path) == 3


HOLD = (
    "import sys, time\n"
    "block = bytearray(160 * 1024 * 1024)\n"
    "for i in range(0, len(block), 4096): block[i] = 1\n"
    "time.sleep(1.0)\n"
)


def test_private_mb_counts_a_child_and_its_descendants(tmp_path):
    grandchild = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {HOLD!r}], check=True)"
    with measure(tmp_path / "cost", "v6.18", "lines", {}, sample_s=0.1) as row:
        subprocess.run([sys.executable, "-c", grandchild], check=True)
    assert row["private_mb"] >= 160
    assert read_cost(tmp_path / "cost")[0]["private_mb"] >= 160


def test_private_mb_leaves_out_memory_after_the_child_ends(tmp_path):
    subprocess.run([sys.executable, "-c", HOLD], check=True)
    with measure(tmp_path / "cost", "v6.18", "lines", {}, sample_s=0.1) as row:
        pass
    assert row["private_mb"] < 160


def test_tree_private_mb_of_this_process():
    assert os.getpid() in descendants(os.getpid())
    assert tree_private_mb(os.getpid()) > 0
