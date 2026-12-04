import pytest

from kota.filetypes import TYPES, filetype, unit_filter


@pytest.mark.parametrize("path, want", [
    ("kernel/sched/core.c", "code"), ("rust/kernel/lib.rs", "code"), ("arch/x86/entry/entry_64.S", "code"),
    ("include/linux/sched.h", "header"), ("arch/x86/kernel/vmlinux.lds.S", "build"), ("Kconfig", "build"),
    ("drivers/gpu/drm/Kconfig.debug", "build"), ("net/Makefile", "build"), ("arch/arm64/configs/defconfig", "build"),
    ("tools/testing/selftests/net/config", "build"), ("Documentation/admin-guide/README.rst", "documentation"),
    ("drivers/staging/x/readme", "documentation"), ("MAINTAINERS", "documentation"),
    ("arch/arm64/boot/dts/x.dts", "devicetree"), ("Documentation/devicetree/bindings/a.yaml", "devicetree"),
    ("include/dt-bindings/clock/x.h", "devicetree"), ("scripts/kconfig/conf.c", "script"),
    ("tools/testing/selftests/net/a.sh", "script"), ("scripts/coccinelle/api/x.cocci", "script"),
    ("drivers/video/logo/logo_linux_clut224.ppm", "image"), ("tools/perf/pmu-events/arch/x86/a.json", "other"),
    (".gitignore", "other")])
def test_filetype(path, want):
    assert filetype(path) == want and want in TYPES


def test_unit_filter():
    assert unit_filter("all") is None
    name, keep = unit_filter("code")
    assert name == "code" and keep("mm/slub.c") and not keep("include/linux/mm.h")
    with pytest.raises(ValueError):
        unit_filter("nope")
