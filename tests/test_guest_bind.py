"""The guest bind service against a fake sysfs."""

import os
import subprocess
import textwrap
import threading
from pathlib import Path

BIND = Path(__file__).resolve().parents[1] / "drydock" / "guest" / "drydock-bind"


def _sysfs(root: Path, names: list[str]) -> None:
    for index, name in enumerate(names):
        adapter = root / "class" / "i2c-adapter" / f"i2c-{index}"
        adapter.mkdir(parents=True)
        (adapter / "name").write_text(f"{name}\n")
        fifo = adapter / "new_device"
        os.mkfifo(fifo)


def _run(tmp_path: Path, listing: str | None, sysfs: Path) -> subprocess.CompletedProcess[str]:
    devices = tmp_path / "devices"
    env = {**os.environ, "DRYDOCK_SYSFS": str(sysfs)}
    if listing is None:
        env["DRYDOCK_DEVICES"] = str(tmp_path / "missing")
    else:
        devices.write_text(listing)
        env["DRYDOCK_DEVICES"] = str(devices)
    return subprocess.run(
        ["sh", str(BIND)],
        env=env,
        capture_output=True,
        text=True,
        timeout=2,
        check=False,
    )


def _read_fifo(path: Path, count: int, found: list[str]) -> None:
    with path.open() as handle:
        for _ in range(count):
            found.append(handle.readline())


def _join(reader: threading.Thread) -> None:
    reader.join(timeout=2)
    assert not reader.is_alive()


def test_b1_an_empty_list_writes_nothing(tmp_path: Path):
    sysfs = tmp_path / "sys"
    _sysfs(sysfs, ["Virtio I2C Adapter"])
    for listing in (None, "\n\n"):
        result = _run(tmp_path, listing, sysfs)
        assert result.returncode == 0, result.stderr
        assert result.stdout == ""


def test_b2_lines_are_written_in_order(tmp_path: Path):
    sysfs = tmp_path / "sys"
    _sysfs(sysfs, ["Virtio I2C Adapter"])
    fifo = sysfs / "class" / "i2c-adapter" / "i2c-0" / "new_device"
    found: list[str] = []
    reader = threading.Thread(target=_read_fifo, args=(fifo, 2, found))
    reader.start()
    result = _run(tmp_path, "mpu6050 0x68\nmpu6050 0x69\n", sysfs)
    _join(reader)
    assert result.returncode == 0, result.stderr
    assert found == ["mpu6050 0x68\n", "mpu6050 0x69\n"]


def _collect(tmp_path: Path, sysfs: Path, listing: str, count: int) -> list[str]:
    fifo = sysfs / "class" / "i2c-adapter" / "i2c-0" / "new_device"
    found: list[str] = []
    reader = threading.Thread(target=_read_fifo, args=(fifo, count, found))
    reader.start()
    result = _run(tmp_path, listing, sysfs)
    _join(reader)
    assert result.returncode == 0, result.stderr
    return found


def test_b3_both_addresses_are_written_in_lowercase(tmp_path: Path):
    sysfs = tmp_path / "sys"
    _sysfs(sysfs, ["Virtio I2C Adapter"])
    assert _collect(tmp_path, sysfs, "mpu6050 0x68\nmpu6050 0x69\n", 2) == [
        "mpu6050 0x68\n",
        "mpu6050 0x69\n",
    ]
    assert _collect(tmp_path, sysfs, "mpu6050 0X68\n", 1) == ["mpu6050 0x68\n"]


def test_b4_a_bad_line_does_not_open_the_fifo(tmp_path: Path):
    sysfs = tmp_path / "sys"
    _sysfs(sysfs, ["Virtio I2C Adapter"])
    samples = (
        "mpu6050\n",
        "mpu6050 104\n",
        "mpu6050 0x80\n",
        "mpu6050 0x6\n",
        "mpu6050 0x68 extra\n",
        "# comment\n",
        f"{'a' * 20} 0x68\n",
        "mpu 6050 0x68\n",
    )
    for listing in samples:
        result = _run(tmp_path, listing, sysfs)
        assert result.returncode == 1, listing
        assert result.stderr.startswith("error:")


def test_b5_a_repeated_address_is_rejected_before_writing(tmp_path: Path):
    sysfs = tmp_path / "sys"
    _sysfs(sysfs, ["Virtio I2C Adapter"])
    result = _run(tmp_path, "mpu6050 0x68\nairframe 0x68\n", sysfs)
    assert result.returncode == 1
    assert result.stderr.startswith("error:")


def test_b6_the_adapter_must_be_the_one_virtio_adapter(tmp_path: Path):
    none = tmp_path / "none"
    _sysfs(none, ["Something Else"])
    missing = _run(tmp_path, "mpu6050 0x68\n", none)
    assert missing.returncode == 1
    assert missing.stderr.startswith("error:")

    two = tmp_path / "two"
    _sysfs(two, ["Virtio I2C Adapter", "Virtio I2C Adapter"])
    duplicated = _run(tmp_path, "mpu6050 0x68\n", two)
    assert duplicated.returncode == 1
    assert duplicated.stderr.startswith("error:")


def test_b7_a_failed_second_write_keeps_the_first(tmp_path: Path):
    # The second open of new_device fails. A FIFO with no reader would block
    # the shell instead, so the interposition turns that into the error a
    # sysfs write reports, and the first record is already in the FIFO.
    source = tmp_path / "fail_second.c"
    source.write_text(textwrap.dedent("""\
        #define _GNU_SOURCE
        #include <dlfcn.h>
        #include <errno.h>
        #include <fcntl.h>
        #include <stdarg.h>
        #include <string.h>
        static int device_opens;
        static int reject(const char *path) {
            return path && strstr(path, "new_device") && ++device_opens > 1;
        }
        static int guarded(int (*real)(const char *, int, ...), const char *path,
                           int flags, mode_t mode) {
            if (reject(path)) { errno = EIO; return -1; }
            return real(path, flags, mode);
        }
        int open(const char *path, int flags, ...) {
            static int (*real_open)(const char *, int, ...) = 0;
            mode_t mode = 0;
            if (!real_open) real_open = dlsym(RTLD_NEXT, "open");
            if (flags & O_CREAT) {
                va_list ap; va_start(ap, flags); mode = va_arg(ap, mode_t); va_end(ap);
            }
            return guarded(real_open, path, flags, mode);
        }
        int open64(const char *path, int flags, ...) {
            static int (*real_open64)(const char *, int, ...) = 0;
            mode_t mode = 0;
            if (!real_open64) real_open64 = dlsym(RTLD_NEXT, "open64");
            if (flags & O_CREAT) {
                va_list ap; va_start(ap, flags); mode = va_arg(ap, mode_t); va_end(ap);
            }
            return guarded(real_open64, path, flags, mode);
        }
        """))
    library = tmp_path / "fail_second.so"
    compiled = subprocess.run(
        ["gcc", "-shared", "-fPIC", "-o", str(library), str(source)],
        capture_output=True, text=True, check=False,
    )
    assert compiled.returncode == 0, compiled.stderr

    sysfs = tmp_path / "sys"
    _sysfs(sysfs, ["Virtio I2C Adapter"])
    fifo = sysfs / "class" / "i2c-adapter" / "i2c-0" / "new_device"
    found: list[str] = []
    reader = threading.Thread(target=_read_fifo, args=(fifo, 1, found))
    reader.start()
    devices = tmp_path / "devices"
    devices.write_text("mpu6050 0x68\nmpu6050 0x69\n")
    result = subprocess.run(
        ["sh", str(BIND)],
        env={
            **os.environ,
            "DRYDOCK_DEVICES": str(devices),
            "DRYDOCK_SYSFS": str(sysfs),
            "LD_PRELOAD": str(library),
        },
        capture_output=True, text=True, timeout=2, check=False,
    )
    _join(reader)
    assert found == ["mpu6050 0x68\n"]
    assert result.returncode == 1
    assert "error:" in result.stderr


def test_b8_defaults_stay_in_the_script_and_variables_replace_them(tmp_path: Path):
    text = BIND.read_text()
    assert "/etc/drydock/devices" in text
    assert "${DRYDOCK_SYSFS:-/sys}" in text

    sysfs = tmp_path / "sys"
    _sysfs(sysfs, ["Virtio I2C Adapter"])
    fifo = sysfs / "class" / "i2c-adapter" / "i2c-0" / "new_device"
    devices = tmp_path / "devices"
    devices.write_text("mpu6050 0x68\n")
    log = tmp_path / "strace"
    found: list[str] = []
    reader = threading.Thread(target=_read_fifo, args=(fifo, 1, found))
    reader.start()
    result = subprocess.run(
        ["strace", "-e", "openat", "-o", str(log), "sh", str(BIND)],
        env={**os.environ, "DRYDOCK_DEVICES": str(devices), "DRYDOCK_SYSFS": str(sysfs)},
        capture_output=True, text=True, timeout=2, check=False,
    )
    _join(reader)
    assert result.returncode == 0, result.stderr
    assert found == ["mpu6050 0x68\n"]
    opened = log.read_text()
    assert '"/etc/drydock/devices"' not in opened
    assert '"/sys/' not in opened
