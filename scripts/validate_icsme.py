"""Validate the measure stage against the ICSME page (kernel 2f0c1cf7, git blame -C100).

Runs the measure stage on the ICSME tip dataset with the maintainers-list rule, for
(a) dataset-person + dataset-firm, compared community by community with
``icsme-2027/linux-rq/data/rq1_c100-full.json``, and (b) cregit-unify + orgdb-4.9 and
cregit-unify + orgdb-4.9-parent, compared with (a). The dataset and the kernel clone are
only read; the units stay in DuckDB and are never written. Prints mailing lists, counts and
organization ids only.

Usage: validate_icsme.py [--out runs/icsme-2f0c1cf7] [--memory-limit 2GB] [--only a,b1,b2]
"""

from __future__ import annotations

import argparse
import json
import resource
import statistics
import subprocess
import time
from pathlib import Path

import duckdb

from kota import orgdb
from kota.adapters.affiliation import OrgDBAffiliation
from kota.adapters.identity import CregitUnify
from kota.adapters.subsystem import make_subsystem_adapter
from kota.metrics.core import truck_factor
from kota.sources import ctp_dataset
from kota.sources.ctp_dataset import DatasetFirm, DatasetPerson
from kota.stages.measure import ALL, measure

HOME = Path.home()
CORPUS = HOME / "Projects/cregit-workspace/corpus-files/torvalds__linux"
DATASET = CORPUS / "torvalds__linux-dataset.parquet"
REPO = CORPUS / "torvalds__linux-original"
ICSME = (HOME / "Projects/ellians-master/2027.1-knowledge-concentration-mapping-and-maintainance"
         / "icsme-2027/linux-rq/data/rq1_c100-full.json")
OUT = Path(__file__).resolve().parents[1] / "runs" / "icsme-2f0c1cf7"
REV = "2f0c1cf7"
RULE = "maintainers-list"
FOCUS = ("netdev@vger.kernel.org", "linux-iio@vger.kernel.org", "amd-gfx@lists.freedesktop.org")
COMPARED = ("tokens", "files", "person_file_tf", "firm_file_tf", "corp_pct", "firm_effective")


def peak_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True,
                          check=True).stdout


def icsme_view(metrics_path: Path) -> dict[str, dict]:
    """Per subsystem of the rule: the ICSME rq1 fields, from the KOTA metrics table."""
    con = duckdb.connect()
    rel = con.sql(f"SELECT * FROM read_parquet('{metrics_path}') WHERE subsystem_rule = '{RULE}'")
    cols = rel.columns
    rows = [dict(zip(cols, r)) for r in rel.fetchall()]
    con.close()
    out: dict[str, dict] = {}
    for r in rows:
        v = out.setdefault(r["subsystem"], {})
        if r["layer"] == "person":
            v.update(tokens=r["units_all"], files=r["files"], person_file_tf=r["truck_factor"],
                     person_ef=r["elephant_factor"])
        else:
            v.update(firm_file_tf=r["truck_factor"], corp_pct=round(100 * r["coverage"], 1),
                     firm_effective=round(r["effective_holders"], 2), firm_ef=r["elephant_factor"],
                     firm_files=r["files"])
    return out


def compare(ours: dict[str, dict], ref: dict[str, dict]) -> dict:
    common = sorted(set(ours) & set(ref))
    diffs = {k: [c for c in common if ours[c].get(k) != ref[c].get(k)] for k in COMPARED}
    return {
        "n_ours": len(ours), "n_ref": len(ref), "n_common": len(common),
        "only_ours": sorted(set(ours) - set(ref)), "only_ref": sorted(set(ref) - set(ours)),
        "mismatches": {k: len(v) for k, v in diffs.items()},
        "mismatch_detail": {k: {c: [ours[c].get(k), ref[c].get(k)] for c in v[:15]}
                            for k, v in diffs.items() if v},
    }


def shift(new: dict[str, dict], base: dict[str, dict], key: str) -> dict:
    common = [c for c in base if c != ALL and c in new]
    d = [new[c][key] - base[c][key] for c in common]
    return {"changed": sum(1 for x in d if x), "up": sum(1 for x in d if x > 0),
            "down": sum(1 for x in d if x < 0), "median_delta": statistics.median(d) if d else 0}


def below(view: dict[str, dict]) -> dict:
    c = [v for k, v in view.items() if k != ALL]
    return {"firm_lt_person": sum(1 for v in c if v["firm_file_tf"] < v["person_file_tf"]),
            "firm_eq_person": sum(1 for v in c if v["firm_file_tf"] == v["person_file_tf"]),
            "firm_gt_person": sum(1 for v in c if v["firm_file_tf"] > v["person_file_tf"]),
            "firm_tf_0": sum(1 for v in c if v["firm_file_tf"] == 0),
            "median_corp_pct": statistics.median(v["corp_pct"] for v in c)}


def row(view: dict[str, dict], unit: str) -> dict:
    keys = ("tokens", "files", "person_file_tf", "firm_file_tf", "corp_pct", "firm_effective",
            "person_ef", "firm_ef")
    return {k: view.get(unit, {}).get(k) for k in keys}


def raw_id_check(con, rule, communities: list[str], ref_view: dict[str, dict]) -> dict:
    """person-TF on the raw dataset person ids, in memory only: do pseudonym tie breaks explain
    the person-TF differences? Returns counts only."""
    fh: dict[str, dict[str, int]] = {}
    cur = con.execute(f"""
        SELECT file_path, coalesce(personid, lower(author_email)), count(*)::BIGINT
        FROM read_parquet('{DATASET}') WHERE {ctp_dataset.content_filter()} GROUP BY 1, 2""")
    while batch := cur.fetchmany(200_000):
        for f, h, n in batch:
            fh.setdefault(f, {})[h] = n
    want = set(communities)
    files: dict[str, list[str]] = {c: [] for c in communities}
    for f in fh:
        for s in rule.subsystems(f):
            if s in want:
                files[s].append(f)
    got = {c: truck_factor({f: fh[f] for f in files[c]})[0] for c in communities}
    del fh
    return {"checked": len(communities),
            "raw_ids_match_icsme": sum(1 for c in communities if got[c] == ref_view[c]["person_file_tf"])}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--memory-limit", default="2GB")
    ap.add_argument("--only", default="a,b1,b2")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    files = git("ls-tree", "-r", "--name-only", REV).splitlines()
    rule = make_subsystem_adapter(RULE, text=git("show", f"{REV}:MAINTAINERS"), files=files)
    ref = json.load(open(ICSME))
    ref_view = dict(ref["units"])
    ref_view[ALL] = ref["kernel"]

    con = duckdb.connect()
    con.execute(f"SET memory_limit='{a.memory_limit}'")
    con.execute(f"SET temp_directory='{a.out / '.duckdb-tmp'}'")

    def combos():
        if "a" in a.only.split(","):
            yield "a", "dataset-person+dataset-firm", lambda: (
                DatasetPerson.from_dataset(DATASET, con), DatasetFirm.from_dataset(DATASET, con))
        need_b = {"b1", "b2"} & set(a.only.split(","))
        if need_b:
            db = orgdb.load()
            unify = []

            def identity():
                if not unify:
                    unify.append(CregitUnify(ctp_dataset.identity_pairs(DATASET, con)))
                return unify[0]
            if "b1" in need_b:
                yield "b1", "cregit-unify+orgdb-4.9", lambda: (identity(), OrgDBAffiliation(db))
            if "b2" in need_b:
                yield "b2", "cregit-unify+orgdb-4.9-parent", lambda: (
                    identity(), OrgDBAffiliation(db, follow_parents=True))

    report: dict = {"rev": REV, "rule": RULE, "memory_limit": a.memory_limit, "runs": {}}
    views: dict[str, dict] = {}
    for key, label, build in combos():
        t = time.time()
        ident, aff = build()
        t_adapters = time.time() - t
        out = measure(ctp_dataset.units(DATASET, con), release=REV, attribution="cregit-tokens",
                      subsystems=[rule], identity=ident, affiliation=aff,
                      out_dir=a.out / label, memory_limit=a.memory_limit, con=con)
        views[key] = icsme_view(out["metrics"])
        report["runs"][key] = {
            "label": label, "seconds_adapters": round(t_adapters, 1),
            "seconds": round(time.time() - t, 1), "peak_rss_mb": round(peak_mb()),
            "kernel": row(views[key], ALL), "focus": {u: row(views[key], u) for u in FOCUS},
            "communities": below(views[key]),
        }
        print(json.dumps({key: report["runs"][key]}, indent=1), flush=True)

    if "a" in views:
        report["icsme"] = {"kernel": row(ref_view, ALL), "focus": {u: row(ref_view, u) for u in FOCUS},
                           "communities": below(ref_view)}
        report["a_vs_icsme"] = compare(views["a"], ref_view)
        off = [c for c in sorted(set(views["a"]) & set(ref_view)) if c != ALL
               and views["a"][c]["person_file_tf"] != ref_view[c]["person_file_tf"]]
        if off:
            report["a_vs_icsme"]["person_tf_raw_id_check"] = raw_id_check(con, rule, off, ref_view)
        print(json.dumps({"icsme": report["icsme"], "a_vs_icsme": report["a_vs_icsme"]}, indent=1))
    for key in ("b1", "b2"):
        if key in views and "a" in views:
            report[f"{key}_vs_a"] = {k: shift(views[key], views["a"], k)
                                     for k in ("person_file_tf", "firm_file_tf", "corp_pct")}
            print(json.dumps({f"{key}_vs_a": report[f"{key}_vs_a"]}, indent=1))
    report["seconds_total"] = round(time.time() - t0, 1)
    report["peak_rss_mb"] = round(peak_mb())
    (a.out / "validation.json").write_text(json.dumps(report, indent=1))
    print(f"total {report['seconds_total']} s, peak RSS {report['peak_rss_mb']} MB")
    con.close()


if __name__ == "__main__":
    main()
