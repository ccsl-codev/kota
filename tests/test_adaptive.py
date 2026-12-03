import random

import pytest

from kota.adapters.subsystem import (
    ROOT_LABEL,
    AdaptiveDirAdapter,
    format_units,
    make_subsystem_adapter,
    parse_units,
)


def adapter(sizes, lo=10, hi=100, **kw):
    return AdaptiveDirAdapter(sizes, min_units=lo, max_units=hi, **kw)


def label(a, path):
    [sub] = a.subsystems(path)
    return sub


TREE = {
    "Makefile": 3,
    "README": 2,
    "fs/ext4/inode.c": 60,
    "fs/ext4/super.c": 30,
    "fs/fat/fat.c": 6,
    "fs/open.c": 5,
    "fs/namei.c": 25,
    "drivers/net/a.c": 50,
    "drivers/net/b.c": 50,
    "drivers/gpu/x.c": 40,
    "drivers/gpu/y.c": 20,
    "kernel/sched.c": 8,
}


def test_folder_at_or_below_max_is_one_subsystem():
    a = adapter(TREE)
    assert label(a, "fs/ext4/inode.c") == "fs/ext4"
    assert label(a, "drivers/gpu/y.c") == "drivers/gpu"


def test_folder_above_max_splits_into_subfolders_and_files():
    a = adapter(TREE)
    assert label(a, "fs/namei.c") == "fs/namei.c"
    assert label(a, "drivers/net/a.c") == "drivers/net"
    assert a.units()["drivers/net"] == 100


def test_small_children_form_other():
    a = adapter(TREE)
    assert label(a, "fs/fat/fat.c") == "fs/(other)"
    assert label(a, "fs/open.c") == "fs/(other)"
    assert label(a, "Makefile") == f"{ROOT_LABEL}/(other)"
    assert label(a, "kernel/sched.c") == f"{ROOT_LABEL}/(other)"
    assert a.units()[f"{ROOT_LABEL}/(other)"] == 13


def test_small_other_takes_the_smallest_unsplit_sibling():
    sizes = {"d/big1.c": 60, "d/big2.c": 50, "d/tiny.c": 1}
    a = adapter(sizes)
    assert label(a, "d/tiny.c") == "d/(other)" == label(a, "d/big2.c")
    units = a.units()
    assert units == {"d/big1.c": 60, "d/(other)": 51}
    assert min(units.values()) >= 10


def test_small_other_stays_when_no_sibling_is_left():
    a = adapter({"d/big.c": 99, "d/tiny.c": 2})
    assert a.units() == {"d/big.c": 99, "d/(other)": 2}


def test_folder_of_small_children_stays_whole_above_max():
    sizes = {f"inc/h{i:02}.h": 5 for i in range(30)}
    a = adapter(sizes)
    assert a.units() == {"inc": 150}


def test_root_at_or_below_max_is_one_subsystem():
    a = adapter({"a/x.c": 5, "b.c": 5})
    assert label(a, "a/x.c") == ROOT_LABEL
    assert AdaptiveDirAdapter().subsystems("any/file.c") == [ROOT_LABEL]


def test_unknown_paths_follow_the_split():
    a = adapter(TREE)
    assert label(a, "fs/ext4/new.c") == "fs/ext4"
    assert label(a, "fs/new/x.c") == "fs/(other)"
    assert label(a, "new.c") == f"{ROOT_LABEL}/(other)"
    assert label(a, "drivers/net/c.c") == "drivers/net"


def test_units_add_up_and_labels_follow_paths():
    rng = random.Random(7)
    sizes = {}
    for i in range(400):
        depth = rng.randint(1, 5)
        path = "/".join(f"d{rng.randint(0, 3)}" for _ in range(depth - 1))
        sizes[(path + "/" if path else "") + f"f{i}.c"] = rng.randint(0, 40)
    a = adapter(sizes, lo=50, hi=1000)
    assert sum(a.units().values()) == sum(sizes.values())
    for p in sizes:
        lab = label(a, p)
        base = lab.removesuffix("/(other)")
        assert lab == ROOT_LABEL or base == ROOT_LABEL or p == base or p.startswith(base + "/")


def test_deterministic():
    items = list(TREE.items())
    first = adapter(dict(items)).units()
    random.Random(3).shuffle(items)
    again = adapter(dict(items))
    assert again.units() == first
    assert [label(again, p) for p in sorted(TREE)] == [label(adapter(TREE), p) for p in sorted(TREE)]


BIG = {
    "drivers/wifi/core.c": 80,
    "drivers/wifi/phy.c": 70,
    "drivers/wifi/fw.c": 60,
    "drivers/eth/e.c": 30,
}

MAINTAINERS = """\
WIFI DRIVER
M:\tA <a@example.org>
F:\tdrivers/wifi/

ETH DRIVER
M:\tB <b@example.org>
F:\tdrivers/eth/
F:\tinclude/eth.h
"""


def test_maintainers_section_keeps_folder_whole():
    a = adapter(BIG, hi=150, text=MAINTAINERS)
    assert a.units() == {"drivers/wifi": 210, "drivers/eth": 30}
    plain = adapter(BIG, hi=150)
    assert label(plain, "drivers/wifi/core.c") == "drivers/wifi/core.c"
    off = adapter(BIG, hi=150, text=MAINTAINERS, respect_maintainers=False)
    assert off.units() == plain.units()
    assert off.name.endswith("-nomnt")


def test_maintainers_override_stops_at_hard_max():
    a = adapter(BIG, hi=150, hard_max_units=200, text=MAINTAINERS)
    assert label(a, "drivers/wifi/core.c") == "drivers/wifi/core.c"


def test_maintainers_section_must_cover_exactly_the_folder():
    extra = MAINTAINERS.replace("F:\tdrivers/wifi/\n", "F:\tdrivers/wifi/\nF:\tinclude/wifi.h\n")
    a = adapter(BIG, hi=150, text=extra, files=[*BIG, "include/wifi.h"])
    assert label(a, "drivers/wifi/core.c") == "drivers/wifi/core.c"
    deeper = MAINTAINERS + "\nWIFI FIRMWARE\nM:\tC <c@example.org>\nF:\tdrivers/wifi/fw.c\n"
    b = adapter(BIG, hi=150, text=deeper)
    assert label(b, "drivers/wifi/core.c") == "drivers/wifi/core.c"
    glob = MAINTAINERS.replace("F:\tdrivers/wifi/\n", "F:\tdrivers/wifi/*.c\n")
    c = adapter(BIG, hi=150, text=glob)
    assert label(c, "drivers/wifi/core.c") == "drivers/wifi/core.c"


def test_units_format_and_parse():
    assert [format_units(n) for n in (50_000, 2_000_000, 1_500_000, 999)] == ["50k", "2m", "1500k", "999"]
    assert [parse_units(s) for s in ("50k", "2m", "1500k", "7")] == [50_000, 2_000_000, 1_500_000, 7]
    with pytest.raises(ValueError):
        parse_units("2.5m")


def test_name_and_factory():
    assert AdaptiveDirAdapter().name == "adaptive-dir-50k-2m"
    assert make_subsystem_adapter("adaptive-dir").name == "adaptive-dir-50k-2m"
    a = make_subsystem_adapter("adaptive-dir-25k-1m", sizes=TREE)
    assert (a.name, a.min_units, a.max_units, a.hard_max_units) == ("adaptive-dir-25k-1m", 25_000, 1_000_000, 4_000_000)
    h = make_subsystem_adapter("adaptive-dir-50k-2m-hard5m")
    assert (h.name, h.hard_max_units, h.respect_maintainers) == ("adaptive-dir-50k-2m-hard5m", 5_000_000, True)
    n = make_subsystem_adapter("adaptive-dir-50k-2m-nomnt")
    assert (n.name, n.respect_maintainers) == ("adaptive-dir-50k-2m-nomnt", False)
    assert make_subsystem_adapter("adaptive-dir-50k-2m", min_units=50_000).min_units == 50_000
    with pytest.raises(ValueError):
        make_subsystem_adapter("adaptive-dir-50k-2m", max_units=3)
    with pytest.raises(ValueError):
        make_subsystem_adapter("adaptive-dir-50k-2m-hard5m-nomnt")
    with pytest.raises(ValueError):
        AdaptiveDirAdapter(min_units=10, max_units=5)
