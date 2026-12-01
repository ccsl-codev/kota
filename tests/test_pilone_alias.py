import random

import pytest

from kota.adapters.identity import (
    PiloneAlias2026,
    PseudonymKeyError,
    indel_ratio,
    jaro_winkler,
    pilone_key,
    pseudonym,
)

KEY = b"kota-test-key-not-secret"


def reference(aliases: dict, author: str) -> str:
    """``dealias`` of parse_repo_data.py:63-93, loop for loop."""
    if author in aliases:
        return author
    i = author.index("<")
    an, ae = author[:i - 1], author[i + 1:-1]
    for other in aliases:
        j = other.index("<")
        on, oe = other[:j - 1], other[j + 1:-1]
        if on in an or an in on or oe == ae:
            return other
        r = indel_ratio(an, on)
        if r < 0.7:
            continue
        elif r < 0.9:
            if jaro_winkler(ae, oe, prefix_weight=0.1) > 0.9:
                return other
            continue
        else:
            return other
    aliases[author] = 0
    return author


def test_their_key():
    assert pilone_key("Ann  B\tSmith", "Ann@X.test") == "ann b smith <ann@x.test>"
    assert pilone_key("", "a@b.test") == " <a@b.test>"
    assert pilone_key("Émile Zed", "E@x.test") == "Émile zed <e@x.test>"
    assert pilone_key("Ann�", "a b@x.test") == "ann <a"


def test_similarity_helpers():
    assert indel_ratio("", "") == 1.0 and indel_ratio("abc", "") == 0.0
    assert indel_ratio("abcd", "abce") == 0.75
    assert jaro_winkler("martha", "marhta") == pytest.approx(0.9611111111)
    assert jaro_winkler("", "x") == 0.0 and jaro_winkler("x", "x") == 1.0


def test_substring_email_and_fuzzy_merges():
    rows = [
        ("a.c", "Ann Example", "ann@one.test", 5),
        ("b.c", "Ann", "other@two.test", 3),
        ("c.c", "Zed Quux", "ann@one.test", 2),
        ("d.c", "Ann Exampel", "ann@three.test", 1),
        ("e.c", "Bob Sample", "bob@one.test", 4),
        ("f.c", "Bob Sampel", "bob@one.tset", 4),
        ("f.c", "Bob Sxmpzz", "bob@one.test.", 1),
    ]
    a = PiloneAlias2026(rows, KEY)
    ann = a.person("Ann Example", "ann@one.test")
    assert ann == pseudonym("ann example <ann@one.test>", KEY)
    assert a.person("ANN", "other@two.test") == ann
    assert a.person("Zed Quux", "ann@one.test") == ann
    assert a.person("Ann Exampel", "ann@three.test") == ann
    bob = a.person("Bob Sample", "bob@one.test")
    assert bob != ann
    assert a.person("Bob Sampel", "bob@one.tset") == bob
    assert a.person("Bob Sxmpzz", "bob@one.test.") == bob
    assert a.canonicals() == 2


def test_an_empty_name_joins_the_first_canonical():
    a = PiloneAlias2026([("a.c", "Ann Example", "a@x.test", 1), ("b.c", "Bob Sample", "b@y.test", 1),
                         ("c.c", "", "c@z.test", 1)], KEY)
    assert a.person("", "c@z.test") == a.person("Ann Example", "a@x.test")


def test_file_order_is_path_bytes_and_authors_go_by_lines_then_key_down():
    rows = [("b.c", "Bob Sample", "bob@x.test", 1), ("B.c", "Bo", "bo@x.test", 1),
            ("a.c", "Bo", "bo@x.test", 1), ("a.c", "Bob", "bob2@x.test", 1)]
    a = PiloneAlias2026(rows, KEY)
    assert a.file_order == "path-utf8-bytes"
    assert a.settings() == {"adapter": "pilone-alias-2026", "file_order": "path-utf8-bytes",
                            "author_order": "lines-desc-key-bytes-desc"}
    bo = pseudonym("bo <bo@x.test>", KEY)
    assert {a.person("Bo", "bo@x.test"), a.person("Bob", "bob2@x.test"),
            a.person("Bob Sample", "bob@x.test")} == {bo}
    a = PiloneAlias2026([("a.c", "Bob", "bob2@x.test", 1), ("a.c", "Bo", "bo@x.test", 1)], KEY)
    assert a.person("Bo", "bo@x.test") == pseudonym("bob <bob2@x.test>", KEY)
    a = PiloneAlias2026([("a.c", "Bob", "bob2@x.test", 1), ("a.c", "Bo", "bo@x.test", 2)], KEY)
    assert a.person("Bob", "bob2@x.test") == pseudonym("bo <bo@x.test>", KEY)


def test_input_order_does_not_matter():
    rows = [("x/y.c", "Ann", "a@x.test", 2), ("x.c", "Ann Example", "b@x.test", 1),
            ("x0.c", "Ann Exampla", "c@x.test", 1), ("x/y.c", "Ann", "a@x.test", 3)]
    one = PiloneAlias2026(rows, KEY)
    two = PiloneAlias2026(rows[::-1], KEY)
    for _, name, email, _ in rows:
        assert one.person(name, email) == two.person(name, email)
    assert one.person("Ann Exampla", "c@x.test") == pseudonym("ann example <b@x.test>", KEY)


def test_a_bot_ends_its_file():
    rows = [("a.c", "Ann Example", "a@x.test", 3), ("a.c", "ci[bot]", "ci@x.test", 2),
            ("a.c", "Zed Quux", "z@y.test", 1), ("b.c", "Bob Sample", "b@y.test", 1)]
    a = PiloneAlias2026(rows, KEY)
    assert a.dropped_files == ["a.c"]
    assert a.canonicals() == 2
    assert a.person("Zed Quux", "z@y.test") == pseudonym("zed quux <z@y.test>", KEY)


def test_matches_their_loop_on_invented_identities():
    rng = random.Random(3)
    syll = ["an", "bo", "ki", "lu", "ma", "ne", "ro", "si", "ta", "vi", "x", ""]
    for trial in range(10):
        rows = []
        for f in range(150):
            first = "".join(rng.choice(syll) for _ in range(rng.randint(0, 3)))
            last = "".join(rng.choice(syll) for _ in range(rng.randint(0, 3)))
            name = (first + " " + last).strip() if rng.random() > 0.05 else ""
            mail = (first or "q") + rng.choice(["", ".", "_"]) + last + "@" + rng.choice(["a.test", "b.test"])
            rows.append((f"d{rng.randint(0, 40)}/f.c", name, mail, rng.randint(1, 4)))
        a = PiloneAlias2026(rows, KEY)
        files: dict = {}
        for path, name, mail, lines in rows:
            k = pilone_key(name, mail)
            files.setdefault(path, {})[k] = files.setdefault(path, {}).get(k, 0) + lines
        aliases: dict = {}
        expect = {}
        for path in sorted(files, key=lambda p: p.encode()):
            for k, _ in sorted(files[path].items(), key=lambda kv: (kv[1], kv[0].encode()), reverse=True):
                expect[k] = reference(aliases, k)
        assert a.canonicals() == len(aliases), trial
        for _, name, mail, _ in rows:
            assert a.person(name, mail) == pseudonym(expect[pilone_key(name, mail)], KEY), trial


def test_needs_a_key(monkeypatch, tmp_path):
    from kota.adapters import identity

    monkeypatch.delenv(identity.KEY_ENV, raising=False)
    monkeypatch.setattr(identity, "KEY_PATH", tmp_path / "none.key")
    with pytest.raises(PseudonymKeyError):
        PiloneAlias2026([])
