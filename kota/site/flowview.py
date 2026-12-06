"""The data of the interactive patch-flow diagram of the explorer (one release).

Sources: ``patchflow/trees.parquet`` and ``patchflow/tree_patches.parquet`` (``kota.stages.patchflow``),
``patchflow-tree/patches.parquet`` (the paths that each patch touched, ``kota.stages.patchflow_tree``)
and the files tables of the run (the subsystems of each path, per rule).

* ``nodes``: one per tree (``mainline`` first, then by level, patches, id), with its level, the
  patches that flowed out of it, the patches it applied, its signed and unsigned merges, and
  ``parent``, the index of its primary parent (the pulling tree with the most patches, at the
  level above; -1 for the mainline). The diagram is drawn on the primary parents.
* ``edges``: every pull (tree -> the tree that pulled it), with ``primary`` set on the edges of
  the drawing.
* ``aff``: per affiliation, the firm of the tree owner and of the puller, the share of the tree's
  patches written by the owner's firm (``same``) and the 5 author firms with the most patches.
  Firms are indices into ``firms``; no column of a person is read.
* ``levels``: per level, the trees, the trees with a signed merge and the patches applied there.
* ``subs``: per subsystem rule, the subsystems (indices into the names of the rule) with the
  patches of the release that touched them (``n``) and, per tree, the patches that the tree
  applied (``t``, ``[tree, patches, tree, patches, ...]``). A patch counts once per subsystem.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

MAINLINE = "mainline"
AUTHOR_FIRMS = 5
NEED = ("tree_id", "parent_tree_id", "patches")


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _cols(con, path: Path) -> list[str]:
    return [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet({_lit(path)})").fetchall()]


def _day(t) -> str | None:
    if t is None:
        return None
    try:
        return datetime.fromtimestamp(int(t), timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def tree_graph(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Nodes and edges of the (tree, parent) rows of one affiliation (see the module text)."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    for r in rows:
        t = r["tree_id"]
        n = nodes.setdefault(t, {"id": t, "level": r.get("level"), "patches": 0, "direct": 0, "signed_merges": 0,
                                 "unsigned_merges": 0, "merges": 0, "signed": bool(r.get("tree_signed", True)),
                                 "first": None, "last": None, "files": None, "sections": None})
        if r.get("level") is not None:
            n["level"] = r["level"] if n["level"] is None else min(n["level"], r["level"])
        for k, c in (("patches", "patches"), ("direct", "patches_direct"), ("signed_merges", "signed_merges"),
                     ("unsigned_merges", "unsigned_merges"), ("merges", "merges")):
            n[k] += int(r.get(c) or 0)
        for k, c, f in (("first", "first_merge_time", min), ("last", "last_merge_time", max)):
            v = r.get(c)
            if v is not None:
                n[k] = v if n[k] is None else f(n[k], v)
        for k in ("files", "sections"):
            if r.get(k) is not None:
                n[k] = max(n[k] or 0, int(r[k]))
        if r.get("parent_tree_id") is not None:
            edges.append({"source": t, "target": r["parent_tree_id"], "patches": int(r.get("patches") or 0),
                          "signed_merges": int(r.get("signed_merges") or 0)})
    for e in edges:
        nodes.setdefault(e["target"], {"id": e["target"], "level": None, "patches": 0, "direct": 0,
                                       "signed_merges": 0, "unsigned_merges": 0, "merges": 0, "signed": True,
                                       "first": None, "last": None, "files": None, "sections": None})
    nodes.setdefault(MAINLINE, {"id": MAINLINE, "level": 0, "patches": 0, "direct": 0, "signed_merges": 0,
                                "unsigned_merges": 0, "merges": 0, "signed": True, "first": None, "last": None,
                                "files": None, "sections": None})
    # depth from the mainline along the pulls: the primary parent is one level up
    parents: dict[str, list[dict]] = defaultdict(list)
    kids: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        parents[e["source"]].append(e)
        kids[e["target"]].append(e["source"])
    depth = {MAINLINE: 0}
    todo = [MAINLINE]
    while todo:
        nxt = []
        for t in todo:
            for c in sorted(kids.get(t, [])):
                if c not in depth:
                    depth[c] = depth[t] + 1
                    nxt.append(c)
        todo = nxt
    for t, n in nodes.items():
        if t not in depth:
            depth[t] = 1
        if n["level"] is None:
            n["level"] = depth[t]
    order = sorted(nodes.values(), key=lambda n: (n["id"] != MAINLINE, depth[n["id"]], -n["patches"], n["id"]))
    index = {n["id"]: i for i, n in enumerate(order)}
    for n in order:
        t = n["id"]
        up = [e for e in parents.get(t, []) if depth.get(e["target"], 0) < depth[t]]
        best = min(up, key=lambda e: (-e["patches"], depth.get(e["target"], 0), e["target"])) if up else None
        n["parent"] = -1 if t == MAINLINE else index[best["target"]] if best else 0
        n["depth"] = depth[t]
    for e in edges:
        e["primary"] = order[index[e["source"]]]["parent"] == index[e["target"]]
    edges.sort(key=lambda e: (index[e["source"]], index[e["target"]]))
    return order, edges


def level_stats(order: list[dict]) -> list[dict]:
    """Per level of the drawing (the mainline is 0): trees, trees with a signed merge, patches
    applied there, and merges (pulls) signed and unsigned."""
    out: dict[int, dict] = {}
    for n in order:
        d = out.setdefault(n["depth"], {"level": n["depth"], "trees": 0, "signed_trees": 0, "applied": 0,
                                        "signed_merges": 0, "unsigned_merges": 0})
        d["trees"] += 1
        d["signed_trees"] += bool(n["signed"])
        d["applied"] += n["direct"]
        d["signed_merges"] += n["signed_merges"]
        d["unsigned_merges"] += n["unsigned_merges"]
    return [out[k] for k in sorted(out)]


def _author_firms(rows: list[dict]) -> list[tuple[str, int]]:
    c: dict[str, int] = defaultdict(int)
    for r in rows:
        raw = r.get("author_firm_shares")
        lst = None
        if isinstance(raw, str):
            try:
                lst = json.loads(raw)
            except ValueError:
                lst = None
        if isinstance(lst, list):
            for x in lst:
                if isinstance(x, dict) and x.get("firm") is not None:
                    c[str(x["firm"])] += int(x.get("patches") or 0)
        elif r.get("author_top_firm") is not None and r.get("author_top_firm_share") is not None:
            c[str(r["author_top_firm"])] += round(float(r["author_top_firm_share"]) * int(r.get("patches") or 0))
    return sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:AUTHOR_FIRMS]


def firm_stats(rows: list[dict], index: dict[str, int], firm_index: dict[str, int]) -> dict:
    """Per tree of ``index``: owner and puller firm, the owner's-firm share and the author firms."""
    n = len(index)
    out = {"owner": [None] * n, "puller": [None] * n, "same": [None] * n, "author_firms": [None] * n,
           "authors": [[] for _ in range(n)]}
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by[r["tree_id"]].append(r)

    def fid(f):
        if f is None:
            return None
        return firm_index.setdefault(str(f), len(firm_index))

    for t, rs in by.items():
        if t not in index:
            continue
        i = index[t]
        big = max(rs, key=lambda r: (int(r.get("patches") or 0), str(r.get("parent_tree_id"))))
        out["owner"][i] = fid(big.get("owner_firm"))
        out["puller"][i] = fid(big.get("puller_firm"))
        base = sum(int(r.get("same_firm_base") or 0) for r in rs)
        same = sum(int(r.get("same_firm_patches") or 0) for r in rs)
        if base:
            out["same"][i] = round(same / base, 4)
        elif big.get("same_firm_share") is not None:
            out["same"][i] = round(float(big["same_firm_share"]), 4)
        if any(r.get("author_firms") is not None for r in rs):
            out["author_firms"][i] = max(int(r.get("author_firms") or 0) for r in rs)
        out["authors"][i] = [x for f, p in _author_firms(rs) for x in (fid(f), p)]
    return out


def subsystem_shares(con, run: Path, release: str, files_sql: str | None, names: dict[str, list[str]],
                     index: dict[str, int]) -> tuple[dict, dict]:
    """``subs`` of the module text and the source paths. ``files_sql`` is a subquery of the rows
    of all files (no unit filter) of the files tables (columns subsystem_rule, path, subsystems)."""
    tp = run / "patchflow" / "tree_patches.parquet"
    cp = run / "patchflow-tree" / "patches.parquet"
    if not (tp.is_file() and cp.is_file() and files_sql and names):
        return {}, {}
    if not {"commit", "tree_id", "direct"} <= set(_cols(con, tp)) or not {"commit", "path"} <= set(_cols(con, cp)):
        return {}, {}
    rel = "release = " + _lit(release) if "release" in _cols(con, cp) else "TRUE"
    rules = ", ".join(_lit(r) for r in names)
    rows = con.execute(f"""
        WITH ap AS (SELECT commit, min(tree_id) AS tree FROM read_parquet({_lit(tp)}) WHERE direct GROUP BY 1),
        cp AS (SELECT DISTINCT commit, path FROM read_parquet({_lit(cp)}) WHERE {rel}),
        fs AS (SELECT DISTINCT subsystem_rule AS rule, path, unnest(subsystems) AS sub
               FROM {files_sql}
               WHERE subsystem_rule IN ({rules})),
        hit AS (SELECT DISTINCT fs.rule, fs.sub, cp.commit FROM cp JOIN fs USING (path))
        SELECT hit.rule, hit.sub, ap.tree, count(*) FROM hit JOIN ap USING (commit) GROUP BY ALL
        ORDER BY 1, 2, 4 DESC, 3""").fetchall()
    mapped = dict(con.execute(f"""
        WITH cp AS (SELECT DISTINCT commit, path FROM read_parquet({_lit(cp)}) WHERE {rel}),
        fs AS (SELECT DISTINCT subsystem_rule AS rule, path
               FROM {files_sql}
               WHERE subsystem_rule IN ({rules}) AND len(subsystems) > 0)
        SELECT fs.rule, count(DISTINCT cp.commit) FROM cp JOIN fs USING (path) GROUP BY 1""").fetchall())
    total = con.execute(f"SELECT count(DISTINCT commit) FROM read_parquet({_lit(cp)}) WHERE {rel}").fetchone()[0]
    pos = {r: {n: i for i, n in enumerate(ns)} for r, ns in names.items()}
    acc: dict[str, dict[int, list]] = defaultdict(dict)
    for rule, sub, tree, n in rows:
        i = pos.get(rule, {}).get(sub)
        if i is None or tree not in index:
            continue
        acc[rule].setdefault(i, []).extend((index[tree], int(n)))
    totals = con.execute(f"""
        WITH cp AS (SELECT DISTINCT commit, path FROM read_parquet({_lit(cp)}) WHERE {rel}),
        fs AS (SELECT DISTINCT subsystem_rule AS rule, path, unnest(subsystems) AS sub
               FROM {files_sql}
               WHERE subsystem_rule IN ({rules}))
        SELECT fs.rule, fs.sub, count(DISTINCT cp.commit) FROM cp JOIN fs USING (path) GROUP BY ALL""").fetchall()
    tot = {(r, s): int(n) for r, s, n in totals}
    out = {}
    for rule, by_i in acc.items():
        idx = sorted(by_i)
        out[rule] = {"i": idx, "n": [tot.get((rule, names[rule][i]), 0) for i in idx], "t": [by_i[i] for i in idx],
                     "mapped": int(mapped.get(rule, 0))}
    meta = {"patches": int(total or 0), "commit_paths": str(cp.relative_to(run)), "applied": str(tp.relative_to(run))}
    return out, meta


def flow_view(con, run: Path, release: str, names: dict[str, list[str]], files_sql: str | None) -> dict | None:
    """The view data of ``run/patchflow`` (see the module text), or None without the trees table."""
    tp = run / "patchflow" / "trees.parquet"
    if not tp.is_file():
        return None
    cols = _cols(con, tp)
    if not set(NEED) <= set(cols):
        return None
    want = [c for c in ("identity", "affiliation", "tree_id", "parent_tree_id", "level", "patches", "patches_direct",
                        "merges", "signed_merges", "unsigned_merges", "tree_signed", "first_merge_time",
                        "last_merge_time", "files", "sections", "owner_firm", "puller_firm", "same_firm_patches",
                        "same_firm_base", "same_firm_share", "author_firms", "author_top_firm",
                        "author_top_firm_share", "author_firm_shares") if c in cols]
    res = con.execute(f"SELECT {', '.join(chr(34) + c + chr(34) for c in want)} FROM read_parquet({_lit(tp)})")
    rows = [dict(zip(want, v)) for v in res.fetchall()]
    if "identity" in want and rows:
        ident = min(r["identity"] for r in rows if r["identity"] is not None)
        rows = [r for r in rows if r["identity"] == ident]
    by_aff: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_aff[r.get("affiliation") or ""].append(r)
    if not by_aff:
        return None
    first = sorted(by_aff)[0]
    order, edges = tree_graph(by_aff[first])
    index = {n["id"]: i for i, n in enumerate(order)}
    firm_index: dict[str, int] = {}
    aff = {a: firm_stats(rs, index, firm_index) for a, rs in sorted(by_aff.items()) if a}
    subs, src = subsystem_shares(con, run, release, files_sql, names, index)
    return {
        "levels": level_stats(order),
        "nodes": {"id": [n["id"] for n in order], "level": [n["level"] for n in order],
                  "depth": [n["depth"] for n in order], "parent": [n["parent"] for n in order],
                  "patches": [n["patches"] for n in order], "direct": [n["direct"] for n in order],
                  "signed_merges": [n["signed_merges"] for n in order],
                  "unsigned_merges": [n["unsigned_merges"] for n in order],
                  "merges": [n["merges"] for n in order], "signed": [1 if n["signed"] else 0 for n in order],
                  "first": [_day(n["first"]) for n in order], "last": [_day(n["last"]) for n in order],
                  "files": [n["files"] for n in order], "sections": [n["sections"] for n in order]},
        "edges": {"s": [index[e["source"]] for e in edges], "t": [index[e["target"]] for e in edges],
                  "patches": [e["patches"] for e in edges], "signed": [e["signed_merges"] for e in edges],
                  "primary": [1 if e["primary"] else 0 for e in edges]},
        "graph_affiliation": first,
        "firms": list(firm_index),
        "aff": aff,
        "subs": subs,
        "subs_patches": src.get("patches"),
        "sources": {"trees": str(tp.relative_to(run)), **({k: v for k, v in src.items() if k != "patches"})},
    }
