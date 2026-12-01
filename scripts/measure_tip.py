"""Measure the ICSME tip dataset (commit 2f0c1cf7) for exploratory analysis.

Each identity+affiliation runs in its own child process, one at a time, after MemAvailable
reaches 4 GB. A child measures every subsystem rule and writes holders, metrics and files to
``runs/tip-2f0c1cf7/<identity>+<affiliation>/`` and its cost row to ``runs/tip-2f0c1cf7/cost/``.
The dataset and the repository are only read. No name or e-mail is printed or written.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import duckdb

from kota import cost, orgdb
from kota.adapters.affiliation import OrgDBAffiliation
from kota.adapters.identity import CregitUnify
from kota.adapters.subsystem import make_subsystem_adapter
from kota.sources import ctp_dataset
from kota.sources.ctp_dataset import DatasetFirm, DatasetPerson
from kota.stages.measure import ALL, measure

HOME = Path.home()
CORPUS = HOME / "Projects/cregit-workspace/corpus-files/torvalds__linux"
DATASET = CORPUS / "torvalds__linux-dataset.parquet"
REPO = CORPUS / "torvalds__linux-original"
REV = "2f0c1cf7"
OUT = Path(__file__).resolve().parents[1] / "runs" / f"tip-{REV}"
RULES = ("maintainers-list", "maintainers-section", "top-dir-2", "pilone-meirelles-2026")
LABELS = ("dataset-person+dataset-firm", "cregit-unify+orgdb-4.9", "cregit-unify+orgdb-4.9-parent")
MIN_AVAILABLE_KB = 4 * 1024 * 1024


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, check=True,
                          encoding="utf-8", errors="replace").stdout


def mem_available_kb() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1])
    raise RuntimeError("no MemAvailable in /proc/meminfo")


def history_pairs(rev: str) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for line in git("log", "--no-mailmap", "--format=%an%x00%ae%x00%cn%x00%ce", rev).splitlines():
        an, ae, cn, ce = (line.split("\0") + ["", "", "", ""])[:4]
        pairs.add((an, ae))
        pairs.add((cn, ce))
    return pairs


def adapters(label: str, con):
    if label == LABELS[0]:
        return DatasetPerson.from_dataset(DATASET, con), DatasetFirm.from_dataset(DATASET, con)
    unify = CregitUnify(history_pairs(REV) | set(ctp_dataset.identity_pairs(DATASET, con)))
    return unify, OrgDBAffiliation(orgdb.load(), follow_parents=label.endswith("-parent"))


def headline(metrics: Path) -> dict[str, dict]:
    with duckdb.connect() as con:
        rel = con.sql(f"SELECT * FROM read_parquet('{metrics}') WHERE subsystem = '{ALL}'")
        cols = rel.columns
        rows = [dict(zip(cols, r)) for r in rel.fetchall()]
    out: dict[str, dict] = {}
    for r in rows:
        v = out.setdefault(r["subsystem_rule"], {})
        if r["layer"] == "person":
            v.update(person_tf=r["truck_factor"], pony_factor=r["pony_factor"])
        else:
            lr = r.get("log2_ratio", r.get("gdi"))
            v.update(firm_tf=r["truck_factor"], elephant_factor=r["elephant_factor"],
                     firm_coverage=round(r["coverage"], 4), log2_ratio=lr and round(lr, 3))
    return out


def child(label: str, memory_limit: str) -> None:
    out = OUT / label
    out.mkdir(parents=True, exist_ok=True)
    files = git("ls-tree", "-r", "--name-only", REV).splitlines()
    text = git("show", f"{REV}:MAINTAINERS")
    rules = [make_subsystem_adapter(r, text=text, files=files) if r.startswith("maintainers-")
             else make_subsystem_adapter(r) for r in RULES]
    tmp = out / ".duckdb-tmp"
    con = duckdb.connect()
    con.execute(f"SET memory_limit='{memory_limit}'")
    con.execute(f"SET temp_directory='{tmp}'")
    settings = {"memory_limit": memory_limit, "tie_break": "units", "rules": list(RULES)}
    with cost.measure(OUT / "cost", REV, f"measure.{label}", settings, out_dir=out) as row:
        t = time.perf_counter()
        ident, aff = adapters(label, con)
        seconds_adapters = time.perf_counter() - t
        paths = measure(ctp_dataset.units(DATASET, con), release=REV, attribution="cregit-tokens",
                        subsystems=rules, identity=ident, affiliation=aff, out_dir=out,
                        memory_limit=memory_limit, con=con, files=True)
    con.close()
    with duckdb.connect() as db:
        rows = {t: db.execute(f"SELECT count(*) FROM read_parquet('{p}')").fetchone()[0]
                for t, p in paths.items()}
    print(json.dumps({"label": label, "rows": rows, "seconds_adapters": round(seconds_adapters, 1),
                      "wall_s": round(row["wall_s"], 1), "private_mb": round(row["private_mb"]),
                      "headline": headline(paths["metrics"])}), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--memory-limit", default="1.5GB")
    ap.add_argument("--only", choices=LABELS)
    a = ap.parse_args()
    if a.only:
        child(a.only, a.memory_limit)
        return
    for label in LABELS:
        while (kb := mem_available_kb()) < MIN_AVAILABLE_KB:
            print(f"MemAvailable {kb // 1024} MB < 4096 MB; waiting 300 s", flush=True)
            time.sleep(300)
        subprocess.run([sys.executable, __file__, "--only", label, "--memory-limit", a.memory_limit],
                       check=True)


if __name__ == "__main__":
    main()
