"""File -> maintainer git tree: the tree that carried most of the patches touching each file.

    python -m kota.stages.patchflow_tree v7.3 --years 2

The window is the releases whose tag commit is at most ``--years`` (default 2, 365-day years)
older than the tag's, the tag included; each release brings the patches of ``<previous
release>..<release>``. For each release the merge walk of ``kota.stages.patchflow``
(``read_commits``, ``read_merges``, ``build_flow``) gives every patch (non-merge commit) its
trees:

* ``top``: the level-1 tree, the tree that Linus pulled; ``mainline`` for a patch applied to
  the mainline directly.
* ``leaf``: the tree that applied the patch (the merge node that holds it).

A file of the tag (the paths of ``tables/files.parquet``) belongs to the tree that carried the
most patches touching it in the window (``read_commits`` takes no renames: a patch counts for
the path it touched). Ties: more patches, then the most recent patch (committer time), then
the tree id. A file that no patch of the window touched goes to the tree that most files of
its folder have, else to ``(no recent patch)`` (``PatchflowTreeAdapter``).

Writes ``runs/<tag>/patchflow-tree/``: ``patches.parquet`` (release, commit, commit_time,
applied_tree, top_tree, path), ``file_trees.parquet`` (rule, path, tree, patches,
patches_total, last_patch_time, source) for the rules ``patchflow-tree-top-<N>y`` and
``patchflow-tree-leaf-<N>y``, and ``stats.json`` with the exact tags of the window. No table
holds a person.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from collections import defaultdict
from pathlib import Path

import duckdb

from kota.adapters.subsystem import PATCHFLOW_TREE_LEVELS, PatchflowTreeAdapter
from kota.releases import version
from kota.stages.patchflow import MAINLINE, _git, build_flow, nodes_of, read_commits, read_merges

WINDOW_YEARS = 2
YEAR_S = 365 * 86400
OUT = "patchflow-tree"


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def rule_name(level: str, years: int) -> str:
    return f"patchflow-tree-{level}-{years}y"


def release_tags(git_dir: Path) -> list[tuple[str, int]]:
    """Every final release tag (no -rc) of the mirror with its commit time, oldest first."""
    out = _git(git_dir, "for-each-ref", "--format=%(refname:short)%00%(*committerdate:unix)%00%(committerdate:unix)",
               "refs/tags/v*").stdout.decode()
    tags = []
    for line in out.splitlines():
        name, peeled, direct = line.split("\x00")
        if version(name) is not None and (peeled or direct):
            tags.append((name, int(peeled or direct)))
    return sorted(tags, key=lambda t: version(t[0]))


def window(tags: list[tuple[str, int]], to: str, years: int) -> list[tuple[str, str]]:
    """The (previous, release) pairs of the releases at most ``years`` older than ``to``."""
    names = [t for t, _ in tags]
    if to not in names:
        raise ValueError(f"{to} is not a release tag of the mirror")
    end = names.index(to)
    when = dict(tags)
    since = when[to] - years * YEAR_S
    pairs = []
    for i in range(end, 0, -1):
        if when[names[i]] < since:
            break
        pairs.append((names[i - 1], names[i]))
    return pairs[::-1]


def release_patches(git_dir: Path, frm: str, to: str) -> list[dict]:
    """One row per patch of ``frm..to`` and touched path, with its applied and top trees."""
    to_sha = _git(git_dir, "rev-parse", f"{to}^{{commit}}").stdout.decode().strip()
    commits = read_commits(git_dir, frm, to_sha)
    merges = read_merges(git_dir, [s for s, c in commits.items() if len(c.parents) > 1])
    root = build_flow(commits, merges, to_sha)
    top: dict[str, str] = {c: MAINLINE for c in root.commits}
    for n in root.children:
        for c in n.flow():
            top[c] = n.tree
    rows = []
    for n in nodes_of(root):
        for c in n.commits:
            cm = commits[c]
            for f in dict.fromkeys(cm.files):
                rows.append({"release": to, "commit": c, "commit_time": cm.ct, "applied_tree": n.tree,
                             "top_tree": top[c], "path": f})
    return rows


def choose_trees(patches: list[dict], level: str, universe: set[str]) -> dict[str, tuple[str, int, int, int]]:
    """path -> (tree, its patches, all patches, last patch time) for the paths of ``universe``."""
    col = "top_tree" if level == "top" else "applied_tree"
    count: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for r in patches:
        if r["path"] in universe:
            c = count[r["path"]][r[col]]
            c[0] += 1
            c[1] = max(c[1], r["commit_time"])
    out = {}
    for p, trees in count.items():
        t, (n, last) = min(trees.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))
        out[p] = (t, n, sum(v[0] for v in trees.values()), last)
    return out


def file_tree_rows(patches: list[dict], universe: set[str], years: int) -> list[dict]:
    rows = []
    for level in PATCHFLOW_TREE_LEVELS:
        rule = rule_name(level, years)
        chosen = choose_trees(patches, level, universe)
        adapter = PatchflowTreeAdapter({p: v[0] for p, v in chosen.items()}, level=level, years=years)
        for p in sorted(universe):
            t, n, total, last = chosen.get(p, (None, 0, 0, None))
            rows.append({"rule": rule, "path": p, "tree": adapter.subsystems(p)[0], "patches": n,
                         "patches_total": total, "last_patch_time": last, "source": adapter.source(p)})
    return rows


def _write(con, rows: list[dict], types: dict[str, str], out: Path) -> None:
    cols = list(types)
    sel = ", ".join(f'unnest(?::{types[c]}[]) AS "{c}"' for c in cols)
    con.execute(f"CREATE OR REPLACE TEMP TABLE kota_pt AS SELECT {sel}", [[r[c] for r in rows] for c in cols])
    tmp = out.parent / f".{out.name}.tmp"
    try:
        con.execute(f"COPY kota_pt TO {_lit(tmp)} (FORMAT parquet, COMPRESSION zstd)")
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    con.execute("DROP TABLE kota_pt")


PATCH_TYPES = {"release": "VARCHAR", "commit": "VARCHAR", "commit_time": "BIGINT", "applied_tree": "VARCHAR",
               "top_tree": "VARCHAR", "path": "VARCHAR"}
TREE_TYPES = {"rule": "VARCHAR", "path": "VARCHAR", "tree": "VARCHAR", "patches": "BIGINT",
              "patches_total": "BIGINT", "last_patch_time": "BIGINT", "source": "VARCHAR"}


def universe_of(run_dir: Path, memory_limit: str) -> set[str]:
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        return {r[0] for r in con.execute(
            f"SELECT DISTINCT path FROM read_parquet({_lit(run_dir / 'tables' / 'files.parquet')})").fetchall()}
    finally:
        con.close()


def build(run_dir: Path, git_dir: Path, tag: str, years: int = WINDOW_YEARS, memory_limit: str = "1GB") -> dict:
    """Write the ``patchflow-tree`` tables of ``tag`` and return the stats."""
    out = run_dir / OUT
    out.mkdir(parents=True, exist_ok=True)
    pairs = window(release_tags(git_dir), tag, years)
    patches: list[dict] = []
    per_release = {}
    for frm, to in pairs:
        rows = release_patches(git_dir, frm, to)
        per_release[to] = {"from": frm, "patches": len({r["commit"] for r in rows}), "rows": len(rows)}
        patches += rows
        print(json.dumps({"release": to, **per_release[to]}), flush=True)
    universe = universe_of(run_dir, memory_limit)
    trees = file_tree_rows(patches, universe, years)
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        _write(con, patches, PATCH_TYPES, out / "patches.parquet")
        _write(con, trees, TREE_TYPES, out / "file_trees.parquet")
    finally:
        con.close()
    rules = {}
    for level in PATCHFLOW_TREE_LEVELS:
        rs = [r for r in trees if r["rule"] == rule_name(level, years)]
        src = defaultdict(int)
        for r in rs:
            src[r["source"]] += 1
        rules[rule_name(level, years)] = {"files": len(rs), "trees": len({r["tree"] for r in rs}), "sources": dict(src)}
    stats = {"tag": tag, "years": years, "window": f"{pairs[0][0]}..{tag}", "releases": [to for _, to in pairs],
             "per_release": per_release, "patches": len({r["commit"] for r in patches}), "rules": rules}
    (out / "stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    return stats


def main(argv: list[str] | None = None) -> int:
    from kota import cost
    from kota.runner import Runner, load_config

    ap = argparse.ArgumentParser(prog="python -m kota.stages.patchflow_tree", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag")
    ap.add_argument("--years", type=int, default=WINDOW_YEARS)
    ap.add_argument("--memory-limit", default="1GB")
    ap.add_argument("--min-available-gb", type=float, default=4.0)
    args = ap.parse_args(argv)
    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    while (avail := runner.system.mem_available_gb()) < args.min_available_gb:
        print(f"MemAvailable {avail:.1f} GB < {args.min_available_gb} GB, waiting", flush=True)
        time.sleep(60)
    settings = {"tag": args.tag, "years": args.years, "memory_limit": args.memory_limit}
    with cost.measure(runner.dir / OUT / "cost", args.tag, "patchflow-tree", settings, out_dir=runner.dir / OUT):
        stats = build(runner.dir, runner.mirror, args.tag, args.years, args.memory_limit)
    print(json.dumps({k: v for k, v in stats.items() if k != "per_release"}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
