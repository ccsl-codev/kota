from pathlib import Path

import duckdb
import pytest

from kota.adapters.subsystem import parse_maintainers
from kota.stages import sections as s

FIXTURE = Path(__file__).parent / "fixtures" / "maintainers" / "MAINTAINERS"
TEXT = FIXTURE.read_text()
TREE = ["Makefile", "drivers/alpha/main.c", "drivers/alpha/core/x.c", "drivers/alpha/core/delta.c",
        "net/eps/a.c", "lib/lambda.c"]


class Domains:
    """An affiliation adapter: the e-mail domain, or ``unknown``."""

    def __init__(self, parent: bool = False):
        self.parent = parent

    def organization(self, email: str, when=None) -> str:
        if "@" not in (email or ""):
            return "unknown"
        dom = email.split("@", 1)[1]
        return ("parent-of-" if self.parent else "") + dom


def build(matched=None, text=TEXT):
    rows = s.build(text, TREE, release="v7.3", affiliation=Domains(), parent=Domains(True),
                   matched=matched)
    return {r["title"]: r for r in rows}


def test_parser_keeps_title_line_and_entries_in_file_order():
    secs = {x.title: x for x in parse_maintainers(TEXT)}
    lines = TEXT.splitlines()
    for sec in secs.values():
        assert lines[sec.line - 1] == sec.title
        assert lines[sec.line:sec.line + len(sec.entries)] == [f"{t}:\t{v}" for t, v in sec.entries]
    assert secs["ALPHA DRIVER"].entries[0] == ("M", "Example Maintainer <maintainer@example.org>")


def test_one_row_per_section_with_line_and_source_url():
    rows = build()
    assert set(rows) == {x.title for x in parse_maintainers(TEXT)}
    a = rows["ALPHA DRIVER"]
    assert a["line"] == TEXT.splitlines().index("ALPHA DRIVER") + 1
    assert a["source_url"] == ("https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/"
                               f"tree/MAINTAINERS?h=v7.3#n{a['line']}")
    assert (a["status"], a["lists"], a["files"]) == ("Maintained", ["alpha@lists.example.org"], ["drivers/alpha/"])
    assert rows["ETA FILESYSTEM"]["excludes"] == ["fs/eta/legacy/"]
    assert rows["THETA REGEX"]["regex"] == ["theta"] and rows["THETA REGEX"]["status"] is None


def test_maintainers_reviewers_and_organizations():
    text = TEXT.replace("ALPHA DRIVER\nM:\tExample Maintainer <maintainer@example.org>\n",
                        'ALPHA DRIVER\nM:\tExample Maintainer <maintainer@example.org>\n'
                        'M:\t"Second, Person" <second@corp.test> (core)\n'
                        'M:\tteam@example.org\nR:\tRita Reviewer <rita@corp.test>\n')
    a = build(text=text)["ALPHA DRIVER"]
    assert a["maintainers"] == [
        {"name": "Example Maintainer", "email": "maintainer@example.org",
         "organization": "example.org", "organization_parent": "parent-of-example.org"},
        {"name": "Second, Person", "email": "second@corp.test",
         "organization": "corp.test", "organization_parent": "parent-of-corp.test"},
        {"name": None, "email": "team@example.org",
         "organization": "example.org", "organization_parent": "parent-of-example.org"}]
    assert a["reviewers"][0]["name"] == "Rita Reviewer"
    assert (a["n_maintainers"], a["n_reviewers"]) == (3, 1)
    assert a["maintainer_orgs"] == [{"organization": "example.org", "maintainers": 2},
                                    {"organization": "corp.test", "maintainers": 1}]
    assert a["maintainer_orgs_parent"][0] == {"organization": "parent-of-example.org", "maintainers": 2}


def test_subsystem_names_join_the_views():
    rows = build()
    core = rows["ALPHA DRIVER CORE"]
    assert core["subsystem_section"] == "ALPHA DRIVER CORE"
    assert core["subsystem_lists"] == ["alpha-core@lists.example.org"]
    assert rows["DELTA NO LIST"]["subsystem_lists"] == []
    assert rows["EPSILON TWO LISTS"]["subsystem_lists"] == ["eps-a@lists.example.org", "eps-b@lists.example.org"]


def test_tree_files_use_the_best_section():
    rows = build()
    assert rows["ALPHA DRIVER"]["tree_files"] == 1
    assert rows["ALPHA DRIVER CORE"]["tree_files"] == 1
    assert rows["DELTA NO LIST"]["tree_files"] == 1
    assert rows["EPSILON TWO LISTS"]["tree_files"] == 1 and rows["ZETA TIE"]["tree_files"] == 1
    assert rows["THE REST"]["tree_files"] == 1
    assert rows["LAMBDA KEYWORD"]["tree_files"] == 1


def test_matched_counts_from_the_files_table(tmp_path):
    p = tmp_path / "files.parquet"
    duckdb.sql(f"""COPY (SELECT * FROM (VALUES
        ('cregit-tokens', 'cregit-unify', 'orgdb-4.9', 'maintainers-section', 'a.c', ['ALPHA DRIVER'], 10),
        ('cregit-tokens', 'cregit-unify', 'orgdb-4.9', 'maintainers-section', 'b.c', ['ALPHA DRIVER', 'ZETA TIE'], 5),
        ('cregit-tokens', 'cregit-unify', 'orgdb-4.9-parent', 'maintainers-section', 'a.c', ['ALPHA DRIVER'], 10),
        ('cregit-tokens', 'cregit-unify', 'orgdb-4.9', 'maintainers-list', 'a.c', ['alpha@lists.example.org'], 10),
        ('git-blame-lines-plain', 'cregit-unify', 'orgdb-4.9', 'maintainers-section', 'a.c', ['ALPHA DRIVER'], 3))
        AS t(attribution, identity, affiliation, subsystem_rule, path, subsystems, units))
        TO '{p}' (FORMAT parquet)""")
    m = s.matched_counts(p)
    assert m["ALPHA DRIVER"] == {"matched_files": 2, "matched_tokens": 15, "matched_lines": 3}
    assert m["ZETA TIE"] == {"matched_files": 1, "matched_tokens": 5}
    rows = build(matched=m)
    assert (rows["ZETA TIE"]["matched_lines"], rows["BETA HEADERS"]["matched_tokens"]) == (0, 0)
    assert build()["ALPHA DRIVER"]["matched_tokens"] is None
    assert s.matched_counts(None) == {} and s.matched_counts(tmp_path / "missing.parquet") == {}


def test_write_reads_back_with_the_column_types(tmp_path):
    out = s.write(list(build().values()), tmp_path / "t" / "sections.parquet")
    with duckdb.connect() as con:
        types = dict(con.execute(f"SELECT column_name, column_type FROM (DESCRIBE SELECT * FROM '{out}')").fetchall())
        first = con.execute(f"SELECT title, entries[1].tag, maintainers[1].email FROM '{out}' LIMIT 1").fetchone()
    assert list(types) == list(s.COLUMNS)
    assert types["lists"] == "VARCHAR[]" and types["maintainers"].startswith("STRUCT(")
    assert first == ("ALPHA DRIVER", "M", "maintainer@example.org")


def test_empty_rows_still_write_a_table(tmp_path):
    out = s.write([], tmp_path / "sections.parquet")
    assert duckdb.sql(f"SELECT count(*) FROM '{out}'").fetchall() == [(0,)]


@pytest.mark.parametrize("value, name, email", [
    ("A B <a@b.test>", "A B", "a@b.test"),
    ('"A, B" <a@b.test>', "A, B", "a@b.test"),
    ("A B<a@b.test> (part)", "A B", "a@b.test"),
    ("list@b.test", None, "list@b.test"),
    ("No Address", "No Address", None),
])
def test_person_parsing(value, name, email):
    p = s.person(value, Domains(), Domains(True))
    assert (p["name"], p["email"]) == (name, email)
