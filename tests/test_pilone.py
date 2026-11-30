import pytest

from kota.adapters.subsystem import PILONE_MEIRELLES_2026, make_subsystem_adapter
from kota.metrics import holder_units, major_owners, minor_owners, owner_density


@pytest.fixture
def adapter():
    return make_subsystem_adapter("pilone-meirelles-2026")


def test_sixteen_keys_in_order():
    assert [k for k, _ in PILONE_MEIRELLES_2026] == [
        "/drivers/gpu/drm/i915", "/drivers/gpu/drm", "/drivers/media",
        "/arch/arm/mach-", "/arch/arm/plat-",
        "Documentation/ABI/testing/configfs-iio", "Documentation/ABI/testing/sysfs-bus-iio",
        "Documentation/devicetree/bindings/iio/", "Documentation/iio/", "drivers/iio/",
        "drivers/staging/iio/", "include/dt-bindings/iio/", "include/linux/iio/", "tools/iio/",
        "kernel/", "/fs/",
    ]


@pytest.mark.parametrize("path, expected", [
    ("drivers/gpu/drm/i915/i915_drv.c", ["i915"]),
    ("drivers/gpu/drm/amd/amdgpu/amdgpu.h", ["drm"]),
    ("drivers/media/rc/ir-nec-decoder.c", ["media"]),
    ("arch/arm/mach-omap2/pm.c", ["armSoC"]),
    ("arch/arm/plat-orion/time.c", ["armSoC"]),
    ("drivers/iio/adc/ad7091r5.c", ["iio"]),
    ("Documentation/ABI/testing/sysfs-bus-iio-adc", ["iio"]),
    ("include/linux/iio/iio.h", ["iio"]),
    ("kernel/fork.c", ["kernel"]),
    ("arch/x86/kernel/setup.c", ["kernel"]),
    ("rust/kernel/lib.rs", ["kernel"]),
    ("tools/testing/selftests/kernel/x.sh", ["kernel"]),
    ("fs/ext4/inode.c", ["fss"]),
    ("tools/perf/util/fs/fs.c", ["fss"]),
    ("arch/arm/mach-omap2/kernel/x.c", ["armSoC"]),
    ("drivers/staging/media/ipu3/x.c", []),
    ("drivers/staging/media/fs/x.c", ["fss"]),
    ("drivers/staging/iio/frequency/ad9832.c", ["iio"]),
    ("include/drm/drm_drv.h", []),
    ("include/media/v4l2-dev.h", []),
    ("Documentation/gpu/drm-kms.rst", []),
    ("arch/arm/kernel/setup.c", ["kernel"]),
    ("mm/memory.c", []),
    ("Makefile", []),
    ("/drivers/gpu/drm/drm_drv.c", ["drm"]),
])
def test_first_match_wins(adapter, path, expected):
    assert adapter.subsystems(path) == expected


def test_top_directories_without_slash_are_other(adapter):
    assert adapter.subsystems("kernel") == []
    assert adapter.subsystems("fs") == []
    assert adapter.subsystems("drivers/gpu/drm") == ["drm"]


def test_majority_is_strict():
    units = {"a": 1, "b": 1}
    assert major_owners(units) == ["a", "b"]
    assert major_owners(units, strict=False) == ["a"]
    assert minor_owners(units) == []
    assert minor_owners(units, strict=False) == ["b"]


def test_ties_sort_by_holder():
    assert major_owners({"z": 3, "b": 3, "a": 1}) == ["b", "z"]
    assert minor_owners({"z": 3, "b": 3, "a": 1}) == ["a"]


def test_total_is_the_denominator():
    units = {"a": 5, "b": 5}
    assert major_owners(units, total=11) == ["a", "b"]
    assert major_owners(units, total=9) == ["a"]


def test_share_never_passed_takes_everyone():
    assert major_owners({"a": 2, "b": 1}, total=10) == ["a", "b"]


def test_empty_and_zero_total():
    assert major_owners({}) == []
    assert major_owners({"a": 0}, total=0) == []
    assert owner_density({"a": 3}, total=0) is None


def test_exclude():
    units = {"none": 10, "f1": 3, "f2": 2}
    assert major_owners(units, exclude={"none"}) == ["f1"]
    assert minor_owners(units, exclude={"none"}) == ["f2"]
    assert owner_density(units, exclude={"none"}) == {"major": 1 / 5, "minor": 1 / 5}


def test_density():
    assert owner_density({"a": 3, "b": 1, "c": 1}, total=5) == {"major": 1 / 5, "minor": 2 / 5}


# v6.18 blame of three nodes in full_linux.csv, with holders anonymised; their
# pony_factor, node_len_lines and no_contributors.
PARITY = [
    ({"f1": ({"p1": 28, "p2": 18, "p3": 18}, 64)}, 2, 64, 3),
    ({"f1": ({"p2": 24, "p3": 9, "p4": 4, "p5": 1}, 38),
      "f2": ({"p1": 59, "p2": 32, "p5": 1}, 92)}, 2, 130, 5),
    ({"f1": ({"p1": 5, "p2": 2, "p3": 2}, 9), "f2": ({"p1": 18}, 18),
      "f3": ({"p2": 22}, 22), "f4": ({"p2": 23}, 23), "f5": ({"p3": 20, "p4": 1}, 21),
      "f6": ({"p3": 22}, 22), "f7": ({"p1": 29}, 29), "f8": ({"p1": 19}, 19)}, 2, 163, 4),
]


@pytest.mark.parametrize("files, pony_factor, lines, contributors", PARITY)
def test_parity_with_full_linux_csv(files, pony_factor, lines, contributors):
    units = holder_units({f: hc for f, (hc, _) in files.items()})
    total = sum(n for _, n in files.values())
    assert total == lines
    assert len(units) == contributors
    assert len(major_owners(units, total)) == pony_factor
    assert len(minor_owners(units, total)) == contributors - pony_factor
    assert owner_density(units, total) == {
        "major": pony_factor / lines, "minor": (contributors - pony_factor) / lines}


def test_owner_counts():
    from kota.metrics.owners import owner_counts
    assert owner_counts({"a": 50, "b": 30, "c": 20}, total=100) == {
        "major_owners": 2, "minor_owners": 1, "major_density": 2 / 100, "minor_density": 1 / 100}
    assert owner_counts({"a": 50, "b": 30, "c": 20}, total=100, strict=False)["major_owners"] == 1
    assert owner_counts({"unknown": 60, "org-a": 30, "org-b": 10}, exclude={"unknown"}) == {
        "major_owners": 1, "minor_owners": 1, "major_density": 1 / 40, "minor_density": 1 / 40}
    assert owner_counts({}) == {
        "major_owners": 0, "minor_owners": 0, "major_density": None, "minor_density": None}
