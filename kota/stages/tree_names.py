"""Readable names for the ``patchflow-tree`` subsystems: the MAINTAINERS section of each tree.

    python -m kota.stages.tree_names v7.3

A subsystem of a ``patchflow-tree`` rule is a maintainer git tree, ``<repo>:<branch>`` (for
example ``$KORG/jic23/iio:iio-for-a``). This stage gives each tree a name, in this order:

1. ``fixed``: ``mainline`` is "Applied by Linus" and ``(no recent patch)`` keeps its id.
2. ``hand``: the tree, or its repository for all its branches, is in ``kota/data/tree_names.csv``
   (columns ``tree``, ``name``, ``reason``). The table is for trees that MAINTAINERS does not
   name, or names wrong; an exact tree id wins over a repository.
3. ``maintainers``: a section of MAINTAINERS at the tag has a ``T:`` line whose repository,
   normalized as the tree ids are (``normalize_repo``), is the tree's repository. Of these
   sections, the name is the title of the one whose ``T:`` branch is the tree's branch, then
   the one whose ``F:`` and ``N:`` patterns (``X:`` taken out) match the most files of the tree
   at any depth, then the first in the file. That section must match at least ``MIN_SHARE`` of
   the tree's files; else the match is not taken.
4. ``none``: no name; the label is the tree id.

When two trees of a rule get the same name, the label adds the branch, ``NAME (branch)``; if the
labels still repeat, it adds the tree id. Writes ``runs/<tag>/patchflow-tree/tree_names.parquet``
(rule, tree, files, name, label, source, section, share, reason). Section titles and tree ids
are public source; no table holds a person.
"""

from __future__ import annotations

import argparse
import csv
import os
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

from kota.adapters.subsystem import NO_RECENT_PATCH, _dir_test, _Matcher, parse_maintainers
from kota.metrics.exact import ratio
from kota.stages.patchflow import MAINLINE, normalize_repo

OUT = "patchflow-tree"
MIN_SHARE = 0.05
NO_PATCH = NO_RECENT_PATCH
FIXED = {MAINLINE: "Applied by Linus", NO_PATCH: NO_PATCH}
HAND_TABLE = Path(__file__).resolve().parent.parent / "data" / "tree_names.csv"
TYPES = {"rule": "VARCHAR", "tree": "VARCHAR", "files": "BIGINT", "name": "VARCHAR", "label": "VARCHAR",
         "source": "VARCHAR", "section": "VARCHAR", "share": "DOUBLE", "reason": "VARCHAR"}


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def parse_t_line(value: str) -> tuple[str, str | None] | None:
    """The (repository, branch) of a ``T:`` value such as ``git git://host/path.git branch``."""
    toks = value.split()
    urls = [i for i, t in enumerate(toks) if "://" in t]
    if not urls:
        return None
    i = urls[-1]
    branch = toks[i + 1].lower() if i + 1 < len(toks) else None
    return normalize_repo(toks[i]), branch


def split_tree(tree: str) -> tuple[str, str | None]:
    repo, sep, branch = tree.rpartition(":")
    if not sep:
        return tree, None
    return repo, branch


def read_hand(path: Path = HAND_TABLE) -> dict[str, tuple[str, str]]:
    if not path.is_file():
        return {}
    with path.open(newline="") as fh:
        return {r["tree"].strip(): (r["name"].strip(), (r.get("reason") or "").strip())
                for r in csv.DictReader(fh) if (r.get("tree") or "").strip() and (r.get("name") or "").strip()}


def name_trees(trees: dict[str, list[str]], maintainers: str, hand: dict[str, tuple[str, str]],
               all_files: list[str] | None = None) -> list[dict]:
    """One row per tree: ``trees`` maps a tree id to the paths of its files."""
    sections = parse_maintainers(maintainers)
    by_repo: dict[str, list[tuple[int, str | None]]] = defaultdict(list)
    for sid, sec in enumerate(sections):
        for tag, value in sec.entries:
            if tag == "T" and (p := parse_t_line(value)):
                by_repo[p[0]].append((sid, p[1]))
    universe = all_files if all_files is not None else sorted({f for fs in trees.values() for f in fs})
    matcher = _Matcher(sections, _dir_test(None, universe))
    depth_cache: dict[str, set[int]] = {}

    def hits(f: str) -> set[int]:
        if f not in depth_cache:
            depth_cache[f] = set(matcher.depths(f))
        return depth_cache[f]

    rows = []
    for tree, files in trees.items():
        repo, branch = split_tree(tree)
        row = {"tree": tree, "files": len(files), "name": None, "source": "none", "section": None,
               "share": None, "reason": None}
        if tree in FIXED:
            row.update(name=FIXED[tree], source="fixed")
        elif tree in hand or repo in hand:
            name, reason = hand.get(tree) or hand[repo]
            row.update(name=name, source="hand", reason=reason or None)
        elif repo in by_repo:
            count = Counter(sid for f in files for sid in hits(f))
            cands = {}
            for sid, b in by_repo[repo]:
                key = (b is not None and b == branch, count.get(sid, 0), -sid)
                cands[sid] = max(cands.get(sid, key), key)
            sid = max(cands, key=cands.get)
            share = count.get(sid, 0) / len(files) if files else 0.0
            n, d = ratio(MIN_SHARE)
            if files and count.get(sid, 0) * d >= n * len(files):
                row.update(name=sections[sid].title, source="maintainers", section=sections[sid].title,
                           share=round(share, 4))
            else:
                row.update(reason=f"best T: section {sections[sid].title!r} matches {share:.0%} of the files")
        rows.append(row)
    return label(rows)


def label(rows: list[dict]) -> list[dict]:
    """Labels that are unique in the rule: the name, then the branch, then the tree id."""
    for r in rows:
        r["label"] = r["name"] or r["tree"]
    seen = Counter(r["label"] for r in rows)
    for r in rows:
        if r["name"] and seen[r["label"]] > 1:
            repo, branch = split_tree(r["tree"])
            r["label"] = f"{r['name']} ({branch or repo})"
    seen = Counter(r["label"] for r in rows)
    for r in rows:
        if r["name"] and seen[r["label"]] > 1:
            r["label"] = f"{r['name']} ({r['tree']})"
    return rows


def build(run_dir: Path, maintainers: str, all_files: list[str] | None = None, *,
          hand: dict[str, tuple[str, str]] | None = None, memory_limit: str = "1GB") -> Path:
    ft = run_dir / OUT / "file_trees.parquet"
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        per_rule: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for rule, tree, path in con.execute(
                f"SELECT rule, tree, path FROM read_parquet({_lit(ft)}) ORDER BY rule, tree, path").fetchall():
            per_rule[rule][tree].append(path)
        hand = read_hand() if hand is None else hand
        out_rows = []
        for rule, trees in sorted(per_rule.items()):
            for r in name_trees(trees, maintainers, hand, all_files):
                out_rows.append({"rule": rule, **r})
        cols = list(TYPES)
        con.execute("CREATE TABLE t (" + ", ".join(f'"{c}" {t}' for c, t in TYPES.items()) + ")")
        if out_rows:
            con.executemany(f"INSERT INTO t VALUES ({', '.join('?' for _ in cols)})",
                            [[r.get(c) for c in cols] for r in out_rows])
        out = run_dir / OUT / "tree_names.parquet"
        tmp = out.with_suffix(".tmp")
        con.execute(f"COPY (SELECT * FROM t ORDER BY rule, files DESC, tree) TO {_lit(tmp)} (FORMAT parquet)")
        os.replace(tmp, out)
        return out
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    from kota.runner import Runner, load_config

    ap = argparse.ArgumentParser(prog="python -m kota.stages.tree_names", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag")
    ap.add_argument("--memory-limit", default="1GB")
    args = ap.parse_args(argv)
    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    text = runner._git("show", f"{runner.commit}:MAINTAINERS")
    files = runner._git("ls-tree", "-r", "--name-only", runner.commit).splitlines()
    out = build(runner.dir, text, files, memory_limit=args.memory_limit)
    con = duckdb.connect()
    for rule, src, n, f in con.execute(
            f"SELECT rule, source, count(*), sum(files) FROM read_parquet({_lit(out)}) GROUP BY ALL ORDER BY ALL").fetchall():
        print(f"{rule}\t{src}\t{n} trees\t{f} files")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
