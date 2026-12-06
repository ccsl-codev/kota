"""Patch flow into the mainline for one release, as gitdm ``treeplot`` draws it, plus who holds each tree.

    python -m kota.stages.patchflow --from v7.2 --to v7.3

A tree is a git tree pulled toward Linus's tree: a merge whose message names a URL. The rules
follow gitdm ``treeplot`` (git://git.lwn.net/gitdm.git, commit 78325cc):

* A merge names an external tree when a message line matches ``ExtMerge`` (patterns.py:45);
  a line matching ``IntMerge`` or ``IntMerge2`` (patterns.py:46-48), or no match at all, makes
  it internal (treeplot:57-79). The first matching line decides.
* The repository is the URL without its scheme; a git.kernel.org URL is ``$KORG/<owner>/<repo>``
  (treeplot:37-44). Added: a gitolite.kernel.org URL (the push address of the same trees) is
  ``$KORG/...`` too.
* The commits of an internal merge, and the trees it merged, belong to the tree it sits in
  (``zorch_internals``, treeplot:162-171).
* What flows out of a tree is its own commits plus what flowed into it (``count_commits``,
  treeplot:176-180); edges join a tree to the tree that pulled it (``tree_stats``,
  treeplot:188-199), and a tree is signed when any of its merges is (treeplot:195-196).

Rules added here:

* Which merge brought a commit: the merge whose non-first parents reach it before its first
  parent does. Merges are taken oldest first along each first-parent chain, depth first.
  treeplot asks ``git describe --contains`` (treeplot:118-156), which takes the shortest name
  from a tag and so can name a different path when a commit is reachable through several merges.
* The tree id is the repository plus the branch or tag of the merge message, with e-mail
  addresses, commit ids, versions, release candidates, dates and sequence numbers taken out
  (``normalize_ref``); treeplot keys
  on the repository alone, which is kept in the ``repo`` column. A trailing ``.git`` or ``/`` of
  the URL is dropped.
* A merge of a tree into the same tree id is internal.
* ``patches`` counts non-merge commits only; ``treeplot_count`` adds one per external merge, as
  treeplot does (treeplot:177).
* A merge is signed when a ``mergetag`` header holds a PGP or SSH signature block (treeplot
  takes any ``gpg:`` line of ``git log --show-signature``, treeplot:62-64).
* The puller of a merge is its committer. The owner is the tagger of the merged tag, else the
  committer of the merged head, else the merge author. A tree row takes the puller and owner
  that carried most of its patches. The mainline is owned by the committer of ``--to``.
* Firms come from the affiliation adapter, as in every other stage: orgdb 4.9 gives a
  kernel.org address to the Linux Foundation, and so does this stage by default (the
  author's choice of 2026-12-04). ``owner_firm`` and ``owner_firm_email`` are then equal.
* Option ``--korg-reassign`` (``korg_reassign=True``), off by default: a kernel.org address
  counts as a maintainer account, not an employer. The firm of a person seen with one is the
  firm of most of that person's author and committer commits of the ``HISTORY_YEARS`` before
  ``--to``, other addresses only (``person_firms``); with none, it is ``unknown``.
  ``owner_firm_email`` keeps the e-mail's firm. This applies to authors, pullers and owners.
* ``same_firm`` counts patches whose author firm is the owner firm of the merge they flowed
  out by; it is empty when that firm is one of ``NON_FIRMS``.

Tables in ``runs/<to>/patchflow/`` (``runs/<to>/patchflow/korg-reassign/`` with
``--korg-reassign``): ``trees``, ``merges``, ``tree_patches``, ``authority``;
``patchflow-<to>.svg`` and ``patchflow-<to>.json``. Persons are pseudonyms; no table holds a
name or e-mail.
"""

from __future__ import annotations

import html
import json
import math
import os
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from kota.adapters.affiliation import email_domain
from kota.adapters.base import NON_FIRMS, UNKNOWN, AffiliationAdapter, IdentityAdapter, SubsystemAdapter
from kota.metrics.core import effective_holders, elephant_factor, hhi, truck_factor
from kota.stages.history import _unquote
from kota.stages.measure import ALL, LAYERS, _lit

MAINLINE = "mainline"
SECTION_RULE = "maintainers-section"
ADAPTIVE_RULE = "adaptive-dir-50k-2m"
CODE_ATTRIBUTION = "cregit-tokens"
HOPS = ("applied", "top")
TABLES = ("trees", "merges", "tree_patches", "authority")
RELAY_DOMAINS = frozenset({"kernel.org"})
HISTORY_YEARS = 3
AUTHOR_FIRMS = 5

EXT_MERGE = re.compile(r"^ +Merge( (branch|branches|tag|tags) .* of)? ([^ ]+:[^ ]+)( into .*)?$")
INT_MERGE = re.compile(r"(Merge|Pull) .* into .*$")
INT_MERGE2 = re.compile(r"^ +Merge .*$")
_REF = re.compile(r"^Merge (?:branch|branches|tag|tags) '([^']*)'")
_DATE = re.compile(r"(?<![0-9])(?:\d{4}-\d{2}-\d{2}(?:-\d{2}){0,2}|\d{8})(?![0-9])")
_VERSION = re.compile(r"(?<![a-z0-9])v?\d+\.\d+(?:\.\d+)?(?:-?rc\d+)?(?![0-9])|(?<![a-z0-9])rc\d+(?![0-9])")
_EMAIL = re.compile(r"[^\s'/]+@[^\s'/]+")
_HASH = re.compile(r"(?<![0-9a-z])(?=[0-9a-f]*[a-f])[0-9a-f]{10,40}(?![0-9a-z])")
_SEP = re.compile(r"[-_./]{2,}")
_TRAIL_NUM = re.compile(r"(?:[-_.]\d+)+$")
_SIG = (b"-----BEGIN PGP SIGNATURE-----", b"-----BEGIN SSH SIGNATURE-----")
_PERSON = re.compile(rb"^(.*?) <([^>]*)> (\d+) [-+]\d{4}$")
_GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "gc.auto",
            "GIT_CONFIG_VALUE_0": "0"}


# ---------------------------------------------------------------- treeplot rules


def classify(message: str) -> str | None:
    """The tree URL of a merge message, or None for an internal merge (treeplot:57-79)."""
    for line in message.split("\n"):
        line = "    " + line
        m = EXT_MERGE.search(line)
        if m:
            return m.group(3)
        if INT_MERGE.search(line) or INT_MERGE2.search(line):
            return None
    return None


def normalize_repo(url: str) -> str:
    """treeplot ``normalize_tree`` (treeplot:37-44), without a trailing ``.git`` or ``/``."""
    i = url.find("://")
    if i > 0:
        url = url[i + 3:]
    url = url.rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    if "git.kernel.org" in url or url.startswith("gitolite.kernel.org"):
        s = url.split("/")
        return f"$KORG/{s[-2]}/{s[-1]}"
    return url


def normalize_ref(ref: str) -> str:
    """A branch or tag name without e-mail addresses, commit ids, versions, rc numbers, dates and
    trailing sequence numbers."""
    r = ref.strip().lower()
    if r.startswith("tags/"):
        r = r[5:]
    r = _EMAIL.sub("-", r)
    r = _HASH.sub("-", r)
    r = _DATE.sub("-", r)
    r = _VERSION.sub("-", r)
    r = _SEP.sub("-", r)
    r = _TRAIL_NUM.sub("", r.strip("-_./"))
    r = r.strip("-_./")
    for suffix in ("-final", "-for", "_for"):
        if r.endswith(suffix) and len(r) > len(suffix):
            r = r[: -len(suffix)]
    return r or "(default)"


def merge_ref(message: str) -> str:
    m = _REF.match(message.split("\n", 1)[0])
    return m.group(1) if m else ""


# ---------------------------------------------------------------- reading git


@dataclass
class Commit:
    sha: str
    parents: list[str]
    an: str
    ae: str
    at: int
    cn: str
    ce: str
    ct: int
    files: list[str] = field(default_factory=list)


@dataclass
class MergeInfo:
    message: str = ""
    signed: bool = False
    tag: str | None = None
    tagger: tuple[str, str] | None = None


def _git(git_dir: Path, *args: str, **kw) -> subprocess.CompletedProcess:
    env = {**os.environ, **_GIT_ENV}
    return subprocess.run(["git", "--git-dir", str(git_dir), *args], check=True, capture_output=True,
                          env=env, **kw)


def read_commits(git_dir: Path, frm: str, to: str) -> dict[str, Commit]:
    """Every commit of ``frm..to`` with its parents, people and touched paths (merges: none)."""
    fmt = "%x1e%H%x00%P%x00%an%x00%ae%x00%at%x00%cn%x00%ce%x00%ct"
    out = _git(git_dir, "-c", "core.quotePath=true", "log", "--no-mailmap", "--no-renames",
               "--name-only", f"--format={fmt}", f"{frm}..{to}").stdout.decode("utf-8", "replace")
    commits: dict[str, Commit] = {}
    for rec in out.split("\x1e")[1:]:
        head, _, rest = rec.partition("\n")
        sha, parents, an, ae, at, cn, ce, ct = head.split("\x00")
        files = [_unquote(p) for p in rest.split("\n") if p]
        commits[sha] = Commit(sha, parents.split(), an, ae, int(at), cn, ce, int(ct), files)
    return commits


def read_history(git_dir: Path, to: str, since: int) -> list[tuple[str, str]]:
    """One (name, e-mail) per commit and role (author, committer) of the commits of ``to`` since ``since``."""
    out = _git(git_dir, "log", "--no-mailmap", f"--since={since}", "--format=%an%x00%ae%x00%cn%x00%ce",
               to).stdout.decode("utf-8", "replace")
    pairs = []
    for line in out.split("\n"):
        if line:
            an, ae, cn, ce = line.split("\x00")
            pairs += [(an, ae), (cn, ce)]
    return pairs


def parse_merge(raw: bytes) -> MergeInfo:
    """Message, mergetag signature, tag name and tagger of a raw merge commit object."""
    head, _, body = raw.partition(b"\n\n")
    info = MergeInfo(message=body.decode("utf-8", "replace"))
    tags: list[list[bytes]] = []
    cur: list[bytes] | None = None
    for line in head.split(b"\n"):
        if line.startswith(b"mergetag "):
            cur = [line[9:]]
            tags.append(cur)
        elif line.startswith(b" ") and cur is not None:
            cur.append(line[1:])
        else:
            cur = None
    for lines in tags:
        text = b"\n".join(lines)
        info.signed = info.signed or any(s in text for s in _SIG)
        for line in lines:
            if line.startswith(b"tag ") and info.tag is None:
                info.tag = line[4:].decode("utf-8", "replace")
            elif line.startswith(b"tagger ") and info.tagger is None:
                m = _PERSON.match(line[7:])
                if m:
                    info.tagger = (m.group(1).decode("utf-8", "replace"), m.group(2).decode("utf-8", "replace"))
    return info


def read_merges(git_dir: Path, shas: Sequence[str]) -> dict[str, MergeInfo]:
    if not shas:
        return {}
    env = {**os.environ, **_GIT_ENV}
    p = subprocess.run(["git", "--git-dir", str(git_dir), "cat-file", "--batch"], check=True,
                       capture_output=True, env=env, input=("\n".join(shas) + "\n").encode())
    out, pos, res = p.stdout, 0, {}
    for sha in shas:
        nl = out.index(b"\n", pos)
        _, _, size = out[pos:nl].split(b" ")
        start = nl + 1
        res[sha] = parse_merge(out[start:start + int(size)])
        pos = start + int(size) + 1
    return res


# ---------------------------------------------------------------- the flow


@dataclass
class Node:
    """A merge of an external tree (or the mainline): what it brought in and the trees below it."""

    sha: str
    tree: str
    repo: str
    ref: str
    depth: int
    parent: Node | None
    signed: bool = False
    puller: tuple[str, str] | None = None
    owner: tuple[str, str] | None = None
    owner_source: str = ""
    when: int = 0
    commits: list[str] = field(default_factory=list)
    children: list[Node] = field(default_factory=list)

    def flow(self) -> list[str]:
        """Every patch that flowed out of this node: its own and its children's."""
        out = list(self.commits)
        for c in self.children:
            out += c.flow()
        return out


def build_flow(commits: dict[str, Commit], merges: dict[str, MergeInfo], to_sha: str) -> Node:
    """The merge tree of ``commits`` under the mainline node."""
    tip = commits[to_sha]
    root = Node(to_sha, MAINLINE, MAINLINE, "", 0, None, signed=True, owner=(tip.cn, tip.ce),
                puller=(tip.cn, tip.ce), owner_source="committer-of-to", when=tip.ct)
    claimed: set[str] = set()

    def walk(start: str, node: Node) -> None:
        chain: list[str] = []
        c: str | None = start
        while c is not None and c in commits and c not in claimed:
            claimed.add(c)
            chain.append(c)
            ps = commits[c].parents
            c = ps[0] if ps else None
        for sha in reversed(chain):
            cm = commits[sha]
            if len(cm.parents) < 2:
                node.commits.append(sha)
                continue
            info = merges[sha]
            url = classify(info.message)
            target = node
            if url is not None:
                repo = normalize_repo(url)
                ref = normalize_ref(info.tag or merge_ref(info.message))
                tree = f"{repo}:{ref}"
                if tree != node.tree:
                    if info.tagger:
                        owner, src = info.tagger, "tagger"
                    elif cm.parents[1] in commits:
                        h = commits[cm.parents[1]]
                        owner, src = (h.cn, h.ce), "head-committer"
                    else:
                        owner, src = (cm.an, cm.ae), "merge-author"
                    target = Node(sha, tree, repo, ref, node.depth + 1, node, signed=info.signed,
                                  puller=(cm.cn, cm.ce), owner=owner, owner_source=src, when=cm.ct)
                    node.children.append(target)
            for p in cm.parents[1:]:
                walk(p, target)

    walk(to_sha, root)
    missing = set(commits) - claimed
    if missing:
        raise RuntimeError(f"{len(missing)} commits of the range were not reached from {to_sha}")
    return root


def nodes_of(root: Node) -> list[Node]:
    out, stack = [], [root]
    while stack:
        n = stack.pop()
        out.append(n)
        stack.extend(reversed(n.children))
    return out


# ---------------------------------------------------------------- measures


def person_firms(history: Counter, identity: IdentityAdapter, aff: AffiliationAdapter, pid=None) -> dict[str, str]:
    """The firm of each person: the one of most of their ``history`` commits, leaving out the
    ``RELAY_DOMAINS`` e-mails and ``NON_FIRMS``. Used for the people who sign with a relay address."""
    pid = pid or (lambda p: identity.person(*p))
    votes: dict[str, Counter] = defaultdict(Counter)
    for p, n in history.items():
        if email_domain(p[1]) in RELAY_DOMAINS:
            continue
        f = aff.organization(p[1])
        if f not in NON_FIRMS:
            votes[pid(p)][f] += n
    return {h: max(c, key=lambda f: (c[f], f)) for h, c in votes.items()}


def _conc(holders: Counter, layer: str) -> dict:
    exclude = LAYERS[layer]
    kept = {h: v for h, v in holders.items() if h not in exclude and v}
    total = sum(kept.values())
    top = max(kept, key=lambda h: (kept[h], h)) if kept else None
    return {"holders": len(kept), "kept": total, "top": top, "top_share": kept[top] / total if top else None,
            "hhi": hhi(holders, exclude) if total else None,
            "effective": effective_holders(holders, exclude) if total else None,
            "elephant": elephant_factor(holders, exclude=exclude) if total else None}


def _shares(holders: dict[str, float]) -> dict[str, float]:
    kept = {h: v for h, v in holders.items() if h not in NON_FIRMS and v > 0}
    total = sum(kept.values())
    return {h: v / total for h, v in kept.items()} if total else {}


def alignment(code: dict[str, float], owners: dict[str, float]) -> dict:
    """How far the firms that hold the code are the firms that own the trees carrying its patches."""
    a, b = _shares(code), _shares(owners)
    if not a or not b:
        return {"overlap": None, "cosine": None, "top_code_firm": max(a, key=a.get) if a else None,
                "top_owner_firm": max(b, key=b.get) if b else None, "top_match": None,
                "code_share_of_owner_firms": None, "owner_share_of_code_firms": None}
    ta, tb = max(a, key=lambda h: (a[h], h)), max(b, key=lambda h: (b[h], h))
    dot = sum(a[h] * b.get(h, 0.0) for h in a)
    norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return {"overlap": sum(min(a[h], b.get(h, 0.0)) for h in a), "cosine": dot / norm if norm else None,
            "top_code_firm": ta, "top_owner_firm": tb, "top_match": ta == tb,
            "code_share_of_owner_firms": sum(v for h, v in a.items() if h in b),
            "owner_share_of_code_firms": sum(v for h, v in b.items() if h in a)}


def _write(con, rows: list[dict], types: dict[str, str], out: Path) -> int:
    if not rows:
        return 0
    cols = list(types)
    sel = ", ".join(f"unnest(?::{types[c]}[]) AS \"{c}\"" for c in cols)
    con.execute(f"CREATE OR REPLACE TEMP TABLE kota_pf AS SELECT {sel}", [[r.get(c) for r in rows] for c in cols])
    tmp = out.parent / f".{out.name}.tmp"
    try:
        con.execute(f"COPY kota_pf TO {_lit(tmp)} (FORMAT parquet, COMPRESSION zstd)")
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    con.execute("DROP TABLE kota_pf")
    return len(rows)


def _type(v) -> str:
    return {bool: "BOOLEAN", int: "BIGINT", float: "DOUBLE"}.get(type(v), "VARCHAR")


def _types(rows: list[dict]) -> dict[str, str]:
    types: dict[str, str] = {}
    for r in rows:
        for c, v in r.items():
            if c not in types or (types[c] is None and v is not None):
                types[c] = None if v is None else _type(v)
    return {c: t or "VARCHAR" for c, t in types.items()}


def patch_flow(
    *,
    release: str,
    commits: dict[str, Commit],
    merges: dict[str, MergeInfo],
    to_sha: str,
    identity: IdentityAdapter,
    affiliations: Sequence[AffiliationAdapter],
    sections: SubsystemAdapter,
    adaptive: SubsystemAdapter | None,
    code_holders: dict[tuple[str, str], dict[str, float]] | None,
    out_dir: str | os.PathLike,
    memory_limit: str = "1GB",
    history: Iterable[tuple[str, str]] | None = None,
    korg_reassign: bool = False,
) -> dict:
    """Write the ``TABLES`` to ``out_dir`` and return the flow, the row counts and kernel figures.

    ``code_holders`` maps (affiliation, maintainers-section subsystem) to firm -> code units.
    ``history`` holds one (name, e-mail) per commit and role for ``person_firms``; the range
    commits when None. It is read only with ``korg_reassign``; without it every firm is the
    affiliation adapter's firm of the e-mail.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    root = build_flow(commits, merges, to_sha)
    nodes = nodes_of(root)
    applied: dict[str, Node] = {c: n for n in nodes for c in n.commits}
    top_of: dict[str, Node] = {}
    for n in root.children:
        for c in n.flow():
            top_of[c] = n
    for c in root.commits:
        top_of[c] = root
    person: dict[tuple[str, str], str] = {}

    def pid(p: tuple[str, str] | None) -> str | None:
        if p is None:
            return None
        if p not in person:
            person[p] = identity.person(*p)
        return person[p]

    sec_of: dict[str, list[str]] = {}
    ada_of: dict[str, list[str]] = {}
    for c in commits.values():
        for f in c.files:
            if f not in sec_of:
                sec_of[f] = list(dict.fromkeys(sections.subsystems(f)))
                ada_of[f] = list(dict.fromkeys(adaptive.subsystems(f))) if adaptive else []
    patch_secs = {s: list(dict.fromkeys(x for f in c.files for x in sec_of[f]))
                  for s, c in commits.items() if len(c.parents) < 2}
    patch_ada = {s: list(dict.fromkeys(x for f in c.files for x in ada_of[f]))
                 for s, c in commits.items() if len(c.parents) < 2}
    signed_tree = defaultdict(bool)
    for n in nodes:
        signed_tree[n.tree] |= n.signed

    groups: dict[tuple[str, str | None], list[Node]] = defaultdict(list)
    for n in nodes:
        groups[(n.tree, n.parent.tree if n.parent else None)].append(n)

    keys = {"release": release, "identity": identity.name}
    tables: dict[str, list[dict]] = {t: [] for t in TABLES}
    kernel: dict[str, dict] = {}
    for n in nodes:
        if n is root:
            continue
        flow = n.flow()
        tables["merges"].append({
            **keys, "merge": n.sha, "tree_id": n.tree, "repo": n.repo, "ref": n.ref,
            "parent_tree_id": n.parent.tree, "parent_merge": n.parent.sha if n.parent is not root else None,
            "level": n.depth, "merge_time": n.when, "signed": n.signed, "puller": pid(n.puller),
            "owner": pid(n.owner), "owner_source": n.owner_source, "patches": len(flow),
            "patches_direct": len(n.commits), "subtrees": len(n.children)})
    for (tree, parent), ns in groups.items():
        for n in ns:
            for c in n.flow():
                tables["tree_patches"].append({**keys, "tree_id": tree, "parent_tree_id": parent,
                                               "level": n.depth, "merge": n.sha if n is not root else None,
                                               "commit": c, "direct": c in n.commits,
                                               "author": pid((commits[c].an, commits[c].ae)),
                                               "author_time": commits[c].at})
    if korg_reassign:
        if history is None:
            history = [p for c in commits.values() for p in ((c.an, c.ae), (c.cn, c.ce))]
        history = Counter(history)
    for aff in affiliations:
        firm: dict[str, str] = {}
        relay_firm = person_firms(history, identity, aff, pid) if korg_reassign else {}

        def org_email(p: tuple[str, str] | None) -> str | None:
            if p is None:
                return None
            if p[1] not in firm:
                firm[p[1]] = aff.organization(p[1])
            return firm[p[1]]

        def org(p: tuple[str, str] | None) -> str | None:
            if korg_reassign and p is not None and email_domain(p[1]) in RELAY_DOMAINS:
                return relay_firm.get(pid(p), UNKNOWN)
            return org_email(p)

        same_total = same_kept = 0
        for (tree, parent), ns in groups.items():
            flow = [(c, n) for n in ns for c in n.flow()]
            direct = sum(len(n.commits) for n in ns)
            puller, owner = Counter(), Counter()
            authors, firms = Counter(), Counter()
            files, secs, adas = set(), Counter(), Counter()
            same = same_n = 0
            for c, n in flow:
                cm = commits[c]
                puller[n.puller] += 1
                owner[n.owner] += 1
                authors[pid((cm.an, cm.ae))] += 1
                af = org((cm.an, cm.ae))
                firms[af] += 1
                of = org(n.owner)
                if of not in NON_FIRMS:
                    same_n += 1
                    same += af == of
                files.update(cm.files)
                secs.update(patch_secs[c])
                adas.update(patch_ada[c])
            if tree != MAINLINE:
                same_total += same_n
                same_kept += same
            top_p = max(puller, key=lambda p: (puller[p], p or ("", ""))) if puller else ns[0].puller
            top_o = max(owner, key=lambda p: (owner[p], p or ("", ""))) if owner else ns[0].owner
            pc, fc = _conc(authors, "person"), _conc(firms, "firm")
            n0 = len(flow)
            ts = sorted(secs.items(), key=lambda kv: (-kv[1], kv[0]))
            ta = sorted(adas.items(), key=lambda kv: (-kv[1], kv[0]))
            tables["trees"].append({
                **keys, "affiliation": aff.name, "tree_id": tree, "repo": ns[0].repo, "ref": ns[0].ref,
                "parent_tree_id": parent, "level": min(n.depth for n in ns), "merges": len(ns) if parent else 0,
                "patches": n0, "patches_direct": direct,
                "treeplot_count": n0 + sum(len(nodes_of(n)) for n in ns) if parent else n0,
                "signed_merges": sum(n.signed for n in ns) if parent else 0,
                "unsigned_merges": sum(not n.signed for n in ns) if parent else 0,
                "tree_signed": signed_tree[tree],
                "first_merge_time": min(n.when for n in ns), "last_merge_time": max(n.when for n in ns),
                "puller": pid(top_p), "puller_firm": org(top_p),
                "owner": pid(top_o), "owner_firm": org(top_o), "owner_firm_email": org_email(top_o),
                "owner_source": Counter(n.owner_source for n in ns).most_common(1)[0][0],
                "owners": len({pid(n.owner) for n in ns}),
                "authors": pc["holders"], "author_top_share": pc["top_share"], "author_hhi": pc["hhi"],
                "author_effective": pc["effective"], "author_elephant_factor": pc["elephant"],
                "author_firms": fc["holders"], "author_firm_patches": fc["kept"], "author_top_firm": fc["top"],
                "author_top_firm_share": fc["top_share"], "author_firm_hhi": fc["hhi"],
                "author_firm_effective": fc["effective"], "author_firm_elephant_factor": fc["elephant"],
                "author_firm_shares": json.dumps([{"firm": f, "patches": v} for f, v in sorted(
                    firms.items(), key=lambda kv: (-kv[1], str(kv[0])))[:AUTHOR_FIRMS]]),
                "same_firm_patches": same if same_n else None, "same_firm_base": same_n,
                "same_firm_share": same / same_n if same_n else None,
                "files": len(files), "sections": len(secs),
                "top_section": ts[0][0] if ts else None, "top_section_share": ts[0][1] / n0 if ts and n0 else None,
                "adaptive_subsystems": len(adas), "top_adaptive": ta[0][0] if ta else None,
                "top_adaptive_share": ta[0][1] / n0 if ta and n0 else None})

        # authority: per maintainers-section subsystem, the trees that carried its patches and their owners
        by_sec: dict[str, list[str]] = defaultdict(list)
        for c, ss in patch_secs.items():
            for s in ss:
                by_sec[s].append(c)
            by_sec[ALL].append(c)
        for s, cs in by_sec.items():
            for hop in HOPS:
                carrier = applied if hop == "applied" else top_of
                trees = Counter(carrier[c].tree for c in cs)
                n_cs = len(cs)
                tree_list = [{"tree_id": t, "patches": v, "share": v / n_cs}
                             for t, v in sorted(trees.items(), key=lambda kv: (-kv[1], kv[0]))]
                for layer in ("person", "firm"):
                    holder = (lambda c: pid(carrier[c].owner)) if layer == "person" else \
                             (lambda c: org(carrier[c].owner))
                    holders = Counter(holder(c) for c in cs)
                    fh: dict[str, Counter] = defaultdict(Counter)
                    for c in cs:
                        h = holder(c)
                        for f in commits[c].files:
                            if s == ALL or s in sec_of[f]:
                                fh[f][h] += 1
                    conc = _conc(holders, layer)
                    tf, _ = truck_factor(fh, exclude=LAYERS[layer]) if conc["kept"] else (None, [])
                    row = {**keys, "affiliation": aff.name, "subsystem_rule": SECTION_RULE, "subsystem": s,
                           "hop": hop, "layer": layer, "patches": n_cs, "trees": len(trees),
                           "top_tree": tree_list[0]["tree_id"], "top_tree_share": tree_list[0]["share"],
                           "tree_shares": json.dumps(tree_list[:50]),
                           "holders": conc["holders"], "holder_patches": conc["kept"], "top_holder": conc["top"],
                           "top_share": conc["top_share"], "truck_factor": tf, "elephant_factor": conc["elephant"],
                           "hhi": conc["hhi"], "effective_holders": conc["effective"],
                           "owner_shares": json.dumps([{"holder": h, "patches": v} for h, v in
                                                       sorted(holders.items(), key=lambda kv: (-kv[1], str(kv[0])))[:50]])}
                    if layer == "firm":
                        code = (code_holders or {}).get((aff.name, s), {})
                        row.update(alignment(code, dict(holders)))
                        base = [(org((commits[c].an, commits[c].ae)), org(carrier[c].owner)) for c in cs
                                if carrier[c] is not root and org(carrier[c].owner) not in NON_FIRMS]
                        row["same_firm_base"] = len(base)
                        row["same_firm_share"] = sum(a == o for a, o in base) / len(base) if base else None
                    tables["authority"].append(row)
        owners = {n.owner for n in nodes if n is not root}
        relay = [o for o in owners if email_domain(o[1]) in RELAY_DOMAINS]
        kernel[aff.name] = {"same_firm_share_rows": same_kept / same_total if same_total else None,
                            "same_firm_base_rows": same_total, "owners": len(owners), "owners_relay_email": len(relay),
                            "korg_reassign": korg_reassign,
                            "owners_relay_resolved": sum(pid(o) in relay_firm for o in relay) if korg_reassign else None}
    con = duckdb.connect()
    counts = {}
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        for t in TABLES:
            counts[t] = _write(con, tables[t], _types(tables[t]), out_dir / f"{t}.parquet")
    finally:
        con.close()
    for a in kernel:
        for hop in HOPS:
            for r in tables["authority"]:
                if r["affiliation"] == a and r["subsystem"] == ALL and r["hop"] == hop:
                    kernel[a][f"{hop}_{r['layer']}"] = {k: r.get(k) for k in (
                        "holders", "truck_factor", "elephant_factor", "hhi", "effective_holders", "top_share",
                        "top_holder", "overlap", "cosine", "top_match", "code_share_of_owner_firms",
                        "same_firm_share", "same_firm_base")}
    return {"root": root, "tables": tables, "rows": counts, "kernel": kernel}


# ---------------------------------------------------------------- the diagram


def flow_graph(trees: list[dict]) -> dict:
    """Nodes (one per tree) and edges (tree -> the tree that pulled it) of one affiliation's rows."""
    nodes: dict[str, dict] = {}
    edges = []
    for r in trees:
        t = r["tree_id"]
        n = nodes.setdefault(t, {"id": t, "repo": r["repo"], "ref": r["ref"], "level": r["level"], "patches": 0,
                                 "patches_direct": 0, "signed_merges": 0, "unsigned_merges": 0,
                                 "signed": r["tree_signed"]})
        n["level"] = min(n["level"], r["level"])
        for k in ("patches", "patches_direct", "signed_merges", "unsigned_merges"):
            n[k] += r[k]
        if r["parent_tree_id"] is not None:
            edges.append({"source": t, "target": r["parent_tree_id"], "patches": r["patches"],
                          "level": r["level"], "signed_merges": r["signed_merges"]})
    return {"nodes": sorted(nodes.values(), key=lambda n: (n["level"], -n["patches"], n["id"])),
            "edges": sorted(edges, key=lambda e: (e["level"], -e["patches"], e["source"]))}


def placements(graph: dict) -> list[tuple[int, str, int]]:
    """(depth, tree, patches on the edge) in depth-first order, skipping trees already on the path
    (treeplot ``GV_out_node``, treeplot:328-339)."""
    kids: dict[str, list[dict]] = defaultdict(list)
    for e in graph["edges"]:
        kids[e["target"]].append(e)
    total = next((n["patches"] for n in graph["nodes"] if n["id"] == MAINLINE), 0)
    out = [(0, MAINLINE, total)]

    def rec(t: str, depth: int, path: tuple[str, ...]) -> None:
        for e in sorted(kids.get(t, []), key=lambda e: (-e["patches"], e["source"])):
            if e["source"] in path:
                continue
            out.append((depth + 1, e["source"], e["patches"]))
            rec(e["source"], depth + 1, path + (e["source"],))

    rec(MAINLINE, 0, (MAINLINE,))
    return out


def _label(t: str) -> str:
    return t if len(t) <= 46 else t[:22] + "..." + t[-21:]


def render_svg(graph: dict, title: str, subtitle: str) -> str:
    """A layered top-down tree: the mainline on top, its trees in depth-first columns below."""
    place = placements(graph)
    signed = {n["id"]: n["signed"] for n in graph["nodes"]}
    direct = next((n["patches_direct"] for n in graph["nodes"] if n["id"] == MAINLINE), 0)
    rows = place[1:]
    blocks: list[list[tuple[int, str, int]]] = []
    for d, t, p in rows:
        if d == 1 or not blocks:
            blocks.append([])
        blocks[-1].append((d, t, p))
    n_cols = max(1, min(5, math.ceil(len(rows) / 40)))
    per_col = math.ceil(len(rows) / n_cols)
    cols: list[list[list[tuple[int, str, int]]]] = [[]]
    for b in blocks:
        if cols[-1] and len(cols) < n_cols and sum(len(x) for x in cols[-1]) + len(b) / 2 > per_col:
            cols.append([])
        cols[-1].append(b)
    rh, bw, bh, ind = 24, 330, 20, 26
    maxd = max((d for d, _, _ in rows), default=1)
    colw = bw + ind * maxd + 40
    top = 150
    width = max(len(cols) * colw + 40, 900)
    height = top + max((sum(len(b) for b in c) for c in cols), default=0) * rh + 60
    big = max((p for d, t, p in rows), default=1) or 1
    red, black, blue = "#b3261e", "#1f1f1f", "#1a4f9c"
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
         f'viewBox="0 0 {width} {height}" font-family="DejaVu Sans, Helvetica, Arial, sans-serif">',
         f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
         f'<text x="20" y="30" font-size="20" font-weight="bold">{html.escape(title)}</text>',
         f'<text x="20" y="52" font-size="13" fill="#444">{html.escape(subtitle)}</text>']
    lx = 20
    for i, (col, txt) in enumerate(((black, "tree with at least one signed merge"),
                                    (red, "tree with no signed merge in the range"))):
        x = lx + i * 330
        s.append(f'<rect x="{x}" y="66" width="26" height="14" fill="{"#fdecea" if col == red else "#f4f4f4"}" '
                 f'stroke="{col}" stroke-width="1.5"/><text x="{x + 34}" y="78" font-size="12" fill="{col}">{txt}</text>')
    s.append(f'<text x="{lx + 660}" y="78" font-size="12" fill="#444">number = patches (non-merge commits) '
             'flowing out of the tree; bar = share of the largest tree; lines = pulls toward the parent tree</text>')
    mw = min(width - 40, 520)
    s.append(f'<rect x="20" y="92" width="{mw}" height="26" rx="4" fill="#e8eef8" stroke="{blue}" stroke-width="2.5"/>'
             f'<text x="32" y="110" font-size="15" font-weight="bold" fill="{blue}">mainline (Linus)</text>'
             f'<text x="{20 + mw - 10}" y="110" font-size="14" text-anchor="end" fill="{blue}">'
             f'{place[0][2]} patches, {direct} applied directly</text>')
    bus = 132
    s.append(f'<line x1="32" y1="118" x2="32" y2="{bus}" stroke="{blue}" stroke-width="2"/>')
    s.append(f'<line x1="32" y1="{bus}" x2="{20 + (len(cols) - 1) * colw + 12}" y2="{bus}" stroke="{blue}" stroke-width="2"/>')
    for ci, col in enumerate(cols):
        x0 = 20 + ci * colw
        y = top
        stack: list[tuple[int, float, float]] = [(0, x0 + 12, bus)]
        for b in col:
            for d, t, p in b:
                while stack and stack[-1][0] >= d:
                    stack.pop()
                px, py = stack[-1][1], stack[-1][2]
                bx = x0 + ind * (d - 1) + 20
                cy = y + bh / 2
                c = black if signed.get(t, False) else red
                s.append(f'<path d="M{px} {py} V{cy} H{bx}" fill="none" stroke="{c}" stroke-width="1.2" opacity="0.8"/>')
                fill = "#f4f4f4" if c == black else "#fdecea"
                s.append(f'<rect x="{bx}" y="{y}" width="{bw}" height="{bh}" rx="3" fill="{fill}" stroke="{c}" stroke-width="1.2"/>')
                bar = max(1.0, (bw - 4) * p / big)
                s.append(f'<rect x="{bx + 2}" y="{y + bh - 4}" width="{bar:.1f}" height="2.5" fill="{c}" opacity="0.55"/>')
                s.append(f'<text x="{bx + 6}" y="{y + 14}" font-size="11.5" fill="{c}"><title>{html.escape(t)}</title>'
                         f'{html.escape(_label(t))}</text>')
                s.append(f'<text x="{bx + bw - 6}" y="{y + 14}" font-size="11.5" font-weight="bold" '
                         f'text-anchor="end" fill="{c}">{p}</text>')
                stack.append((d, bx + 10, y + bh))
                y += rh
    s.append("</svg>")
    return "\n".join(s) + "\n"


def render_dot(graph: dict) -> str:
    """The same flow for graphviz, in treeplot's style (treeplot:296-359)."""
    lines = ['digraph mainline {', ' label="Patch flow into the mainline"; concentrate=true; rankdir=LR;',
             ' node [fontsize=14 shape=box]; mainline [fontsize=20 color=blue penwidth=4 shape=ellipse];']
    signed = {n["id"]: n["signed"] for n in graph["nodes"]}
    for n in graph["nodes"]:
        if n["id"] != MAINLINE:
            lines.append(f' "{n["id"]}" [color={"black" if signed[n["id"]] else "red"}];')
    for e in graph["edges"]:
        col = "black" if signed[e["source"]] else "red"
        lines.append(f' "{e["source"]}" -> "{e["target"]}" [taillabel="{e["patches"]}" color={col} penwidth=2];')
    lines.append("}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- treeplot comparison


def parse_treeplot(text: str) -> list[tuple[int, int, bool, str]]:
    """(depth, count, signed, tree) of each line of treeplot's "Tree flow" dump (treeplot:247-261)."""
    out, on = [], False
    for line in text.split("\n"):
        if line.startswith("Tree flow"):
            on = True
            continue
        if not on:
            continue
        if re.match(r"^\d+ repos total", line):
            break
        if line.startswith("Skip "):
            continue
        m = re.match(r"^( *)(\d+) (\*\* )?(.+)$", line)
        if not m:
            if line.strip():
                break
            continue
        pad, digits = len(m.group(1)), len(m.group(2))  # "%s%4d": two spaces per depth, then the count
        out.append(((pad + digits - max(4, digits)) // 2, int(m.group(2)), bool(m.group(3)), m.group(4)))
    return out


def compare_treeplot(text: str, trees: list[dict]) -> dict:
    """Compare the repository-level flow with treeplot's dump."""
    tp = parse_treeplot(text)
    tp_repo: dict[str, int] = defaultdict(int)
    tp_signed: dict[str, bool] = {}
    for d, c, sg, t in tp:
        if t == "Applied by Linus":
            continue
        if d == 0:
            tp_repo[t] += c
        tp_signed[t] = tp_signed.get(t, False) or sg
    ours: dict[str, int] = defaultdict(int)
    our_tp: dict[str, int] = defaultdict(int)
    our_signed: dict[str, bool] = defaultdict(bool)
    for r in trees:
        if r["parent_tree_id"] == MAINLINE:
            ours[r["repo"]] += r["patches"]
            our_tp[r["repo"]] += r["treeplot_count"]
        if r["parent_tree_id"] is not None:
            our_signed[r["repo"]] |= r["tree_signed"]
    def strip(t: str) -> str:
        return t if t.startswith("$KORG/") else normalize_repo(t)
    tp_norm: dict[str, int] = defaultdict(int)
    tp_sig: dict[str, bool] = defaultdict(bool)
    for t, c in tp_repo.items():
        tp_norm[strip(t)] += c
    for t, sg in tp_signed.items():
        tp_sig[strip(t)] |= sg
    top = sorted(tp_norm.items(), key=lambda kv: -kv[1])[:20]
    all_tp = set(tp_sig)
    all_ours = {r["repo"] for r in trees if r["parent_tree_id"] is not None}
    return {
        "treeplot_trees": len(all_tp), "our_repos": len(all_ours),
        "treeplot_top_level": len(tp_norm), "our_top_level_repos": len(ours),
        "only_treeplot": sorted(all_tp - all_ours), "only_ours": sorted(all_ours - all_tp),
        "top20": [{"repo": t, "treeplot": c, "ours_treeplot_count": our_tp.get(t), "ours_patches": ours.get(t),
                   "treeplot_signed": tp_sig.get(t), "ours_signed": our_signed.get(t)} for t, c in top],
        "signed_mismatch": sorted(t for t in all_tp & all_ours if tp_sig[t] != our_signed[t]),
    }


# ---------------------------------------------------------------- CLI


def _code_holders(tables: Path, identity: str, memory_limit: str) -> dict[tuple[str, str], dict[str, float]]:
    path = tables / "holders.parquet"
    if not path.exists():
        return {}
    con = duckdb.connect()
    try:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        rows = con.execute(f"""
            SELECT affiliation, subsystem, holder, sum(units) FROM read_parquet({_lit(path)})
            WHERE attribution = {_lit(CODE_ATTRIBUTION)} AND identity = {_lit(identity)}
              AND subsystem_rule = {_lit(SECTION_RULE)} AND layer = 'firm' GROUP BY ALL""").fetchall()
    finally:
        con.close()
    out: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
    for a, s, h, u in rows:
        out[(a, s)][h] = float(u)
    return dict(out)


def main(argv: list[str] | None = None) -> int:
    """Write ``runs/<to>/patchflow/``: the patch flow tables, the SVG and the JSON of ``--from..--to``."""
    import argparse
    import time

    from kota import cost
    from kota.runner import Runner, load_config
    from kota.stages.extra_rule import build_adapter

    ap = argparse.ArgumentParser(prog="python -m kota.stages.patchflow", description=main.__doc__)
    ap.add_argument("--from", dest="frm", required=True)
    ap.add_argument("--to", required=True)
    ap.add_argument("--identity", default="cregit-unify")
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--memory-limit", default="1GB")
    ap.add_argument("--min-available-gb", type=float, default=4.0)
    ap.add_argument("--treeplot", type=Path, help="treeplot's text output for the same range, to compare")
    ap.add_argument("--korg-reassign", action="store_true",
                    help="give a kernel.org address the firm of the person's other addresses (off: the orgdb firm)")
    args = ap.parse_args(argv)
    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.to, config)
    while (avail := runner.system.mem_available_gb()) < args.min_available_gb:
        print(f"MemAvailable {avail:.1f} GB < {args.min_available_gb} GB, waiting", flush=True)
        time.sleep(60)
    out_dir = runner.dir / "patchflow" / ("korg-reassign" if args.korg_reassign else "")
    out_dir.mkdir(parents=True, exist_ok=True)
    to_sha = runner.commit
    rules = {a.name: a for a in runner._subsystems_for(args.identity)}
    settings = {"from": args.frm, "to": args.to, "memory_limit": args.memory_limit, "identity": args.identity,
                "korg_reassign": args.korg_reassign}
    with cost.measure(out_dir / "cost", args.to, "patchflow", settings, out_dir=out_dir) as row:
        commits = read_commits(runner.mirror, args.frm, to_sha)
        merges = read_merges(runner.mirror, [s for s, c in commits.items() if len(c.parents) > 1])
        history = (read_history(runner.mirror, to_sha, commits[to_sha].ct - HISTORY_YEARS * 365 * 86400)
                   if args.korg_reassign else None)
        result = patch_flow(
            release=args.to, commits=commits, merges=merges, to_sha=to_sha,
            identity=runner._identity(args.identity),
            affiliations=[runner._affiliation(a) for a in args.affiliations or config["affiliations"]],
            sections=rules[SECTION_RULE], adaptive=build_adapter(ADAPTIVE_RULE, runner.dir, args.memory_limit),
            code_holders=_code_holders(runner.dir / "tables", args.identity, args.memory_limit),
            out_dir=out_dir, memory_limit=args.memory_limit, history=history, korg_reassign=args.korg_reassign)
    aff0 = (args.affiliations or config["affiliations"])[0]
    trees = [r for r in result["tables"]["trees"] if r["affiliation"] == aff0]
    graph = flow_graph(trees)
    n_trees = len(graph["nodes"]) - 1
    total = next(n["patches"] for n in graph["nodes"] if n["id"] == MAINLINE)
    unsigned = sum(1 for n in graph["nodes"] if not n["signed"])
    sub = (f"{args.frm}..{args.to}: {len(result['tables']['merges'])} pulls of {n_trees} trees, {total} patches; "
           f"{unsigned} trees with no signed merge. Tree = repository:branch/tag, as in gitdm treeplot.")
    (out_dir / f"patchflow-{args.to}.svg").write_text(render_svg(graph, f"Patch flow into the mainline for {args.to}", sub))
    (out_dir / f"patchflow-{args.to}.dot").write_text(render_dot(graph))
    if shutil.which("dot"):
        subprocess.run(["dot", "-Tsvg", "-o", str(out_dir / f"patchflow-{args.to}-graphviz.svg"),
                        str(out_dir / f"patchflow-{args.to}.dot")], check=False, capture_output=True)
    app = {"release": args.to, "from": args.frm, "to": args.to, "commit": to_sha, "affiliation": aff0,
           "trees": n_trees, "patches": total, **graph}
    (out_dir / f"patchflow-{args.to}.json").write_text(json.dumps(app, indent=1) + "\n")
    stats = {"from": args.frm, "to": args.to, "commit": to_sha, "korg_reassign": args.korg_reassign,
             "commits": len(commits),
             "merges_in_range": len(merges), "external_merges": len(result["tables"]["merges"]),
             "rows": result["rows"], "kernel": result["kernel"], "wall_s": row["wall_s"],
             "peak_child_rss_mb": row["peak_rss_mb"]}
    if args.treeplot and args.treeplot.exists():
        stats["treeplot"] = compare_treeplot(args.treeplot.read_text(), trees)
    (out_dir / "stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "treeplot"}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
