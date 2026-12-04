import duckdb
import pytest
from test_patchflow import ALICE, BOB, CAROL, LINUS, Repo

from kota.adapters.subsystem import NO_RECENT_PATCH, PatchflowTreeAdapter, make_subsystem_adapter
from kota.stages import extra_rule
from kota.stages.patchflow import MAINLINE
from kota.stages.patchflow_tree import build, choose_trees, release_patches, release_tags, window

YEAR = 365 * 86400
A = "$KORG/alice/a:a-next"
C = "$KORG/carol/c:c-next"


def change(r, path, author):
    f = r.path / path
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a") as fh:
        fh.write(f"{author[0]} {r.t}\n")
    r.run("add", path)
    r.run("commit", "-q", "-m", f"change {path}", author=author)


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    r = Repo(tmp_path_factory.mktemp("pft") / "linux")
    r.commit("README", LINUS)
    r.run("tag", "v4.0")
    r.commit("init/old.c", LINUS)
    r.run("tag", "v4.1")
    r.t += 3 * YEAR
    r.run("checkout", "-q", "-b", "c", "v4.1")
    change(r, "drivers/x/one.c", CAROL)
    r.run("checkout", "-q", "-b", "a", "v4.1")
    r.merge("c", "Merge branch 'c-next' of git://git.kernel.org/pub/scm/linux/kernel/git/carol/c", ALICE)
    change(r, "drivers/x/one.c", ALICE)
    r.commit("drivers/x/two.c", ALICE)
    r.run("checkout", "-q", "master")
    r.merge("a", "Merge branch 'a-next' of git://git.kernel.org/pub/scm/linux/kernel/git/alice/a", LINUS)
    r.run("tag", "v4.2")
    r.run("checkout", "-q", "-b", "b", "v4.2")
    change(r, "drivers/x/one.c", BOB)
    r.commit("fs/y/y.c", BOB)
    r.run("checkout", "-q", "master")
    r.merge("b", "Merge branch 'b-next' of https://example.org/bob/b", LINUS)
    change(r, "drivers/x/two.c", LINUS)
    r.run("tag", "v4.3")
    return r


def test_window_takes_the_releases_of_the_last_years(repo):
    tags = release_tags(repo.path / ".git")
    assert [t for t, _ in tags] == ["v4.0", "v4.1", "v4.2", "v4.3"]
    assert window(tags, "v4.3", 2) == [("v4.1", "v4.2"), ("v4.2", "v4.3")]
    assert window(tags, "v4.3", 5) == [("v4.0", "v4.1"), ("v4.1", "v4.2"), ("v4.2", "v4.3")]
    with pytest.raises(ValueError):
        window(tags, "v9.0", 2)


def test_release_patches_name_the_top_and_applied_trees(repo):
    rows = release_patches(repo.path / ".git", "v4.1", "v4.2")
    got = sorted((r["path"], r["top_tree"], r["applied_tree"]) for r in rows)
    assert got == [("drivers/x/one.c", A, A), ("drivers/x/one.c", A, C), ("drivers/x/two.c", A, A)]


def test_choose_trees_ties_go_to_the_most_recent_patch(repo):
    git = repo.path / ".git"
    patches = release_patches(git, "v4.1", "v4.2") + release_patches(git, "v4.2", "v4.3")
    uni = {"drivers/x/one.c", "drivers/x/two.c", "fs/y/y.c", "drivers/x/three.c"}
    top = choose_trees(patches, "top", uni)
    assert top["drivers/x/one.c"][:3] == (A, 2, 3)
    assert top["drivers/x/two.c"][:3] == (MAINLINE, 1, 2)  # 1 - 1: the later mainline patch wins
    leaf = choose_trees(patches, "leaf", uni)
    assert leaf["drivers/x/one.c"][:3] == ("example.org/bob/b:b-next", 1, 3)  # 1 - 1 - 1: the latest
    assert "drivers/x/three.c" not in top


def test_adapter_falls_back_to_the_folder_majority():
    a = PatchflowTreeAdapter({"d/a.c": "t2", "d/b.c": "t1", "d/c.c": "t1", "e/x.c": "t3"}, level="leaf", years=2)
    assert a.name == "patchflow-tree-leaf-2y"
    assert [a.subsystems(p)[0] for p in ("d/a.c", "d/z.c", "e/q.c", "f/q.c")] == ["t2", "t1", "t3", NO_RECENT_PATCH]
    assert [a.source(p) for p in ("d/a.c", "d/z.c", "f/q.c")] == ["patch", "folder", "none"]
    tie = PatchflowTreeAdapter({"d/a.c": "tb", "d/b.c": "ta"})
    assert tie.subsystems("d/c.c") == ["ta"]
    with pytest.raises(ValueError):
        PatchflowTreeAdapter(level="mid")


def test_build_writes_the_map_and_the_adapter_reads_it(repo, tmp_path):
    run = tmp_path / "run"
    (run / "tables").mkdir(parents=True)
    paths = ["drivers/x/one.c", "drivers/x/two.c", "drivers/x/three.c", "fs/y/y.c", "init/old.c", "README"]
    duckdb.sql(f"COPY (SELECT unnest({paths}) AS path) TO '{run / 'tables' / 'files.parquet'}' (FORMAT parquet)")
    stats = build(run, repo.path / ".git", "v4.3", years=2)
    assert stats["window"] == "v4.1..v4.3" and stats["releases"] == ["v4.2", "v4.3"]
    top = stats["rules"]["patchflow-tree-top-2y"]
    assert top["sources"] == {"patch": 3, "folder": 1, "none": 2}
    a = extra_rule.build_adapter("patchflow-tree-top-2y", run, "256MB")
    assert a.name == "patchflow-tree-top-2y"
    assert [a.subsystems(p)[0] for p in paths] == [A, MAINLINE, A, "example.org/bob/b:b-next", NO_RECENT_PATCH,
                                                   NO_RECENT_PATCH]
    leaf = make_subsystem_adapter("patchflow-tree-leaf-2y", path=run / "patchflow-tree" / "file_trees.parquet")
    assert leaf.subsystems("drivers/x/one.c") == ["example.org/bob/b:b-next"]
    text = str(duckdb.sql(f"SELECT * FROM '{run / 'patchflow-tree' / 'patches.parquet'}'").fetchall())
    assert "@" not in text and "Alice" not in text
