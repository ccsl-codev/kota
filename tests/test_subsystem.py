from pathlib import Path

import pytest

from kota.adapters.subsystem import (
    ROOT_LABEL,
    MaintainersListAdapter,
    MaintainersSectionAdapter,
    TopDirAdapter,
    make_subsystem_adapter,
    parse_maintainers,
)

FIXTURE = Path(__file__).parent / "fixtures" / "maintainers" / "MAINTAINERS"
TEXT = FIXTURE.read_text()
TREE = [
    "Makefile",
    "drivers/alpha/main.c",
    "drivers/alpha/core/x.c",
    "drivers/alpha/core/delta.c",
    "sound/kappa/sub/x.c",
    "sound/kappa/y.c",
    "net/eps/a.c",
]


@pytest.fixture
def lists():
    return MaintainersListAdapter(TEXT, files=TREE)


@pytest.fixture
def sections():
    return MaintainersSectionAdapter(TEXT, files=TREE)


def test_parse_skips_preamble_and_lowercases_lists():
    secs = {s.title: s for s in parse_maintainers(TEXT)}
    assert "List of maintainers" not in secs
    assert secs["ALPHA DRIVER CORE"].lists == ["alpha-core@lists.example.org"]
    assert secs["ETA FILESYSTEM"].excludes == ["fs/eta/legacy/"]
    assert secs["THETA REGEX"].regexes == ["theta"]
    assert secs["THE REST"].globs == ["*", "*/"]


@pytest.mark.parametrize("path, expected", [
    ("drivers/alpha/main.c", ["alpha@lists.example.org"]),
    ("drivers/alpha/core/x.c", ["alpha-core@lists.example.org"]),
    ("include/beta/b.h", ["beta@lists.example.org"]),
    ("include/beta/sub/c.h", ["rest@lists.example.org"]),
    ("include/beta/b.c", ["rest@lists.example.org"]),
    ("Documentation/x/y/gamma-intro.rst", ["gamma@lists.example.org"]),
    ("Documentation/gamma.rst", ["rest@lists.example.org"]),
    ("lib/iota1.c", ["iota@lists.example.org"]),
    ("lib/iota12.c", ["rest@lists.example.org"]),
    ("Makefile", ["rest@lists.example.org"]),
])
def test_list_patterns(lists, path, expected):
    assert lists.subsystems(path) == expected


def test_list_trailing_slash_from_tree(lists):
    assert lists.subsystems("sound/kappa/sub/x.c") == ["kappa@lists.example.org"]
    assert lists.subsystems("sound/kappa/y.c") == ["kappa@lists.example.org"]


def test_list_no_tree_adds_no_slash():
    plain = MaintainersListAdapter(TEXT)
    assert plain.subsystems("sound/kappa/y.c") == ["rest@lists.example.org"]
    assert plain.subsystems("sound/kappa.c") == ["kappa@lists.example.org"]


def test_list_path_constructor_reads_tree_on_disk(tmp_path):
    (tmp_path / "MAINTAINERS").write_text(TEXT)
    (tmp_path / "sound" / "kappa").mkdir(parents=True)
    adapter = MaintainersListAdapter(path=tmp_path / "MAINTAINERS")
    assert adapter.subsystems("sound/kappa/y.c") == ["kappa@lists.example.org"]


def test_list_exclusion_falls_back(lists):
    assert lists.subsystems("fs/eta/a.c") == ["eta@lists.example.org"]
    assert lists.subsystems("fs/eta/legacy/old.c") == ["fsdevel@lists.example.org"]


def test_list_regex(lists):
    assert lists.subsystems("mm/theta_alloc.c") == ["theta@lists.example.org"]
    assert lists.subsystems("fs/theta.c") == ["fsdevel@lists.example.org"]


def test_list_tie_and_two_lists(lists):
    assert lists.subsystems("net/eps/a.c") == [
        "eps-a@lists.example.org", "eps-b@lists.example.org", "zeta@lists.example.org"]


def test_list_section_without_list_takes_no_part(lists):
    assert lists.subsystems("drivers/alpha/core/delta.c") == ["alpha-core@lists.example.org"]
    assert lists.subsystems("lib/lambda.c") == ["rest@lists.example.org"]


def test_list_all_lists_ignores_specificity(lists):
    assert lists.all_lists("drivers/alpha/core/x.c") == [
        "alpha-core@lists.example.org", "alpha@lists.example.org", "rest@lists.example.org"]


@pytest.mark.parametrize("path", ["Makefile", "a/b/c/d.c", "include/beta/sub/c.h", "x"])
def test_every_file_has_a_subsystem(lists, sections, path):
    assert lists.subsystems(path)
    assert sections.subsystems(path)


@pytest.mark.parametrize("path, expected", [
    ("drivers/alpha/main.c", ["ALPHA DRIVER"]),
    ("drivers/alpha/core/x.c", ["ALPHA DRIVER CORE"]),
    ("drivers/alpha/core/delta.c", ["DELTA NO LIST"]),
    ("lib/lambda.c", ["LAMBDA KEYWORD"]),
    ("net/eps/a.c", ["EPSILON TWO LISTS", "ZETA TIE"]),
    ("fs/eta/legacy/old.c", ["FILESYSTEMS"]),
    ("Makefile", ["THE REST"]),
])
def test_sections(sections, path, expected):
    assert sections.subsystems(path) == expected


@pytest.mark.parametrize("depth, path, expected", [
    (2, "drivers/net/ethernet/x.c", ["drivers/net"]),
    (2, "kernel/fork.c", ["kernel"]),
    (1, "drivers/net/x.c", ["drivers"]),
    (3, "drivers/net/ethernet/x.c", ["drivers/net/ethernet"]),
    (2, "Makefile", [ROOT_LABEL]),
])
def test_top_dir(depth, path, expected):
    assert TopDirAdapter(depth).subsystems(path) == expected


def test_top_dir_rejects_zero():
    with pytest.raises(ValueError):
        TopDirAdapter(0)


def test_factory():
    assert make_subsystem_adapter("maintainers-list", text=TEXT).name == "maintainers-list"
    assert make_subsystem_adapter("maintainers-section", path=FIXTURE).name == "maintainers-section"
    top = make_subsystem_adapter("top-dir", depth=3)
    assert top.name == "top-dir-3" and top.depth == 3
    assert make_subsystem_adapter("top-dir").name == "top-dir-2"
    named = make_subsystem_adapter("top-dir-4")
    assert named.name == "top-dir-4" and named.depth == 4
    assert make_subsystem_adapter("top-dir-3", depth=3).depth == 3
    with pytest.raises(ValueError):
        make_subsystem_adapter("top-dir-3", depth=2)
    with pytest.raises(ValueError):
        make_subsystem_adapter("nope")


def test_text_or_path_required():
    with pytest.raises(ValueError):
        MaintainersListAdapter()
    with pytest.raises(ValueError):
        MaintainersListAdapter(TEXT, path=FIXTURE)
