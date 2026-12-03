"""Size distribution of ``adaptive-dir`` subsystems at one release, for choosing its defaults.

    python -m kota.adapters.adaptive_report v7.3

Reads ``runs/<tag>/tables/files.parquet`` (the token units of each file) and
``sections.parquet`` (MAINTAINERS, rebuilt from its entries). For each candidate setting it
prints the number of units, the size quantiles, the share of units and of tokens inside
50k-2m, and the 20 largest and smallest units; ``top-dir-2`` and ``maintainers-section``
are printed for comparison.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from kota.adapters.subsystem import AdaptiveDirAdapter, TopDirAdapter, make_subsystem_adapter

CANDIDATES = ("adaptive-dir-25k-1m", "adaptive-dir-50k-2m", "adaptive-dir-100k-4m")
BAND = (50_000, 2_000_000)
QUANTILES = (0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0)


def run_dir(tag: str) -> Path:
    roots = [Path(p) for p in os.environ.get("KOTA_RUNS_ROOT", "").split(os.pathsep) if p]
    roots += [Path.home() / "Projects" / "kota-work" / "runs", Path.home() / "Projects" / "kota" / "runs"]
    for root in roots:
        if (root / tag / "tables" / "files.parquet").is_file():
            return root / tag
    raise SystemExit(f"no runs/{tag}/tables/files.parquet under {[str(r) for r in roots]}")


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def load(tables: Path, attribution: str, memory_limit: str = "1GB"):
    """Return (sizes, every path of the tree, MAINTAINERS text, maintainers-section units)."""
    import duckdb

    con = duckdb.connect()
    con.execute(f"SET memory_limit = {_lit(memory_limit)}")
    con.execute("SET threads = 2")
    files = _lit(tables / "files.parquet")
    one = con.execute(
        f"SELECT identity, affiliation, tie_break FROM read_parquet({files}) "
        f"WHERE attribution = ? LIMIT 1", [attribution]).fetchone()
    if one is None:
        raise SystemExit(f"no {attribution} rows in {tables / 'files.parquet'}")
    where = ("attribution = ? AND identity = ? AND affiliation = ? AND tie_break IS NOT DISTINCT FROM ?")
    sizes = dict(con.execute(
        f"SELECT path, max(units) FROM read_parquet({files}) WHERE {where} GROUP BY path",
        [attribution, *one]).fetchall())
    universe = [r[0] for r in con.execute(f"SELECT DISTINCT path FROM read_parquet({files})").fetchall()]
    sections = con.execute(
        f"SELECT u.s, sum(units) FROM (SELECT path, max(units) AS units, any_value(subsystems) AS subs "
        f"FROM read_parquet({files}) WHERE {where} AND subsystem_rule = 'maintainers-section' "
        f"GROUP BY path) t, unnest(t.subs) AS u(s) GROUP BY u.s",
        [attribution, *one]).fetchall()
    text = ""
    sec_path = tables / "sections.parquet"
    if sec_path.is_file():
        rows = con.execute(f"SELECT title, entries FROM read_parquet({_lit(sec_path)}) ORDER BY line").fetchall()
        text = "\n\n".join("\n".join([title] + [f"{e['tag']}:\t{e['value']}" for e in entries or []])
                           for title, entries in rows) + "\n"
    con.close()
    return sizes, universe, text, dict(sections)


def quantile(values: list[int], q: float) -> int:
    s = sorted(values)
    return s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))] if s else 0


def summary(units: dict[str, int]) -> dict:
    sizes = [u for u in units.values() if u > 0]
    lo, hi = BAND
    inside = [u for u in sizes if lo <= u <= hi]
    total = sum(sizes) or 1
    return {"units": len(sizes), "quantiles": [quantile(sizes, q) for q in QUANTILES],
            "below": sum(u < lo for u in sizes), "above": sum(u > hi for u in sizes),
            "in_band_units": len(inside) / (len(sizes) or 1), "in_band_tokens": sum(inside) / total}


def _fmt(n: int) -> str:
    return f"{n / 1e6:.2f}m" if n >= 1_000_000 else f"{n / 1e3:.1f}k" if n >= 1_000 else str(n)


def print_rule(name: str, units: dict[str, int], top: int, extra: str = "") -> None:
    s = summary(units)
    print(f"\n## {name}{extra}")
    print(f"units {s['units']}; below 50k {s['below']}, above 2m {s['above']}; "
          f"in 50k-2m: {s['in_band_units']:.0%} of units, {s['in_band_tokens']:.0%} of tokens")
    print("quantiles " + "  ".join(f"p{int(q * 100)}={_fmt(v)}" for q, v in zip(QUANTILES, s["quantiles"])))
    if top:
        ranked = sorted(((u, k) for k, u in units.items() if u > 0), key=lambda t: (-t[0], t[1]))
        print(f"largest {top}: " + ", ".join(f"{k} {_fmt(u)}" for u, k in ranked[:top]))
        print(f"smallest {top}: " + ", ".join(f"{k} {_fmt(u)}" for u, k in reversed(ranked[-top:])))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kota.adapters.adaptive_report", description=__doc__.split("\n")[0])
    ap.add_argument("tag")
    ap.add_argument("--attribution", default="cregit-tokens")
    ap.add_argument("--rule", action="append", dest="rules", help=f"adaptive-dir names (default {CANDIDATES})")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--memory-limit", default="1GB")
    ap.add_argument("--show", action="append", default=[], help="folders whose split to print")
    args = ap.parse_args(argv)
    tables = run_dir(args.tag) / "tables"
    sizes, universe, text, sections = load(tables, args.attribution, args.memory_limit)
    print(f"# {args.tag}: {len(sizes)} files, {sum(sizes.values())} {args.attribution} units")
    for name in args.rules or CANDIDATES:
        adapter: AdaptiveDirAdapter = make_subsystem_adapter(name, sizes=sizes, text=text or None, files=universe)
        held = len(adapter._protected & {d for d in adapter._units if adapter._units[d] > adapter.max_units})
        units = adapter.units()
        print_rule(adapter.name, units, args.top, f" (MAINTAINERS keeps {held} large folders whole)")
        for folder in args.show:
            parts = sorted((k, u) for k, u in units.items() if k == folder or k.startswith(folder + "/"))
            print(f"{folder}: {len(parts)} units: " + ", ".join(f"{k} {_fmt(u)}" for k, u in parts))
    top_dir = TopDirAdapter(2)
    td: dict[str, int] = {}
    for p, u in sizes.items():
        k = top_dir.subsystems(p)[0]
        td[k] = td.get(k, 0) + u
    print_rule(top_dir.name, td, 0)
    if sections:
        print_rule("maintainers-section", sections, 0, " (a file in two sections counts in both)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
