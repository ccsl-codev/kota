"""The sections stage: one row per MAINTAINERS section of a release, for the views.

The section metadata comes from ``MAINTAINERS`` at the tag, read with ``parse_maintainers`` of
the subsystem adapter. Sections with no ``F:``, ``N:`` or ``L:`` line are left out, as in the
adapters. Columns:

- ``release``, ``title``, ``line`` (1-based line of the title) and ``source_url`` (the title
  line on git.kernel.org at the tag).
- ``status`` (``S:``; the values joined by ``"; "`` if there is more than one), ``lists``
  (``L:``), ``tree`` (``T:``), ``web`` (``W:``), ``bugs`` (``B:``), ``chat`` (``C:``),
  ``patchwork`` (``Q:``), ``profile`` (``P:``), ``files`` (``F:``), ``excludes`` (``X:``),
  ``regex`` (``N:``) and ``keywords`` (``K:``): the values as written, in file order.
- ``entries``: every ``tag: value`` line of the section in file order, so a view can rebuild
  the entry as it is in the file (``f"{tag}:\\t{value}"`` after the title).
- ``maintainers`` (``M:``) and ``reviewers`` (``R:``): ``{name, email, organization,
  organization_parent}``. The organization comes from the e-mail with the ``orgdb-4.9``
  affiliation adapter, ``organization_parent`` with ``orgdb-4.9-parent``. ``n_maintainers``,
  ``n_reviewers``; ``maintainer_orgs`` and ``maintainer_orgs_parent`` count the maintainers
  per organization, largest first.
- ``subsystem_section``: the subsystem name of the section under ``maintainers-section`` (the
  title). ``subsystem_lists``: its subsystem names under ``maintainers-list`` (the lists in
  lower case, without comments), empty for a section with no list.
- ``tree_files``: the files of the tree at the tag whose best section (``maintainers-section``)
  is this one. ``matched_files`` and ``matched_tokens``: the files and the surviving tokens of
  the published ``files`` table (``cregit-tokens``) under ``maintainers-section``;
  ``matched_lines`` the same for ``git-blame-lines-plain``. Null when the table has no rows
  for the attribution.

Maintainer and reviewer names and e-mails are public: they come from the MAINTAINERS file of
the source code. The table holds no authorship holder (no pseudonym id).
"""

from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path

import duckdb

from kota.adapters.subsystem import MaintainersSectionAdapter, parse_maintainers

SOURCE_URL = ("https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/"
              "MAINTAINERS?h={tag}#n{line}")
_ADDRESS = re.compile(r"^(.*?)\s*<([^>]*)>")
TOKENS = "cregit-tokens"
LINES = "git-blame-lines-plain"
RULE = "maintainers-section"
LIST_FIELDS = {"L": "lists", "T": "tree", "W": "web", "B": "bugs", "C": "chat", "Q": "patchwork",
               "P": "profile", "F": "files", "X": "excludes", "N": "regex", "K": "keywords"}
PERSON = "STRUCT(name VARCHAR, email VARCHAR, organization VARCHAR, organization_parent VARCHAR)[]"
ORGS = "STRUCT(organization VARCHAR, maintainers BIGINT)[]"
COLUMNS = {
    "release": "VARCHAR", "title": "VARCHAR", "line": "BIGINT", "source_url": "VARCHAR",
    "status": "VARCHAR", **{c: "VARCHAR[]" for c in LIST_FIELDS.values()},
    "entries": "STRUCT(tag VARCHAR, value VARCHAR)[]",
    "maintainers": PERSON, "reviewers": PERSON, "n_maintainers": "BIGINT", "n_reviewers": "BIGINT",
    "maintainer_orgs": ORGS, "maintainer_orgs_parent": ORGS,
    "subsystem_section": "VARCHAR", "subsystem_lists": "VARCHAR[]",
    "tree_files": "BIGINT", "matched_files": "BIGINT", "matched_tokens": "BIGINT",
    "matched_lines": "BIGINT",
}


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def person(value: str, affiliation, parent) -> dict:
    """``Name <email>`` of an ``M:`` or ``R:`` line, with the organization of the e-mail."""
    m = _ADDRESS.match(value.strip())
    if m:
        name, email = m.group(1).strip().strip('"').strip(), m.group(2).strip()
    elif "@" in value:
        name, email = "", value.split()[0]
    else:
        name, email = value.strip(), ""
    return {"name": name or None, "email": email or None,
            "organization": affiliation.organization(email),
            "organization_parent": parent.organization(email)}


def _org_counts(people: list[dict], key: str) -> list[dict]:
    counts = Counter(p[key] for p in people)
    return [{"organization": o, "maintainers": n}
            for o, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]


def matched_counts(files_table: Path | None, memory_limit: str = "1GB") -> dict[str, dict[str, int]]:
    """Per section title: files and tokens (``cregit-tokens``) and lines (``git-blame-lines-plain``)
    of the ``files`` table under ``maintainers-section``. One identity and one affiliation are
    enough: the files and their units do not depend on them."""
    if files_table is None or not Path(files_table).is_file():
        return {}
    out: dict[str, dict[str, int]] = {}
    with duckdb.connect() as con:
        con.execute(f"SET memory_limit={_lit(memory_limit)}")
        con.execute("SET threads=2")
        rows = con.execute(f"""
            WITH f AS (SELECT * FROM read_parquet({_lit(files_table)}) WHERE subsystem_rule = {_lit(RULE)}
                       AND attribution IN ({_lit(TOKENS)}, {_lit(LINES)})),
                 one AS (SELECT attribution, min(identity) AS identity, min(affiliation) AS affiliation
                         FROM f GROUP BY attribution)
            SELECT attribution, title, count(*) AS files, sum(units)::BIGINT AS units
            FROM (SELECT f.attribution, f.units, unnest(f.subsystems) AS title
                  FROM f JOIN one USING (attribution, identity, affiliation))
            GROUP BY ALL""").fetchall()
    for attribution, title, files, units in rows:
        d = out.setdefault(title, {})
        if attribution == TOKENS:
            d["matched_files"], d["matched_tokens"] = files, units
        else:
            d["matched_lines"] = units
    return out


def build(text: str, tree: list[str], *, release: str, affiliation, parent,
          matched: dict[str, dict[str, int]] | None = None) -> list[dict]:
    """The rows of ``sections.parquet`` from the MAINTAINERS text and the file list of the tree."""
    adapter = MaintainersSectionAdapter(text, files=tree)
    per_section = Counter(t for f in tree for t in adapter.subsystems(f))
    has_tokens = matched is not None and any("matched_tokens" in d for d in matched.values())
    has_lines = matched is not None and any("matched_lines" in d for d in matched.values())
    rows = []
    for sec in parse_maintainers(text):
        values: dict[str, list[str]] = {}
        for tag, value in sec.entries:
            values.setdefault(tag, []).append(value)
        maintainers = [person(v, affiliation, parent) for v in values.get("M", [])]
        reviewers = [person(v, affiliation, parent) for v in values.get("R", [])]
        m = (matched or {}).get(sec.title, {})
        rows.append({
            "release": release, "title": sec.title, "line": sec.line,
            "source_url": SOURCE_URL.format(tag=release, line=sec.line),
            "status": "; ".join(values["S"]) if values.get("S") else None,
            **{col: values.get(tag, []) for tag, col in LIST_FIELDS.items()},
            "entries": [{"tag": t, "value": v} for t, v in sec.entries],
            "maintainers": maintainers, "reviewers": reviewers,
            "n_maintainers": len(maintainers), "n_reviewers": len(reviewers),
            "maintainer_orgs": _org_counts(maintainers, "organization"),
            "maintainer_orgs_parent": _org_counts(maintainers, "organization_parent"),
            "subsystem_section": sec.title, "subsystem_lists": sorted(set(sec.lists)),
            "tree_files": per_section.get(sec.title, 0),
            "matched_files": m.get("matched_files", 0) if has_tokens else None,
            "matched_tokens": m.get("matched_tokens", 0) if has_tokens else None,
            "matched_lines": m.get("matched_lines", 0) if has_lines else None,
        })
    return rows


def write(rows: list[dict], out: Path) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    with duckdb.connect() as con:
        con.execute("CREATE TABLE t (" + ", ".join(f"{c} {t}" for c, t in COLUMNS.items()) + ")")
        if rows:
            con.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(COLUMNS))})",
                            [[r.get(c) for c in COLUMNS] for r in rows])
        con.execute(f"COPY (SELECT * FROM t ORDER BY line) TO {_lit(tmp)} (FORMAT parquet)")
    os.replace(tmp, out)
    return out


def publish(runner, tables: Path) -> list[Path]:
    """Write ``tables/sections.parquet`` of a runner's release; nothing when the tag has no
    MAINTAINERS. ``files.parquet`` of the same folder gives the matched files and units."""
    if not runner._maintainers_blob():
        return []
    text = runner._git("show", f"{runner.commit}:MAINTAINERS")
    tree = runner._git("ls-tree", "-r", "--name-only", runner.commit).splitlines()
    files = Path(tables) / "files.parquet"
    rows = build(text, tree, release=runner.tag, affiliation=runner._affiliation("orgdb-4.9"),
                 parent=runner._affiliation("orgdb-4.9-parent"),
                 matched=matched_counts(files if files.is_file() else None,
                                        runner.config.get("memory_limit", "1GB")))
    return [write(rows, Path(tables) / "sections.parquet")]


def main(argv: list[str] | None = None) -> int:
    """Write ``runs/<tag>/tables/sections.parquet``. The mirror, the organization database and
    the ``files`` table come from the runner, as for ``kota run``; no other table changes."""
    import argparse

    from kota.runner import Runner, load_config

    ap = argparse.ArgumentParser(prog="python -m kota.stages.sections", description=main.__doc__)
    ap.add_argument("tag")
    ap.add_argument("--memory-limit", default="1GB")
    args = ap.parse_args(argv)
    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    for out in publish(runner, runner.dir / "tables"):
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
