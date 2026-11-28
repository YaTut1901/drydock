"""Defconfig generation and the check that extra symbols survive it."""

from pathlib import Path

import pytest

from drydock.buildroot import BASE_FRAGMENT, apply_defconfig, check_extra, render_defconfig
from drydock.errors import PackageError
from drydock.model import GuestOs

APPLY = """\
import os
from pathlib import Path

journal = Path(os.environ["JOURNAL"])
with journal.open("a") as handle:
    handle.write("defconfig\\n")
output = Path(os.environ["O"])
output.mkdir(parents=True, exist_ok=True)
dropped = set()
drop = Path("DROP")
if drop.is_file():
    dropped = {line.strip() for line in drop.read_text().splitlines()}
kept = []
for line in Path(os.environ["BR2_DEFCONFIG"]).read_text().splitlines():
    key = line.split("=", 1)[0]
    if key not in dropped:
        kept.append(line)
(output / ".config").write_text("\\n".join(kept) + "\\n")
"""

MAKEFILE = """\
defconfig:
\tJOURNAL=$(JOURNAL) O=$(O) BR2_DEFCONFIG=$(BR2_DEFCONFIG) python3 apply.py
all:
\tprintf '%s\\n' all >> $(JOURNAL)
"""


def _guest(extra: tuple[tuple[str, str], ...] = ()) -> GuestOs:
    return GuestOs("buildroot", "2026.08", "aarch64", "6.18.7", "drone", "256M", extra)


def test_u13_defconfig_places_fields_after_the_base_fragment():
    guest = _guest((("BR2_PACKAGE_HTOP", "y"),))
    text = render_defconfig(guest)
    assert text == render_defconfig(guest)
    assert BASE_FRAGMENT.strip() in text
    assert "BR2_aarch64=y" in text
    assert "BR2_LINUX_KERNEL_CUSTOM_VERSION=y" in text
    assert 'BR2_LINUX_KERNEL_CUSTOM_VERSION_VALUE="6.18.7"' in text
    assert 'BR2_TARGET_GENERIC_HOSTNAME="drone"' in text
    assert 'BR2_TARGET_ROOTFS_EXT2_SIZE="256M"' in text
    assert text.index('BR2_TARGET_ROOTFS_EXT2_SIZE="256M"') < text.index("BR2_PACKAGE_HTOP=y")


def test_u14_extra_symbols_must_survive_the_generated_config():
    check_extra("BR2_PACKAGE_HTOP=y\n", (("BR2_PACKAGE_HTOP", "y"),))
    check_extra("# BR2_PACKAGE_HTOP is not set\n", (("BR2_PACKAGE_HTOP", "n"),))

    with pytest.raises(PackageError, match="BR2_PACKAGE_HTOP"):
        check_extra("", (("BR2_PACKAGE_HTOP", "y"),))
    with pytest.raises(PackageError, match="BR2_PACKAGE_HTOP"):
        check_extra("BR2_PACKAGE_HTOP=n\n", (("BR2_PACKAGE_HTOP", "y"),))


def test_s7_a_dropped_extra_symbol_stops_before_the_build(tmp_path: Path):
    tree = tmp_path / "buildroot"
    tree.mkdir()
    (tree / "Makefile").write_text(MAKEFILE)
    (tree / "apply.py").write_text(APPLY)
    (tree / "DROP").write_text("BR2_PACKAGE_HTOP\n")
    journal = tmp_path / "journal"
    guest = _guest((("BR2_PACKAGE_HTOP", "y"),))

    with pytest.raises(PackageError, match="BR2_PACKAGE_HTOP"):
        apply_defconfig(tree, tmp_path / "build", guest, journal)

    log = journal.read_text()
    assert "defconfig" in log
    assert "all" not in log
