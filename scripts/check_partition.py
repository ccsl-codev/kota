"""Check the maintainers-list adapter against the kernel's scripts/get_maintainer.pl.

For a seeded random sample of the files of a release, compare the lists of every
section that matches a file (get_maintainer.pl reports all of them; --s adds the
subscribers-only lists) with ``MaintainersListAdapter.all_lists``. The most-specific
choice is KOTA's and get_maintainer.pl does not make it, so the check also counts the
files whose ``subsystems`` are not a subset of the get_maintainer.pl lists.

The kernel clone is only read: files come from ``git show`` and ``git ls-tree``, and
get_maintainer.pl runs in a detached worktree under /tmp that is removed at the end.

Usage: check_partition.py [--repo R] [--rev v6.18] [--n 400] [--seed 7]
get_maintainer.pl also prints the maintainers: entries of devicetree YAML files, even with
--no-m; only addresses that are L: lists of MAINTAINERS are kept, so the script prints
only mailing lists, never names or personal addresses.
"""

from __future__ import annotations

import argparse
import random
import re
import subprocess
import sys
from pathlib import Path

from kota.adapters.subsystem import (
    MaintainersListAdapter, MaintainersSectionAdapter, TopDirAdapter, parse_maintainers,
)

DEFAULT_REPO = Path.home() / "Projects/cregit-workspace/corpus-files/torvalds__linux/torvalds__linux-original"
WORKTREE = Path("/tmp/kota-linux-wt")
GM = ["perl", "scripts/get_maintainer.pl", "--email", "--no-m", "--no-r",
      "--l", "--s", "--no-git", "--no-git-fallback", "--no-rolestats",
      "--no-keywords", "-f"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          text=True, check=True).stdout


ADDRESS = re.compile(r"[^\s<>]+@[^\s<>]+")


def gm_lists(wt: Path, f: str, known: set[str]) -> set[str]:
    r = subprocess.run(GM + [f], cwd=wt, capture_output=True, text=True, check=True)
    return {a.lower() for a in ADDRESS.findall(r.stdout)} & known


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=DEFAULT_REPO)
    ap.add_argument("--rev", default="v6.18")
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--counts", action="store_true",
                    help="also count the subsystems of every adapter over all files")
    a = ap.parse_args(argv)

    files = git(a.repo, "ls-tree", "-r", "--name-only", a.rev).splitlines()
    text = git(a.repo, "show", f"{a.rev}:MAINTAINERS")
    adapter = MaintainersListAdapter(text, files=files)
    known = {lst for sec in parse_maintainers(text) for lst in sec.lists}
    sample = random.Random(a.seed).sample(sorted(files), a.n)

    created = not WORKTREE.exists()
    if created:
        git(a.repo, "worktree", "add", "--detach", str(WORKTREE), a.rev)
    try:
        match = differ = not_subset = 0
        for f in sample:
            gm = gm_lists(WORKTREE, f, known)
            ours = set(adapter.all_lists(f))
            if gm == ours:
                match += 1
            else:
                differ += 1
                print("differ:", f, sorted(gm ^ ours))
            if not set(adapter.subsystems(f)) <= gm:
                not_subset += 1
                print("not subset:", f)
    finally:
        if created:
            git(a.repo, "worktree", "remove", str(WORKTREE))
    print(f"rev {a.rev}, files {a.n}, seed {a.seed}, match {match}, differ {differ}, "
          f"most-specific not subset {not_subset}")

    if a.counts:
        for ad in (adapter, MaintainersSectionAdapter(text, files=files), TopDirAdapter(2)):
            subs = {s for f in files for s in ad.subsystems(f)}
            print(f"{ad.name}: {len(subs)} subsystems over {len(files)} files")
    return 1 if differ else 0


if __name__ == "__main__":
    sys.exit(main())
