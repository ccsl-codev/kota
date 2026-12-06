"""Development statistics of one release window, in the style of gitdm and LWN's release reports.

    python -m kota.stages.release_stats --from v7.2 --to v7.3

One ``git log --no-merges --numstat`` pass over ``<from>..<to>`` (read only) gives each
changeset (non-merge commit) its author, its trailers (``kota.stages.trailers``: the footer
lines of the message) and its lines added and removed (``--no-renames``: a renamed file counts as
removed and added; binary files count 0). The identity adapter maps the author and each trailer
person to a person; the affiliation adapters map each e-mail address to an organization
(``unknown`` without an address).

Counts, per affiliation and organization:

* ``changesets``, ``added``, ``removed``, ``changed`` (= added + removed) of the authors;
* ``signoff``: the Signed-off-by lines of a person who is not the author (gitdm's non-author
  signoffs); ``reviewed``, ``tested``, ``reported``, ``acked``: the Reviewed-by, Tested-by,
  Reported-by and Acked-by lines. A commit counts each person once per trailer.

Persons appear only as counts and as anonymous ranks: ``developers`` holds the counts of the
largest persons, largest first, with no id. Writes ``runs/<to>/release-stats/stats.json``.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path

from kota.adapters.base import NON_FIRMS
from kota.stages.history import PACK_LIMIT
from kota.stages.trailers import split_person, trailers

FORMAT = "%x1e%an%x00%ae%x00%B%x1f"
ROLES = {"signoff": "Signed-off-by", "reviewed": "Reviewed-by", "tested": "Tested-by",
         "reported": "Reported-by", "acked": "Acked-by"}
MEASURES = ("changesets", "added", "removed", "changed", *ROLES)
TOP = 30
UNKNOWN = "unknown"
OUT = "release-stats"

Changeset = tuple[str, str, list[tuple[str, str]], int, int]


def log_argv(mirror: str | os.PathLike, frm: str, to: str) -> list[str]:
    return ["git", "--git-dir", str(mirror), "-c", "core.quotePath=false",
            "-c", f"core.packedGitLimit={PACK_LIMIT}", "log", "--no-merges", "--no-mailmap",
            "--no-renames", "--numstat", f"--format={FORMAT}", f"{frm}..{to}"]


def parse_log(lines: Iterable[str]) -> Iterator[Changeset]:
    """(author name, author e-mail, trailers, lines added, lines removed) per changeset."""
    head: tuple[str, str] | None = None
    body: list[str] = []
    added = removed = 0
    in_body = False

    def done() -> Changeset:
        return (*head, trailers("".join(body)), added, removed)

    for line in lines:
        if line.startswith("\x1e"):
            if head is not None:
                yield done()
            parts = line[1:].split("\0", 2) + ["", "", ""]
            head = (parts[0], parts[1])
            body, added, removed, in_body = [], 0, 0, True
            line = parts[2]
        if in_body:
            end = line.find("\x1f")
            if end >= 0:
                body.append(line[:end])
                in_body = False
            else:
                body.append(line)
        elif head is not None and line.strip():
            a, _, rest = line.rstrip("\n").partition("\t")
            r = rest.partition("\t")[0]
            added += int(a) if a.isdigit() else 0
            removed += int(r) if r.isdigit() else 0
    if head is not None:
        yield done()


def git_changesets(mirror: str | os.PathLike, frm: str, to: str) -> Iterator[Changeset]:
    proc = subprocess.Popen(log_argv(mirror, frm, to), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, errors="replace")
    try:
        yield from parse_log(proc.stdout)
    finally:
        proc.stdout.close()
        code = proc.wait()
    if code != 0:
        raise RuntimeError(f"git log of {frm}..{to} failed with exit code {code}")


def _ranked(c: Counter, total: int, top: int) -> list[list]:
    return [[k, v, round(v / total, 4) if total else None]
            for k, v in sorted(c.items(), key=lambda kv: (-kv[1], str(kv[0])))[:top]]


def release_stats(changesets: Iterable[Changeset], identity, affiliations, top: int = TOP) -> dict:
    """The counts of the module text (see there) of ``changesets``."""
    affs = list(affiliations)
    dev = {m: Counter() for m in ("changesets", "changed", *ROLES)}
    firm = {a.name: {m: Counter() for m in MEASURES} for a in affs}
    org_cache: dict[tuple[str, str], str] = {}
    person_cache: dict[tuple[str, str], str] = {}

    def person(name: str, email: str) -> str:
        k = (name, email)
        if k not in person_cache:
            person_cache[k] = identity.person(name, email)
        return person_cache[k]

    def org(a, email: str) -> str:
        if not email:
            return UNKNOWN
        k = (a.name, email)
        if k not in org_cache:
            org_cache[k] = a.organization(email) or UNKNOWN
        return org_cache[k]

    n = added_all = removed_all = 0
    for an, ae, trs, added, removed in changesets:
        n += 1
        added_all += added
        removed_all += removed
        p = person(an, ae)
        dev["changesets"][p] += 1
        dev["changed"][p] += added + removed
        for a in affs:
            f, c = org(a, ae), firm[a.name]
            c["changesets"][f] += 1
            c["added"][f] += added
            c["removed"][f] += removed
            c["changed"][f] += added + removed
        seen: set[tuple[str, str]] = set()
        for key, value in trs:
            role = next((r for r, k in ROLES.items() if k == key), None)
            if role is None:
                continue
            name, email = split_person(value)
            q = person(name, email)
            if (role == "signoff" and q == p) or (role, q) in seen:
                continue
            seen.add((role, q))
            dev[role][q] += 1
            for a in affs:
                firm[a.name][role][org(a, email)] += 1
    out: dict = {"changesets": n, "added": added_all, "removed": removed_all, "changed": added_all + removed_all,
                 "persons": {m: len(c) for m, c in dev.items()},
                 "developers": {m: [v for _, v in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:top]]
                                for m, c in dev.items()},
                 "developer_totals": {m: sum(c.values()) for m, c in dev.items()},
                 "top10_developer_share": {m: round(sum(v for _, v in c.most_common(10)) / sum(c.values()), 4)
                                           if sum(c.values()) else None for m, c in dev.items()},
                 "affiliations": {}}
    for a in affs:
        c = firm[a.name]
        firms = {f for f, v in c["changesets"].items() if v and f not in NON_FIRMS}
        pseudo = {f: c["changesets"].get(f, 0) for f in sorted(NON_FIRMS)}
        tot = {m: sum(c[m].values()) for m in MEASURES}
        out["affiliations"][a.name] = {
            "employers": len(firms),
            "pseudo_changesets": pseudo,
            "no_employer_share": round(sum(pseudo.values()) / n, 4) if n else None,
            "totals": tot,
            "organizations": {m: len([f for f, v in c[m].items() if v]) for m in MEASURES},
            "top": {m: _ranked(c[m], tot[m], top) for m in MEASURES},
            "top10_employer_share": {m: round(sum(v for f, v in sorted(
                ((f, v) for f, v in c[m].items() if f not in NON_FIRMS), key=lambda kv: -kv[1])[:10]) / tot[m], 4)
                if tot[m] else None for m in MEASURES},
        }
    return out


def main(argv: list[str] | None = None) -> int:
    """Write ``runs/<to>/release-stats/stats.json`` for ``--from..--to``."""
    import argparse
    import time

    from kota import cost
    from kota.runner import Runner, load_config

    ap = argparse.ArgumentParser(prog="python -m kota.stages.release_stats", description=main.__doc__)
    ap.add_argument("--from", dest="frm", required=True)
    ap.add_argument("--to", required=True)
    ap.add_argument("--identity", default="cregit-unify")
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--memory-limit", default="1GB")
    ap.add_argument("--min-available-gb", type=float, default=4.0)
    args = ap.parse_args(argv)
    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.to, config)
    while (avail := runner.system.mem_available_gb()) < args.min_available_gb:
        print(f"MemAvailable {avail:.1f} GB < {args.min_available_gb} GB, waiting", flush=True)
        time.sleep(60)
    out_dir = runner.dir / OUT
    out_dir.mkdir(parents=True, exist_ok=True)
    settings = {"from": args.frm, "to": args.to, "identity": args.identity}
    with cost.measure(out_dir / "cost", args.to, "release_stats", settings, out_dir=out_dir) as row:
        stats = release_stats(git_changesets(runner.mirror, args.frm, args.to), runner._identity(args.identity),
                              [runner._affiliation(a) for a in args.affiliations or config["affiliations"]])
    stats = {"from": args.frm, "to": args.to, "commit": runner.commit, "identity": args.identity,
             "wall_s": row["wall_s"], **stats}
    tmp = out_dir / ".stats.json.tmp"
    tmp.write_text(json.dumps(stats, indent=1) + "\n")
    os.replace(tmp, out_dir / "stats.json")
    print(json.dumps({k: stats[k] for k in ("from", "to", "changesets", "persons")}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
