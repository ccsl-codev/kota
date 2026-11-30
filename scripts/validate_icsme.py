"""Validate the measure stage against the ICSME page (kernel 2f0c1cf7, git blame -C100).

Runs the measure stage on the ICSME tip dataset with the maintainers-list rule:

- (a) dataset-person + dataset-firm with the default tie break ``units``, compared community
  by community with ``icsme-2027/linux-rq/data/rq1_c100-full.json``. The parity check reruns
  both truck factors with ``tie_break="id"`` on the raw dataset person ids and firm names, in
  memory only, as the ICSME code does.
- (b) cregit-unify (author and committer pairs of the full history up to the release) with
  orgdb-4.9 and with orgdb-4.9-parent, compared with (a).

The dataset and the kernel clone are only read; names and e-mails stay in memory and are
never written. Prints mailing lists, counts and organization ids only.

Usage: validate_icsme.py [--out runs/icsme-2f0c1cf7] [--memory-limit 2GB] [--only a,b1,b2]
"""

from __future__ import annotations

import argparse
import json
import resource
import statistics
import subprocess
import time
from collections import Counter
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
ICSME_NON_ORG = frozenset({"(Unknown)", "(Independent)", "(Pre-git import)"})


def peak_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, check=True,
                          encoding="utf-8", errors="replace").stdout


def history_pairs(rev: str) -> set[tuple[str, str]]:
    """Every author and committer (name, e-mail) of the history up to ``rev``. Kept in memory."""
    pairs: set[tuple[str, str]] = set()
    for line in git("log", "--no-mailmap", "--format=%an%x00%ae%x00%cn%x00%ce", rev).splitlines():
        an, ae, cn, ce = (line.split("\0") + ["", "", "", ""])[:4]
        pairs.add((an, ae))
        pairs.add((cn, ce))
    return pairs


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
                     person_ef=r["elephant_factor"], persons=r["holders_all"])
        else:
            v.update(firm_file_tf=r["truck_factor"], corp_pct=round(100 * r["coverage"], 1),
                     firm_effective=round(r["effective_holders"], 2), firm_ef=r["elephant_factor"],
                     firms=r["holders_kept"])
    return out


def compare(ours: dict[str, dict], ref: dict[str, dict]) -> dict:
    common = sorted(set(ours) & set(ref))
    diffs = {k: [c for c in common if ours[c].get(k) != ref[c].get(k)] for k in COMPARED}
    return {
        "n_ours": len(ours), "n_ref": len(ref), "n_common": len(common),
        "only_ours": sorted(set(ours) - set(ref)), "only_ref": sorted(set(ref) - set(ours)),
        "mismatches": {k: len(v) for k, v in diffs.items()},
    }


def shift(new: dict[str, dict], base: dict[str, dict], key: str) -> dict:
    """How ``key`` moves from ``base`` to ``new`` over the communities (kernel apart)."""
    d = [new[c][key] - base[c][key] for c in base if c != ALL and c in new]
    moved = [x for x in d if x]
    return {"changed": len(moved), "up": sum(1 for x in d if x > 0),
            "down": sum(1 for x in d if x < 0),
            "abs_delta": dict(sorted(Counter(abs(x) for x in moved).items())),
            "median_delta": statistics.median(d) if d else 0,
            "kernel": [base.get(ALL, {}).get(key), new.get(ALL, {}).get(key)]}


def below(view: dict[str, dict]) -> dict:
    c = [v for k, v in view.items() if k != ALL]
    return {"firm_lt_person": sum(1 for v in c if v["firm_file_tf"] < v["person_file_tf"]),
            "firm_eq_person": sum(1 for v in c if v["firm_file_tf"] == v["person_file_tf"]),
            "firm_gt_person": sum(1 for v in c if v["firm_file_tf"] > v["person_file_tf"]),
            "firm_tf_0": sum(1 for v in c if v["firm_file_tf"] == 0),
            "median_corp_pct": statistics.median(v["corp_pct"] for v in c)}


def row(view: dict[str, dict], unit: str) -> dict:
    keys = ("tokens", "files", "persons", "firms", "person_file_tf", "firm_file_tf", "corp_pct",
            "firm_effective", "person_ef", "firm_ef")
    return {k: view.get(unit, {}).get(k) for k in keys}


def raw_id_parity(con, rule, ref_view: dict[str, dict]) -> dict:
    """Both truck factors with ``tie_break="id"`` on the raw dataset person ids and firm names,
    as the ICSME code computes them, in memory only. Returns counts only."""
    fp: dict[str, dict[str, int]] = {}
    ff: dict[str, dict[str, int]] = {}
    cur = con.execute(f"""
        SELECT file_path, coalesce(personid, lower(author_email)),
               coalesce(nullif(firm, ''), '(Unknown)'), count(*)::BIGINT
        FROM read_parquet('{DATASET}') WHERE {ctp_dataset.content_filter()} GROUP BY 1, 2, 3""")
    while batch := cur.fetchmany(200_000):
        for f, p, firm, n in batch:
            hp = fp.setdefault(f, {})
            hp[p] = hp.get(p, 0) + n
            hf = ff.setdefault(f, {})
            hf[firm] = hf.get(firm, 0) + n
    units: dict[str, list[str]] = {ALL: list(fp)}
    for f in fp:
        for s in rule.subsystems(f):
            units.setdefault(s, []).append(f)
    match = {"person_file_tf": 0, "firm_file_tf": 0}
    off: dict[str, list] = {}
    for u, files in units.items():
        got = {
            "person_file_tf": truck_factor({f: fp[f] for f in files}, tie_break="id")[0],
            "firm_file_tf": truck_factor({f: ff[f] for f in files}, exclude=ICSME_NON_ORG,
                                         tie_break="id")[0],
        }
        for k, v in got.items():
            if v == ref_view.get(u, {}).get(k):
                match[k] += 1
            else:
                off.setdefault(u, []).append([k, v, ref_view.get(u, {}).get(k)])
    return {"units": len(units), "match": match, "off": off}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--memory-limit", default="2GB")
    ap.add_argument("--only", default="a,b1,b2")
    a = ap.parse_args()
    only = set(a.only.split(","))
    a.out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    files = git("ls-tree", "-r", "--name-only", REV).splitlines()
    rule = make_subsystem_adapter(RULE, text=git("show", f"{REV}:MAINTAINERS"), files=files)
    ref = json.load(open(ICSME))
    ref_view = {u: dict(v) for u, v in ref["units"].items()}
    ref_view[ALL] = dict(ref["kernel"])

    con = duckdb.connect()
    con.execute(f"SET memory_limit='{a.memory_limit}'")
    con.execute(f"SET temp_directory='{a.out / '.duckdb-tmp'}'")

    report: dict = {"rev": REV, "rule": RULE, "memory_limit": a.memory_limit, "runs": {}}
    views: dict[str, dict] = {}

    def run(key: str, label: str, ident, aff, seconds_adapters: float) -> None:
        t = time.time()
        out = measure(ctp_dataset.units(DATASET, con), release=REV, attribution="cregit-tokens",
                      subsystems=[rule], identity=ident, affiliation=aff,
                      out_dir=a.out / label, memory_limit=a.memory_limit, con=con)
        views[key] = icsme_view(out["metrics"])
        report["runs"][key] = {
            "label": label, "tie_break": "units", "seconds_adapters": round(seconds_adapters, 1),
            "seconds_measure": round(time.time() - t, 1), "peak_rss_mb": round(peak_mb()),
            "kernel": row(views[key], ALL), "focus": {u: row(views[key], u) for u in FOCUS},
            "communities": below(views[key]),
        }
        print(json.dumps({key: report["runs"][key]}, indent=1), flush=True)

    if "a" in only:
        t = time.time()
        ident, aff = DatasetPerson.from_dataset(DATASET, con), DatasetFirm.from_dataset(DATASET, con)
        run("a", "dataset-person+dataset-firm", ident, aff, time.time() - t)
        report["icsme"] = {"kernel": row(ref_view, ALL), "focus": {u: row(ref_view, u) for u in FOCUS},
                           "communities": below(ref_view)}
        report["a_units_vs_icsme"] = {
            **compare(views["a"], ref_view),
            **{k: shift(views["a"], ref_view, k) for k in ("person_file_tf", "firm_file_tf")}}
        t = time.time()
        report["a_id_raw_parity"] = raw_id_parity(con, rule, ref_view)
        report["a_id_raw_parity"]["seconds"] = round(time.time() - t, 1)
        print(json.dumps({k: report[k] for k in ("a_units_vs_icsme", "a_id_raw_parity")}, indent=1),
              flush=True)

    if only & {"b1", "b2"}:
        t = time.time()
        hist = history_pairs(REV)
        pairs = hist | set(ctp_dataset.identity_pairs(DATASET, con))
        unify = CregitUnify(pairs)
        report["cregit_unify_pairs"] = {"history": len(hist), "with_dataset": len(pairs)}
        del hist, pairs
        db = orgdb.load()
        t_adapters = time.time() - t
        if "b1" in only:
            run("b1", "cregit-unify+orgdb-4.9", unify, OrgDBAffiliation(db), t_adapters)
        if "b2" in only:
            run("b2", "cregit-unify+orgdb-4.9-parent", unify,
                OrgDBAffiliation(db, follow_parents=True), 0.0)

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
