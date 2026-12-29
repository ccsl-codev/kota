import duckdb

from kota.site.build import tree_labels
from kota.stages import tree_names as tn

MAINTAINERS = """\
IIO SUBSYSTEM AND DRIVERS
M:\tA Maintainer <a@example.invalid>
T:\tgit git://git.kernel.org/pub/scm/linux/kernel/git/jic23/iio.git togreg
F:\tdrivers/iio/

IIO ACCEL DRIVERS
T:\tgit git://git.kernel.org/pub/scm/linux/kernel/git/jic23/iio.git
F:\tdrivers/iio/accel/

NETWORKING DRIVERS
T:\tgit git://git.kernel.org/pub/scm/linux/kernel/git/netdev/net.git
T:\tgit git://git.kernel.org/pub/scm/linux/kernel/git/netdev/net-next.git
F:\tdrivers/net/

NETWORKING [GENERAL]
T:\tgit git://git.kernel.org/pub/scm/linux/kernel/git/netdev/net-next.git
F:\tnet/

FIREWIRE MEDIA DRIVERS
T:\tgit git://git.kernel.org/pub/scm/linux/kernel/git/mchehab/linux-media.git
F:\tdrivers/media/firewire/

NO TREE
F:\tlib/
"""


def test_parse_t_line_reads_repository_and_branch():
    assert tn.parse_t_line("git git://git.kernel.org/pub/scm/linux/kernel/git/jic23/iio.git togreg") == \
        ("$KORG/jic23/iio", "togreg")
    assert tn.parse_t_line("git https://gitlab.freedesktop.org/drm/kernel.git") == ("gitlab.freedesktop.org/drm/kernel", None)
    assert tn.parse_t_line("quilt Documentation/process") is None


def test_split_tree_keeps_a_colon_of_the_host_and_a_slash_of_the_branch():
    assert tn.split_tree("$KORG/mtd/linux:mtd/for") == ("$KORG/mtd/linux", "mtd/for")
    assert tn.split_tree("github.com:kleikamp/linux-shaggy:jfs") == ("github.com:kleikamp/linux-shaggy", "jfs")
    assert tn.split_tree("mainline") == ("mainline", None)


def rows_by_tree(trees, hand=None):
    return {r["tree"]: r for r in tn.name_trees(trees, MAINTAINERS, hand or {})}


def test_name_prefers_the_branch_then_the_files_the_section_matches():
    rows = rows_by_tree({
        "$KORG/jic23/iio:togreg": ["drivers/iio/accel/a.c", "drivers/iio/accel/b.c", "drivers/iio/adc/c.c"],
        "$KORG/jic23/iio:fixes": ["drivers/iio/accel/a.c", "drivers/iio/adc/c.c"],
        "$KORG/netdev/net-next:net-next": ["drivers/net/a.c", "drivers/net/b.c", "net/core/c.c"],
    })
    assert rows["$KORG/jic23/iio:togreg"]["name"] == "IIO SUBSYSTEM AND DRIVERS"
    assert rows["$KORG/jic23/iio:fixes"]["name"] == "IIO SUBSYSTEM AND DRIVERS"
    assert rows["$KORG/jic23/iio:fixes"]["share"] == 1.0
    assert rows["$KORG/netdev/net-next:net-next"]["name"] == "NETWORKING DRIVERS"
    assert rows["$KORG/netdev/net-next:net-next"]["source"] == "maintainers"


def test_a_section_that_matches_too_few_files_gives_no_name():
    files = ["drivers/media/firewire/x.c"] + [f"drivers/media/usb/{i}.c" for i in range(30)]
    row = rows_by_tree({"$KORG/mchehab/linux-media:media": files})["$KORG/mchehab/linux-media:media"]
    assert row["source"] == "none" and row["name"] is None
    assert row["label"] == "$KORG/mchehab/linux-media:media"
    assert "FIREWIRE MEDIA DRIVERS" in row["reason"]


def test_hand_table_wins_and_a_tree_id_wins_over_its_repository():
    hand = {"$KORG/mchehab/linux-media": ("MEDIA INPUT INFRASTRUCTURE (V4L/DVB)", "host differs"),
            "$KORG/jic23/iio": ("IIO (hand)", ""), "$KORG/jic23/iio:fixes": ("IIO FIXES (hand)", "")}
    rows = rows_by_tree({"$KORG/mchehab/linux-media:media": ["drivers/media/usb/a.c"],
                         "$KORG/jic23/iio:togreg": ["drivers/iio/adc/c.c"],
                         "$KORG/jic23/iio:fixes": ["drivers/iio/adc/c.c"]}, hand)
    assert rows["$KORG/mchehab/linux-media:media"]["name"] == "MEDIA INPUT INFRASTRUCTURE (V4L/DVB)"
    assert rows["$KORG/mchehab/linux-media:media"]["source"] == "hand"
    assert rows["$KORG/mchehab/linux-media:media"]["reason"] == "host differs"
    assert rows["$KORG/jic23/iio:togreg"]["name"] == "IIO (hand)"
    assert rows["$KORG/jic23/iio:fixes"]["name"] == "IIO FIXES (hand)"


def test_fixed_names_and_unique_labels():
    rows = rows_by_tree({
        "mainline": ["lib/a.c"], tn.NO_PATCH: ["lib/b.c"],
        "$KORG/netdev/net:net": ["drivers/net/a.c"], "$KORG/netdev/net-next:net-next": ["drivers/net/b.c"],
        "$KORG/other/x:lib": ["lib/c.c"],
    })
    assert rows["mainline"]["label"] == "Applied by Linus" and rows["mainline"]["source"] == "fixed"
    assert rows[tn.NO_PATCH]["label"] == tn.NO_PATCH
    assert rows["$KORG/netdev/net:net"]["label"] == "NETWORKING DRIVERS (net)"
    assert rows["$KORG/netdev/net-next:net-next"]["label"] == "NETWORKING DRIVERS (net-next)"
    assert rows["$KORG/other/x:lib"]["source"] == "none"
    labels = [r["label"] for r in rows.values()]
    assert len(labels) == len(set(labels))


def test_labels_add_the_tree_id_when_the_branch_repeats():
    rows = tn.label([{"tree": "a/x:main", "name": "N"}, {"tree": "b/y:main", "name": "N"}])
    assert [r["label"] for r in rows] == ["N (a/x:main)", "N (b/y:main)"]


def test_read_hand_skips_rows_without_a_name(tmp_path):
    p = tmp_path / "names.csv"
    p.write_text('tree,name,reason\n$KORG/a/b,"A, B",why\n$KORG/c/d,,\n')
    assert tn.read_hand(p) == {"$KORG/a/b": ("A, B", "why")}


def test_shipped_hand_table_reads():
    hand = tn.read_hand()
    assert hand and all(name for name, _ in hand.values())


def test_build_and_site_labels(tmp_path):
    run = tmp_path / "run"
    (run / tn.OUT).mkdir(parents=True)
    con = duckdb.connect()
    con.execute("CREATE TABLE ft AS SELECT * FROM (VALUES ('r', 'drivers/iio/a.c', '$KORG/jic23/iio:togreg'), "
                "('r', 'lib/x.c', 'mainline')) t(rule, path, tree)")
    con.execute(f"COPY ft TO '{run / tn.OUT / 'file_trees.parquet'}' (FORMAT parquet)")
    out = tn.build(run, MAINTAINERS, ["drivers/iio/a.c", "lib/x.c"], hand={})
    got = {r[0]: r[1:] for r in con.execute(f"SELECT tree, label, source FROM read_parquet('{out}')").fetchall()}
    assert got == {"$KORG/jic23/iio:togreg": ("IIO SUBSYSTEM AND DRIVERS", "maintainers"),
                   "mainline": ("Applied by Linus", "fixed")}
    labels, src = tree_labels(con, run, {"r": ["$KORG/jic23/iio:togreg"]})
    assert labels == {"r": {"$KORG/jic23/iio:togreg": ["IIO SUBSYSTEM AND DRIVERS", "maintainers", "IIO SUBSYSTEM AND DRIVERS",
                                                    "IIO SUBSYSTEM AND DRIVERS"]}}
    assert src.endswith("patchflow-tree/tree_names.parquet")
    assert tree_labels(con, tmp_path / "none", {"r": []}) == ({}, None)


def test_a_section_at_exactly_the_minimum_share_gives_a_name():
    files = ["drivers/media/firewire/x.c"] + [f"drivers/media/usb/{i}.c" for i in range(19)]
    row = rows_by_tree({"$KORG/mchehab/linux-media:media": files})["$KORG/mchehab/linux-media:media"]
    assert row["name"] == "FIREWIRE MEDIA DRIVERS" and row["share"] == 0.05
    files.append("drivers/media/usb/x.c")
    row = rows_by_tree({"$KORG/mchehab/linux-media:media": files})["$KORG/mchehab/linux-media:media"]
    assert row["name"] is None and row["source"] == "none"


def test_the_minimum_share_is_exact_for_a_limit_no_float_holds(monkeypatch):
    from fractions import Fraction

    monkeypatch.setattr(tn, "MIN_SHARE", Fraction(1, 3))
    files = ["drivers/media/firewire/x.c", "drivers/media/usb/a.c", "drivers/media/usb/b.c"]
    row = rows_by_tree({"$KORG/mchehab/linux-media:media": files})["$KORG/mchehab/linux-media:media"]
    assert row["name"] == "FIREWIRE MEDIA DRIVERS"
