"""Reference numbers of the subsystem rules for the Method page: size quantiles and one example.

``rule_stats`` reads the subsystem tables of the bundle (``units`` and ``files`` aligned to the
names of the rule), so the numbers are those of the pages. ``rule_example`` takes one real path
of the release and gives its subsystems under every rule, the units of its folders (the steps of
``adaptive-dir``) and, for the ``patchflow-tree`` rules, how the file got its tree.
"""

from __future__ import annotations

from pathlib import Path

QUANTILES = (0.0, 0.25, 0.5, 0.75, 0.9, 1.0)
EXAMPLE_PATHS = ("drivers/net/tun.c", "kernel/sched/core.c", "mm/memory.c", "fs/ext4/inode.c")
EXAMPLE_ATTRIBUTION = "cregit-tokens"


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def quantile(values: list[float], q: float) -> float | None:
    """Linear interpolation between the closest ranks (the app's ``quantile``)."""
    a = sorted(v for v in values if isinstance(v, (int, float)))
    if not a:
        return None
    pos = (len(a) - 1) * q
    lo, hi = int(pos // 1), int(-(-pos // 1))
    return a[lo] + (a[hi] - a[lo]) * (pos - lo)


def rule_stats(subs: dict, kernel: dict) -> dict:
    """Per key of ``subs``: the subsystems with units, the quantiles ``QUANTILES`` of their units
    and files, the sum of their files and the kernel-wide units and files."""
    out = {}
    for key, t in subs.items():
        units = [u for u in t.get("units", []) if isinstance(u, (int, float))]
        files = [f for f, u in zip(t.get("files", []), t.get("units", [])) if isinstance(u, (int, float))
                 and isinstance(f, (int, float))]
        k = kernel.get(key, {})
        out[key] = {"subsystems": len(units), "q": list(QUANTILES),
                    "units": [None if (v := quantile(units, q)) is None else round(v, 2) for q in QUANTILES],
                    "files": [None if (v := quantile(files, q)) is None else round(v, 2) for q in QUANTILES],
                    "sum_files": int(sum(files)), "kernel_units": k.get("units"), "kernel_files": k.get("files")}
    return out


def rule_example(con, files_sql: str | None, run: Path, rules: list[str]) -> dict | None:
    """One path of the release with its subsystems under each of ``rules`` (see the module text)."""
    if not files_sql or not rules:
        return None
    rl = ", ".join(_lit(r) for r in rules)
    attr = con.execute(f"SELECT min(attribution) FILTER (attribution = {_lit(EXAMPLE_ATTRIBUTION)}), "
                       f"min(attribution) FROM {files_sql}").fetchone()
    attr = attr[0] or attr[1]
    if attr is None:
        return None
    base = (f"SELECT subsystem_rule, path, subsystems, units FROM {files_sql} WHERE attribution = {_lit(attr)} "
            f"AND affiliation = (SELECT min(affiliation) FROM {files_sql} WHERE attribution = {_lit(attr)}) "
            f"AND subsystem_rule IN ({rl})")
    con.execute(f"CREATE OR REPLACE TEMP TABLE kota_ex AS {base}")
    try:
        full = [r[0] for r in con.execute(
            f"SELECT path FROM kota_ex WHERE len(subsystems) > 0 GROUP BY path "
            f"HAVING count(DISTINCT subsystem_rule) = {len(rules)} ORDER BY max(units) DESC, path LIMIT 1").fetchall()]
        have = {r[0] for r in con.execute(
            f"SELECT path FROM kota_ex WHERE path IN ({', '.join(_lit(p) for p in EXAMPLE_PATHS)}) AND len(subsystems) > 0 "
            f"GROUP BY path HAVING count(DISTINCT subsystem_rule) = {len(rules)}").fetchall()}
        path = next((p for p in EXAMPLE_PATHS if p in have), full[0] if full else None)
        if path is None:
            return None
        subs = {r: sorted(s) for r, s in con.execute(
            f"SELECT subsystem_rule, any_value(subsystems) FROM kota_ex WHERE path = {_lit(path)} GROUP BY 1").fetchall()}
        units = con.execute(f"SELECT max(units) FROM kota_ex WHERE path = {_lit(path)}").fetchone()[0]
        parts = path.split("/")
        folders = ["/".join(parts[:i]) for i in range(1, len(parts))]
        one = (f"SELECT DISTINCT path, units FROM kota_ex WHERE subsystem_rule = "
               f"(SELECT min(subsystem_rule) FROM kota_ex)")
        ancestors = [["(root)", con.execute(f"SELECT sum(units) FROM ({one})").fetchone()[0]]]
        for f in folders:
            ancestors.append([f, con.execute(f"SELECT sum(units) FROM ({one}) WHERE starts_with(path, {_lit(f + '/')})")
                              .fetchone()[0]])
    finally:
        con.execute("DROP TABLE IF EXISTS kota_ex")
    out = {"path": path, "attribution": attr, "units": units, "subsystems": subs,
           "ancestors": [[a, int(u or 0)] for a, u in ancestors], "trees": {}}
    ft = run / "patchflow-tree" / "file_trees.parquet"
    if ft.is_file():
        for rule, tree, n, total, src in con.execute(
                f"SELECT rule, tree, patches, patches_total, source FROM read_parquet({_lit(ft)}) "
                f"WHERE path = {_lit(path)} AND rule IN ({rl})").fetchall():
            out["trees"][rule] = {"tree": tree, "patches": n, "patches_total": total, "source": src}
    return out
