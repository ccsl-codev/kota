import re

import pytest

import stat

from kota.adapters import identity
from kota.adapters.identity import (
    CregitUnify,
    Mailmap,
    PseudonymKeyError,
    init_key,
    load_key,
    name_key,
    pseudonym,
    strip_accents,
)

KEY = b"kota-test-key-not-secret"


def test_strip_accents_and_key():
    assert strip_accents("Jöse Ñandú Øster Straße Æsir Ðor") == "Jose Nandu Øster Strasse Æsir Ðor"
    assert strip_accents("øßæð") == "ossaeo"
    assert name_key("Jösé  Éxample", "a@x.test") == "jose  example"
    assert name_key("Builder", "Bot@Ci.Test") == "builder at bot@ci.test"


def test_pseudonym_is_a_stable_hash():
    assert pseudonym("alice example", KEY) == pseudonym("alice example", KEY)
    assert re.fullmatch(r"[0-9a-f]{16}", pseudonym("alice example", KEY))


def test_name_merge_across_emails():
    u = CregitUnify(secret=KEY, pairs=[("Alice Example", "a1@one.test"), ("alice example", "a2@two.test")])
    pid = u.person("Alice Example", "a1@one.test")
    assert u.person("alice example", "a2@two.test") == pid
    assert pid == pseudonym("alice example", KEY)
    assert "alice" not in pid


def test_accent_removal_merges():
    u = CregitUnify(secret=KEY, pairs=[("José Exámple", "j1@one.test"), ("Jose Example", "j2@two.test")])
    assert u.person("José Exámple", "j1@one.test") == u.person("Jose Example", "j2@two.test")


def test_one_word_names_are_not_merged_by_name():
    u = CregitUnify(secret=KEY, pairs=[("builder", "b1@one.test"), ("builder", "b2@two.test")])
    assert u.person("builder", "b1@one.test") != u.person("builder", "b2@two.test")


def test_transitive_email_merge():
    u = CregitUnify(secret=KEY, pairs=[
        ("Alice Example", "shared@one.test"),
        ("A. Example", "SHARED@one.test"),
        ("A. Example", "other@two.test"),
        ("Ally Example", "other@two.test"),
        ("Bob Sample", "bob@three.test"),
    ])
    ids = {u.person(n, e) for n, e in [
        ("Alice Example", "shared@one.test"),
        ("A. Example", "SHARED@one.test"),
        ("Ally Example", "other@two.test"),
    ]}
    assert len(ids) == 1
    assert ids.pop() == pseudonym("a. example", KEY)
    assert u.person("Bob Sample", "bob@three.test") != u.person("Alice Example", "shared@one.test")


def test_empty_email_merges_by_default_like_cregit():
    u = CregitUnify(secret=KEY, pairs=[("Alice Example", ""), ("Bob Sample", "")])
    assert u.person("Alice Example", "") == u.person("Bob Sample", "")


def test_empty_email_separate():
    u = CregitUnify([("Alice Example", ""), ("Bob Sample", "")], KEY, empty_email="separate")
    assert u.person("Alice Example", "") != u.person("Bob Sample", "")


def test_empty_email_rejects_other_values():
    with pytest.raises(ValueError):
        CregitUnify([], KEY, empty_email="drop")


def test_unseen_pair_joins_by_key_then_email():
    u = CregitUnify(secret=KEY, pairs=[("Alice Example", "a1@one.test")])
    assert u.person("Alice Example", "new@x.test") == u.person("Alice Example", "a1@one.test")
    assert u.person("Someone Else", "A1@one.test") == u.person("Alice Example", "a1@one.test")
    assert u.person("Nobody Known", "n@x.test") == pseudonym("nobody known", KEY)


MAILMAP = """\
# a comment line
Proper Name <one@commit.test>
<proper-two@mail.test> <two@commit.test>
Third Proper <third-proper@mail.test> <three@commit.test>  # trailing comment
Fourth Proper <fourth-proper@mail.test> Old Fourth <four@commit.test>
"""


@pytest.fixture
def mm():
    return Mailmap(MAILMAP, KEY)


def test_mailmap_form_one_name_only(mm):
    assert mm.canonical("old name", "ONE@commit.test") == ("Proper Name", "ONE@commit.test")


def test_mailmap_form_two_email_only(mm):
    assert mm.canonical("Kept Name", "two@commit.test") == ("Kept Name", "proper-two@mail.test")


def test_mailmap_form_three_name_and_email(mm):
    assert mm.canonical("x", "three@commit.test") == ("Third Proper", "third-proper@mail.test")


def test_mailmap_form_four_needs_name_and_email(mm):
    assert mm.canonical("old fourth", "Four@Commit.test") == ("Fourth Proper", "fourth-proper@mail.test")
    assert mm.canonical("Another Name", "four@commit.test") == ("Another Name", "four@commit.test")


def test_mailmap_unmapped_and_comment(mm):
    assert mm.canonical("# a comment line", "x@y.test") == ("# a comment line", "x@y.test")
    assert mm.canonical("Plain Person", "plain@x.test") == ("Plain Person", "plain@x.test")


def test_mailmap_combines_lines_for_one_email():
    m = Mailmap("Proper Name <c@commit.test>\n<p@mail.test> <c@commit.test>\n", KEY)
    assert m.canonical("x", "c@commit.test") == ("Proper Name", "p@mail.test")


def test_mailmap_person_is_pseudonym_of_canonical_email(mm):
    assert mm.name == "mailmap"
    pid = mm.person("x", "three@commit.test")
    assert pid == pseudonym("third-proper@mail.test", KEY)
    assert mm.person("Third Proper", "Third-Proper@mail.test") == pid
    assert mm.person("Someone", "") == pseudonym("someone", KEY)


def test_pseudonym_depends_on_the_key():
    assert pseudonym("alice example", KEY) != pseudonym("alice example", b"another-key")


@pytest.fixture
def no_key(monkeypatch, tmp_path):
    monkeypatch.delenv(identity.KEY_ENV, raising=False)
    monkeypatch.setattr(identity, "KEY_PATH", tmp_path / "kota" / "pseudonym.key")
    return identity.KEY_PATH


def test_adapters_fail_closed_without_a_key(no_key):
    with pytest.raises(PseudonymKeyError):
        CregitUnify([("Alice Example", "a@x.test")])
    with pytest.raises(PseudonymKeyError):
        Mailmap("")
    with pytest.raises(PseudonymKeyError):
        CregitUnify([], b"")


def test_key_from_env_wins_over_file(no_key, monkeypatch):
    init_key(no_key)
    monkeypatch.setenv(identity.KEY_ENV, " env-key \n")
    assert load_key() == b"env-key"
    assert Mailmap("").person("x", "a@x.test") == pseudonym("a@x.test", b"env-key")


def test_key_from_file(no_key):
    init_key(no_key)
    assert load_key() == no_key.read_text().strip().encode()


def test_init_key_writes_hex_mode_600_and_refuses_overwrite(no_key):
    path = init_key(no_key)
    assert path == no_key
    assert re.fullmatch(r"[0-9a-f]{64}\n", path.read_text())
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    before = path.read_text()
    with pytest.raises(PseudonymKeyError):
        init_key(no_key)
    assert path.read_text() == before
