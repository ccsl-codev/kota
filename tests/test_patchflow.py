import json
import os
import subprocess

import duckdb
import pytest

from kota.adapters.base import FREE_PROVIDER, INDEPENDENT
from kota.metrics.core import elephant_factor
from kota.stages.measure import ALL
from kota.stages.patchflow import (
    MAINLINE,
    alignment,
    build_flow,
    classify,
    compare_treeplot,
    flow_graph,
    normalize_ref,
    normalize_repo,
    parse_merge,
    parse_treeplot,
    patch_flow,
    read_commits,
    read_merges,
    render_svg,
)

LINUS = ("Linus T", "linus@lf.test")
ALICE = ("Alice A", "alice@a-corp.test")
DAN = ("Dan D", "dan@a-corp.test")
ERIN = ("Erin E", "erin@other.test")
CAROL = ("Carol C", "carol@c-corp.test")
BOB = ("Bob B", "kota-test-bob@b-corp.test")
BOB_KORG = ("Bob B", "kota-test-bob@kernel.org")
TOM = ("Tom T", "kota-test-tom@gmail.com")
KIM = ("Kim K", "kim@lf.test")
FIRMS = {"a-corp.test": "a-corp", "other.test": "other", "c-corp.test": "c-corp", "b-corp.test": "b-corp",
         "lf.test": "lf", "gmail.com": FREE_PROVIDER, "kernel.org": "lf-korg"}
SIG = "-----BEGIN PGP SIGNATURE-----\n\nZmFrZQ==\n-----END PGP SIGNATURE-----"


class Ident:
    name = "fake-identity"

    def person(self, author_name, author_email):
        return "p-" + author_email.split("@")[0]


class Aff:
    name = "fake-firms"

    def organization(self, author_email, when=None):
        return FIRMS.get(author_email.split("@")[1], INDEPENDENT)


class TopDir:
    name = "maintainers-section"

    def subsystems(self, path):
        return ["/".join(path.split("/")[:2])]


class Repo:
    def __init__(self, path):
        self.path = path
        path.mkdir(parents=True)
        self.t = 1_700_000_000
        self.run("init", "-q", "-b", "master")

    def run(self, *args, author=LINUS, committer=None, input=None):
        committer = committer or author
        self.t += 60
        env = {**os.environ, "GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1],
               "GIT_COMMITTER_NAME": committer[0], "GIT_COMMITTER_EMAIL": committer[1],
               "GIT_AUTHOR_DATE": f"{self.t} +0000", "GIT_COMMITTER_DATE": f"{self.t} +0000",
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run(["git", "-C", str(self.path), *args], check=True, capture_output=True,
                              env=env, input=input, text=True).stdout.strip()

    def commit(self, path, author, committer=None):
        f = self.path / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(path + "\n")
        self.run("add", path)
        self.run("commit", "-q", "-m", f"add {path}", author=author, committer=committer)

    def merge(self, branch, message, committer, tag=None):
        self.run("merge", "-q", "--no-ff", "-m", message, branch, author=committer)
        if tag is None:
            return
        name, tagger, signed = tag
        head = self.run("rev-parse", "HEAD")
        raw = self.run("cat-file", "commit", head)
        tip = self.run("rev-parse", branch)
        body = f"{name} for you\n" + (SIG + "\n" if signed else "")
        mt = (f"mergetag object {tip}\n type commit\n tag {name}\n tagger {tagger[0]} <{tagger[1]}> {self.t} +0000\n \n"
              + "".join(f" {line}\n" for line in body.rstrip("\n").split("\n")))
        head_lines, _, msg = raw.partition("\n\n")
        new = head_lines + "\n" + mt.rstrip("\n") + "\n\n" + msg + "\n"
        sha = self.run("hash-object", "-t", "commit", "-w", "--stdin", input=new)
        self.run("update-ref", "HEAD", sha)


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    r = Repo(tmp_path_factory.mktemp("pf") / "linux")
    r.commit("README", LINUS)
    r.run("tag", "v1")
    r.commit("init/main.c", LINUS)
    r.run("checkout", "-q", "-b", "c", "v1")
    r.commit("drivers/c/c.c", CAROL)
    r.run("checkout", "-q", "-b", "a", "v1")
    r.commit("drivers/a/a1.c", DAN, committer=ALICE)
    r.merge("c", "Merge branch 'c-next' of git://git.kernel.org/pub/scm/linux/kernel/git/carol/c into a-next", ALICE)
    r.commit("drivers/a/a2.c", ERIN, committer=ALICE)
    r.run("checkout", "-q", "-b", "topic", "v1")
    r.commit("fs/b/t.c", TOM, committer=BOB)
    r.run("checkout", "-q", "-b", "b", "v1")
    r.commit("fs/b/b.c", BOB)
    r.merge("topic", "Merge branch 'topic' into b-next", BOB)
    r.run("checkout", "-q", "master")
    r.merge("a", "Merge tag 'a-fixes-1.0' of git://git.kernel.org/pub/scm/linux/kernel/git/alice/a", LINUS,
            tag=("a-fixes-1.0", ALICE, True))
    r.merge("b", "Merge tag 'b-next-2024-01-02' of https://example.org/bob/b.git", LINUS,
            tag=("b-next-2024-01-02", BOB_KORG, False))
    r.run("checkout", "-q", "-b", "akpm")
    r.commit("mm/k.c", KIM)
    r.run("checkout", "-q", "master")
    r.merge("akpm", "Merge branch 'akpm' (patches from Andrew)", LINUS)
    r.run("tag", "v2")
    return r


def _flow(repo, tmp_path_factory, **kw):
    git_dir = repo.path / ".git"
    commits = read_commits(git_dir, "v1", "v2")
    merges = read_merges(git_dir, [s for s, c in commits.items() if len(c.parents) > 1])
    to = repo.run("rev-parse", "v2^{commit}")
    out = tmp_path_factory.mktemp("out")
    res = patch_flow(release="v2", commits=commits, merges=merges, to_sha=to, identity=Ident(),
                     affiliations=[Aff()], sections=TopDir(), adaptive=None,
                     code_holders={("fake-firms", "drivers/a"): {"a-corp": 10.0, "other": 5.0}},
                     out_dir=out, **kw)
    return res, out, commits, merges


@pytest.fixture(scope="module")
def flow(repo, tmp_path_factory):
    return _flow(repo, tmp_path_factory)


@pytest.fixture(scope="module")
def flow_korg(repo, tmp_path_factory):
    return _flow(repo, tmp_path_factory, korg_reassign=True)


def _trees(out):
    rel = duckdb.sql(f"SELECT * FROM '{out}/trees.parquet'")
    cols = [d[0] for d in rel.description]
    return {r["tree_id"]: r for r in (dict(zip(cols, v)) for v in rel.fetchall())}


def test_treeplot_patterns():
    assert classify("Merge tag 'scsi-fixes' of git://git.kernel.org/pub/scm/linux/kernel/git/jejb/scsi") \
        == "git://git.kernel.org/pub/scm/linux/kernel/git/jejb/scsi"
    assert classify("Merge branch 'x' of https://github.com/o/r into net-next") == "https://github.com/o/r"
    assert classify("Merge branch 'akpm' (patches from Andrew)") is None
    assert classify("Merge branch 'topic' into b-next") is None
    assert classify("Fix the frobnicator\n\nMerge git://h.test/r") == "git://h.test/r"  # every line is read
    assert normalize_repo("git://git.kernel.org/pub/scm/linux/kernel/git/jejb/scsi.git") == "$KORG/jejb/scsi"
    assert normalize_repo("https://gitlab.freedesktop.org/drm/kernel/") == "gitlab.freedesktop.org/drm/kernel"
    assert normalize_repo("gitolite.kernel.org:/pub/scm/fs/xfs/xfs-linux") == "$KORG/xfs/xfs-linux"


@pytest.mark.parametrize("ref, want", [
    ("spi-fix-v7.3-rc7", "spi-fix"), ("i2c-fixes-7.3-rc8", "i2c-fixes"), ("firewire-fixes-7.3-final", "firewire-fixes"),
    ("drm-next-2026-09-26", "drm-next"), ("mm-stable-2026-09-30-12-00", "mm-stable"), ("for-7.3/block-20260801",
     "for-block"), ("powerpc-7.3-2", "powerpc"), ("x86_urgent_for_v7.3_rc2", "x86_urgent"), ("", "(default)"),
    ("v7.3-rockchip-dts64-1", "rockchip-dts64"), ("mm-stable-6d098029de09", "mm-stable"),
    ("ieee802154-for-net", "ieee802154-for-net"), ("linux-2-someone@example.org", "(default)")])
def test_normalize_ref(ref, want):
    assert normalize_ref(ref) == want


def test_parse_merge_reads_mergetag():
    raw = (b"tree t\nparent p\nparent q\nauthor L <l@x> 1 +0000\ncommitter L <l@x> 1 +0000\n"
           b"mergetag object q\n type commit\n tag foo-1.0\n tagger T T <t@y.test> 5 +0100\n \n hi\n"
           b" -----BEGIN PGP SIGNATURE-----\n \n abc\n -----END PGP SIGNATURE-----\n\nMerge tag 'foo-1.0' of git://h/r\n")
    m = parse_merge(raw)
    assert (m.signed, m.tag, m.tagger, m.message.startswith("Merge tag")) == (True, "foo-1.0", ("T T", "t@y.test"), True)
    assert parse_merge(raw.replace(b"BEGIN PGP", b"BEGIN NOT")).signed is False


def test_flow_nests_and_folds_internal_merges(flow):
    res, _, commits, merges = flow
    root = res["root"]
    assert len([c for c in commits.values() if len(c.parents) < 2]) == 7
    assert sorted(commits[c].files[0] for c in root.commits) == ["init/main.c", "mm/k.c"]
    a, b = sorted(root.children, key=lambda n: n.tree)
    assert a.tree == "$KORG/alice/a:a-fixes" and b.tree == "example.org/bob/b:b-next"
    assert sorted(commits[c].files[0] for c in a.commits) == ["drivers/a/a1.c", "drivers/a/a2.c"]
    assert sorted(commits[c].files[0] for c in b.commits) == ["fs/b/b.c", "fs/b/t.c"]  # 'topic' folded into b
    [c] = a.children
    assert (c.tree, c.depth, c.owner, c.owner_source, c.puller) == ("$KORG/carol/c:c-next", 2, CAROL,
                                                                    "head-committer", ALICE)
    assert (a.signed, a.owner, a.owner_source, b.signed, b.owner) == (True, ALICE, "tagger", False, BOB_KORG)


def test_trees_table(flow):
    res, out, _, _ = flow
    rel = duckdb.sql(f"SELECT * FROM '{out}/trees.parquet'")
    cols = [d[0] for d in rel.description]
    rows = {r["tree_id"]: r for r in (dict(zip(cols, v)) for v in rel.fetchall())}
    m, a, b, c = rows[MAINLINE], rows["$KORG/alice/a:a-fixes"], rows["example.org/bob/b:b-next"], rows["$KORG/carol/c:c-next"]
    assert (m["level"], m["patches"], m["patches_direct"], m["parent_tree_id"]) == (0, 7, 2, None)
    assert (a["level"], a["parent_tree_id"], a["patches"], a["patches_direct"], a["treeplot_count"]) == (1, MAINLINE, 3, 2, 5)
    assert (a["signed_merges"], a["unsigned_merges"], a["tree_signed"]) == (1, 0, True)
    assert (b["signed_merges"], b["unsigned_merges"], b["tree_signed"], b["treeplot_count"]) == (0, 1, False, 3)
    assert (c["level"], c["parent_tree_id"], c["patches"], c["tree_signed"]) == (2, "$KORG/alice/a:a-fixes", 1, False)
    assert (a["owner"], a["owner_firm"], a["puller"], a["puller_firm"]) == ("p-alice", "a-corp", "p-linus", "lf")
    assert (a["same_firm_patches"], a["same_firm_base"]) == (1, 3)
    assert (b["same_firm_patches"], b["same_firm_base"]) == (0, 2)
    assert (b["owner"], b["owner_firm"], b["owner_firm_email"]) == ("p-kota-test-bob", "lf-korg", "lf-korg")  # the orgdb firm
    assert c["same_firm_share"] == 1.0
    assert (a["authors"], a["author_firms"], a["files"], a["sections"]) == (3, 3, 3, 2)
    assert (b["author_firms"], b["author_top_firm"], b["author_top_firm_share"]) == (1, "b-corp", 1.0)
    assert json.loads(b["author_firm_shares"]) == [{"firm": "b-corp", "patches": 1}, {"firm": FREE_PROVIDER, "patches": 1}]
    shares = json.loads(a["author_firm_shares"])
    assert sum(x["patches"] for x in shares) == a["patches"]
    assert [x["patches"] for x in shares] == sorted((x["patches"] for x in shares), reverse=True)
    k = res["kernel"]["fake-firms"]
    assert (k["korg_reassign"], k["owners_relay_email"], k["owners_relay_resolved"]) == (False, 1, None)
    assert k["same_firm_share_rows"] == pytest.approx(2 / 6)
    assert (k["applied_firm"]["same_firm_share"], k["applied_firm"]["same_firm_base"]) == (pytest.approx(2 / 5), 5)
    assert (k["top_firm"]["same_firm_share"], k["top_firm"]["same_firm_base"]) == (pytest.approx(1 / 5), 5)
    assert res["rows"]["merges"] == 3
    n_tp = duckdb.sql(f"SELECT count(*), count(*) FILTER (direct) FROM '{out}/tree_patches.parquet'").fetchall()[0]
    assert n_tp == (7 + 3 + 1 + 2, 2 + 2 + 1 + 2)


def test_korg_reassign_option(flow_korg):
    res, out, _, _ = flow_korg
    b = _trees(out)["example.org/bob/b:b-next"]
    assert (b["owner"], b["owner_firm"], b["owner_firm_email"]) == ("p-kota-test-bob", "b-corp", "lf-korg")  # kernel.org relay
    assert (b["same_firm_patches"], b["same_firm_base"]) == (1, 2)
    k = res["kernel"]["fake-firms"]
    assert (k["korg_reassign"], k["owners_relay_email"], k["owners_relay_resolved"]) == (True, 1, 1)
    assert k["same_firm_share_rows"] == pytest.approx(3 / 6)
    assert (k["applied_firm"]["same_firm_share"], k["applied_firm"]["same_firm_base"]) == (pytest.approx(3 / 5), 5)
    assert (k["top_firm"]["same_firm_share"], k["top_firm"]["same_firm_base"]) == (pytest.approx(2 / 5), 5)


def test_no_names_or_emails_in_tables(flow):
    _, out, _, _ = flow
    for t in ("trees", "merges", "tree_patches", "authority"):
        text = str(duckdb.sql(f"SELECT * FROM '{out}/{t}.parquet'").fetchall())
        assert "@" not in text and "Alice A" not in text and "Linus T" not in text


def test_authority(flow):
    res, _, _, _ = flow
    rows = {(r["subsystem"], r["hop"], r["layer"]): r for r in res["tables"]["authority"]}
    allf = rows[(ALL, "applied", "firm")]
    assert allf["patches"] == 7 and allf["trees"] == 4
    assert allf["elephant_factor"] == elephant_factor({"lf": 2, "a-corp": 2, "b-corp": 2, "c-corp": 1})
    top = rows[(ALL, "top", "firm")]
    assert (top["trees"], top["top_tree"], top["top_holder"]) == (3, "$KORG/alice/a:a-fixes", "a-corp")
    da = rows[("drivers/a", "applied", "firm")]
    assert (da["patches"], da["top_holder"], da["top_share"]) == (2, "a-corp", 1.0)
    assert (da["top_match"], da["overlap"], da["code_share_of_owner_firms"]) == (True, pytest.approx(2 / 3), pytest.approx(2 / 3))
    assert rows[("drivers/a", "applied", "person")]["truck_factor"] == 1
    assert rows[("drivers/c", "top", "person")]["top_holder"] == "p-alice"
    assert rows[("drivers/c", "applied", "person")]["top_holder"] == "p-carol"


def test_alignment_edges():
    assert alignment({}, {"x": 1})["overlap"] is None
    r = alignment({"x": 3, "y": 1, INDEPENDENT: 9}, {"y": 1})
    assert (r["top_match"], r["overlap"], r["code_share_of_owner_firms"]) == (False, 0.25, 0.25)


def test_svg_and_graph(flow):
    res, _, _, _ = flow
    g = flow_graph(res["tables"]["trees"])
    assert {e["source"]: e["target"] for e in g["edges"]}["$KORG/carol/c:c-next"] == "$KORG/alice/a:a-fixes"
    svg = render_svg(g, "Patch flow into the mainline for v2", "test")
    assert svg.startswith("<svg") and "example.org/bob/b:b-next" in svg and "#b3261e" in svg
    assert ">3</text>" in svg and "7 patches, 2 applied directly" in svg and "p-alice" not in svg


def test_compare_treeplot(flow):
    res, _, _, _ = flow
    text = ("Tree flow\n   5 ** $KORG/alice/a\n     2 $KORG/carol/c\n   3 example.org/bob/b.git\n"
            "Skip $KORG/x/y 1 ['mainline']\n   9 ** $KORG/x/y\n   2 Applied by Linus\n154 repos total\n")
    assert parse_treeplot(text)[1] == (1, 2, False, "$KORG/carol/c")
    cmp = compare_treeplot(text, res["tables"]["trees"])
    assert cmp["only_treeplot"] == ["$KORG/x/y"] and cmp["signed_mismatch"] == []
    assert cmp["top20"][1] == {"repo": "$KORG/alice/a", "treeplot": 5, "ours_treeplot_count": 5, "ours_patches": 3,
                               "treeplot_signed": True, "ours_signed": True}


def test_build_flow_reaches_every_commit(flow):
    _, _, commits, merges = flow
    to = next(s for s, c in commits.items() if not any(s in x.parents for x in commits.values()))
    root = build_flow(commits, merges, to)
    assert len(root.flow()) == 7
