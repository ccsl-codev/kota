"""Compare the Lean oracle (``formal/``, ``kota-oracle``) with the KOTA measures of a run.

Read-only. DuckDB reads the ``holders`` and ``metrics`` tables of the run; the script writes
the holder units per subsystem and layer (pseudonymous ids only) to a temporary file, runs
``kota-oracle holders`` and ``kota-oracle ratio`` on it, and compares every value:

* ``metrics``: units, coverage, holder counts, Elephant and Pony Factor, HHI, effective
  holders, Gini, major and minor owners and their densities, TF ratio and log2 ratio;
* CR1, CR4 and CR10 from ``kota.site.build.subsystem_tables`` (without its rounding);
* ``top_share`` from ``kota.stages.patchflow._conc``.

Counts must be equal. The oracle gives exact rationals; a KOTA float agrees when
``|kota - exact| <= REL * max(1, |exact|)``. log2 ratio: the oracle gives the exact ratio r,
and KOTA agrees when ``|kota - log2(r)| <= REL``. ``REL = 1e-9`` is the default ``rel_tol`` of
Python ``math.isclose`` (https://docs.python.org/3/library/math.html#math.isclose).

DuckDB runs with one thread, so the float sums of the CR query add the rows in one order and
the "Nearest float" counts repeat from run to run. The Truck Factor needs units per file and
holder, which a run does not keep with pseudonymous ids, so it is not compared here.

Usage: lean_oracle_compare.py --run RUN --oracle formal/.lake/build/bin/kota-oracle --out FILE
       [--tables tables] [--max-list 20]
"""

from __future__ import annotations

import argparse
import math
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

import duckdb

from kota.site import build as site
from kota.stages.patchflow import _conc

REL = 1e-9
GROUP = ("release", "attribution", "identity", "affiliation", "tie_break", "subsystem_rule", "subsystem")
SEP = "\x1f"
COUNTS = ("units_all", "units_kept", "holders_all", "holders_kept", "elephant_factor", "pony_factor",
          "major_owners", "minor_owners")
RATIOS = ("coverage", "hhi", "effective_holders", "gini", "major_density", "minor_density")
CR = ("cr1", "cr4", "cr10")
MEASURES = (*COUNTS, *RATIOS, *CR, "top_share", "tf_ratio", "log2_ratio")


def _lit(v: object) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def frac(s: str) -> Fraction | None:
    return None if s == "null" else Fraction(s)


def agree(kota, exact: Fraction | None, measure: str) -> bool:
    """KOTA value against the oracle value, by the rule of the module docstring."""
    if kota is None or exact is None:
        return kota is None and exact is None
    if isinstance(kota, float) and math.isnan(kota):
        return False
    if measure in COUNTS:
        return Fraction(int(kota)) == exact
    return abs(float(kota) - float(exact)) <= REL * max(1.0, abs(float(exact)))


def agree_log2(kota, ratio: Fraction | None) -> bool:
    want = math.log2(ratio) if ratio else None
    if kota is None or want is None:
        return kota is None and want is None
    return abs(float(kota) - want) <= REL


def run_oracle(oracle: Path, mode: str, rows: Path) -> list[dict]:
    with rows.open("rb") as f:
        out = subprocess.run([str(oracle), mode], stdin=f, capture_output=True, check=True).stdout
    lines = out.decode().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, line.split("\t"))) for line in lines[1:]]


def _group_sql(alias: str = "") -> str:
    p = f"{alias}." if alias else ""
    return f"concat_ws({_lit(SEP)}, {', '.join(p + c for c in GROUP)})"


def export_holders(con, path: Path, ids: dict[str, str]) -> tuple[int, dict[tuple[str, str], float | None]]:
    """Write ``group id, layer, holder, units`` rows (``ids`` maps each group to its id, as
    subsystem names can hold a tab); return the row count and the ``_conc`` top share of each
    group and layer."""
    cur = con.execute(f"SELECT {_group_sql()} AS g, layer, holder, units FROM h ORDER BY g, layer")
    n = 0
    top: dict[tuple[str, str], float | None] = {}
    key, units = None, Counter()
    with path.open("w") as f:
        while batch := cur.fetchmany(200_000):
            for g, layer, holder, u in batch:
                for x in (layer, holder):
                    if "\t" in x or "\n" in x:
                        raise ValueError("a layer or holder id holds a tab or a new line")
                gid = ids.setdefault(g, f"g{len(ids)}")
                f.write(f"{gid}\t{layer}\t{holder}\t{u}\n")
                n += 1
                if (g, layer) != key:
                    if key is not None:
                        top[key] = _conc(units, key[1])["top_share"]
                    key, units = (g, layer), Counter()
                units[holder] += u
    if key is not None:
        top[key] = _conc(units, key[1])["top_share"]
    return n, top


def kota_metrics(con) -> dict[tuple[str, str], dict]:
    cols = ("units_all", "units_kept", "coverage", "holders_all", "holders_kept", "elephant_factor",
            "pony_factor", "hhi", "effective_holders", "gini", "major_owners", "minor_owners",
            "major_density", "minor_density", "truck_factor", "tf_ratio", "log2_ratio")
    cur = con.execute(f"SELECT {_group_sql()} AS g, layer, {', '.join(cols)} FROM mdef")
    return {(r[0], r[1]): dict(zip(cols, r[2:])) for r in cur.fetchall()}


def kota_cr(con) -> dict[tuple[str, str], dict]:
    """CR1, CR4 and CR10 of ``site.subsystem_tables``, without the rounding of the site."""
    keep = site._num
    site._num = lambda v, digits=4: v
    try:
        names = site.subsystem_names(con)
        out, kernel = site.subsystem_tables(con, names)
    finally:
        site._num = keep
    combos = con.execute(f"SELECT DISTINCT {', '.join(GROUP[:-1])} FROM mdef").fetchall()
    res: dict[tuple[str, str], dict] = {}
    for combo in combos:
        release, attribution, identity, affiliation, tie, rule = combo
        key = site._key(attribution, identity, affiliation, rule)
        subs = [(site.KERNEL, kernel.get(key), None)] + [
            (n, out.get(key), i) for i, n in enumerate(names.get(rule, []))]
        for name, table, i in subs:
            if table is None:
                continue
            g = SEP.join((*combo, name))
            for layer, p in (("person", "p"), ("firm", "f")):
                res[(g, layer)] = {c: (table[f"{p}_{c}"] if i is None else table[f"{p}_{c}"][i]) for c in CR}
    return res


def _connect(run: Path, tables: str):
    base = run / tables
    con = duckdb.connect()
    con.execute("SET threads=1")
    con.execute(f"CREATE VIEW m_src AS SELECT * FROM read_parquet({_lit(base / 'metrics.parquet')})")
    con.execute(f"CREATE VIEW h_src AS SELECT * FROM read_parquet({_lit(base / 'holders.parquet')})")
    return con


def unit_filters(run: Path, tables: str) -> list[str]:
    """The unit filters of a table folder; ``all`` when it has no ``unit_filter`` column."""
    con = _connect(run, tables)
    if "unit_filter" not in site._columns(con, "m_src"):
        return [site.ALL_UNITS]
    return [r[0] for r in con.execute(f"SELECT DISTINCT coalesce(unit_filter, {_lit(site.ALL_UNITS)}) "
                                      "FROM m_src ORDER BY 1").fetchall()]


def compare(run: Path, oracle: Path, tables: str, unit_filter: str = site.ALL_UNITS) -> dict:
    con = _connect(run, tables)
    if "unit_filter" in site._columns(con, "m_src"):
        keep = f"coalesce(unit_filter, {_lit(site.ALL_UNITS)}) = {_lit(unit_filter)}"
        con.execute(f"CREATE VIEW m AS SELECT * FROM m_src WHERE {keep}")
        con.execute(f"CREATE VIEW h AS SELECT * FROM h_src WHERE {keep}")
    else:
        con.execute("CREATE VIEW m AS SELECT * FROM m_src")
        con.execute("CREATE VIEW h AS SELECT * FROM h_src")
    con.execute(f"CREATE VIEW mdef AS SELECT * FROM m WHERE {site._default_filter(site._columns(con, 'm'))}")
    with tempfile.TemporaryDirectory(prefix="kota-oracle-") as tmp:
        hpath, rpath = Path(tmp) / "holders.tsv", Path(tmp) / "ratio.tsv"
        ids: dict[str, str] = {}
        n_rows, top = export_holders(con, hpath, ids)
        back = {v: k for k, v in ids.items()}
        orc = {(back[r["group"]], r["layer"]): r for r in run_oracle(oracle, "holders", hpath)}
        km = kota_metrics(con)
        kcr = kota_cr(con)
        tf = defaultdict(dict)
        for (g, layer), r in km.items():
            tf[g][layer] = r["truck_factor"]
        with rpath.open("w") as f:
            for g, t in sorted(tf.items()):
                if t.get("person") is not None and t.get("firm") is not None:
                    f.write(f"{ids.setdefault(g, f'g{len(ids)}')}\t{t['person']}\t{t['firm']}\n")
        back = {v: k for k, v in ids.items()}
        ratio = {back[r["group"]]: frac(r["tf_ratio"]) for r in run_oracle(oracle, "ratio", rpath)}
    counts = {m: Counter() for m in MEASURES}
    diffs: dict[str, list] = {m: [] for m in MEASURES}
    worst: dict[str, Fraction] = {m: Fraction(0) for m in MEASURES}
    keys = sorted(set(km) | set(orc))
    for key in keys:
        k, o = km.get(key), orc.get(key)
        if k is None or o is None:
            for m in MEASURES:
                counts[m]["only_kota" if o is None else "only_oracle"] += 1
            continue
        pairs = [(m, k[m], frac(o[m])) for m in (*COUNTS, *RATIOS)]
        c = kcr.get(key)
        pairs += [(m, None if c is None else c[m], frac(o[m])) for m in CR]
        pairs.append(("top_share", top.get(key), frac(o["top_share"])))
        if key[1] == "firm":
            r = ratio.get(key[0])
            pairs.append(("tf_ratio", k["tf_ratio"], r))
        for m, kv, ov in pairs:
            ok = agree(kv, ov, m)
            counts[m]["agree" if ok else "differ"] += 1
            if not ok:
                diffs[m].append((key, kv, ov))
            elif m not in COUNTS and kv is not None and ov is not None:
                dev = abs(Fraction(float(kv)) - ov) / max(Fraction(1), abs(ov))
                worst[m] = max(worst[m], dev)
                counts[m]["nearest"] += float(kv) == float(ov)
        if key[1] == "firm":
            ok = agree_log2(k["log2_ratio"], ratio.get(key[0]))
            counts["log2_ratio"]["agree" if ok else "differ"] += 1
            if not ok:
                diffs["log2_ratio"].append((key, k["log2_ratio"], ratio.get(key[0])))
    subs = defaultdict(lambda: True)
    for m in MEASURES:
        for key, _, _ in diffs[m]:
            subs[key[0]] = False
    for key in keys:
        subs[key[0]] = subs[key[0]] and key in km and key in orc
    return {"rows": n_rows, "groups": len(keys), "counts": counts, "diffs": diffs, "worst": worst,
            "subsystems": len(subs), "subsystems_agree": sum(subs.values())}


def report(res: dict, run: Path, tables: str, unit_filter: str, max_list: int) -> str:
    lines = [f"# Lean oracle and KOTA: {run.name}, `{tables}`, unit filter `{unit_filter}`", "",
             f"- Holder rows read: {res['rows']}",
             f"- Subsystem and layer rows: {res['groups']}",
             f"- Subsystems (all combinations and rules): {res['subsystems']}; all measures agree on "
             f"{res['subsystems_agree']}",
             f"- Tolerance for floats: {REL} relative (absolute below 1; the default rel_tol of Python "
             "math.isclose); counts exact",
             "- Truck Factor: not compared (no units per file and holder with pseudonymous ids)", "",
             "- Float measures: \"Nearest float\" counts the agreeing rows where the KOTA float is the "
             "float nearest to the exact value; \"Largest deviation\" is the largest exact "
             "|kota - exact| / max(1, |exact|) of the agreeing rows", "",
             "| Measure | Agree | Differ | Only KOTA | Only oracle | Nearest float | Largest deviation |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    worst = res.get("worst", {})
    for m in MEASURES:
        c = res["counts"][m]
        if m in COUNTS or m == "log2_ratio":
            near = dev = "-"
        else:
            near, dev = str(c["nearest"]), f"{float(worst.get(m, 0)):.3g}"
        lines.append(f"| {m} | {c['agree']} | {c['differ']} | {c['only_kota']} | {c['only_oracle']} "
                     f"| {near} | {dev} |")
    for m in MEASURES:
        d = res["diffs"][m]
        if not d:
            continue
        lines += ["", f"## Differences: {m} ({len(d)})", "",
                  "| Combination and subsystem | Layer | KOTA | Oracle (exact) |", "| --- | --- | --- | --- |"]
        for (g, layer), kv, ov in d[:max_list]:
            name = g.replace(SEP, " / ").replace("\t", " ").replace("|", "/")
            lines.append(f"| {name} | {layer} | {kv!r} | {ov} |")
        if len(d) > max_list:
            lines.append(f"| ({len(d) - max_list} more) | | | |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--oracle", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--tables", action="append", help="table folders in the run (default: tables)")
    ap.add_argument("--max-list", type=int, default=20)
    a = ap.parse_args(argv)
    parts = []
    differ = 0
    for t in a.tables or ["tables"]:
        for uf in unit_filters(a.run, t):
            res = compare(a.run, a.oracle, t, uf)
            parts.append(report(res, a.run, t, uf, a.max_list))
            differ += sum(c["differ"] + c["only_kota"] + c["only_oracle"] for c in res["counts"].values())
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(parts))
    print(f"{a.out}: {differ} differences")
    return 0 if differ == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
