"""The guest program launcher against a fake fw_cfg tree."""

import os
import subprocess
from pathlib import Path

LAUNCH = Path(__file__).resolve().parents[1] / "drydock" / "guest" / "drydock-launch"


def _record(fw: Path, text: str | None) -> None:
    if text is None:
        return
    raw = fw / "by_name" / "opt" / "drydock" / "program" / "raw"
    raw.parent.mkdir(parents=True)
    raw.write_text(text)


def _run(tmp_path: Path, text: str | None) -> tuple[subprocess.CompletedProcess[str], str]:
    fw = tmp_path / "fw"
    fw.mkdir(parents=True)
    _record(fw, text)
    log = tmp_path / "strace"
    result = subprocess.run(
        ["strace", "-e", "trace=mount,openat", "-o", str(log), "sh", str(LAUNCH)],
        env={**os.environ, "DRYDOCK_FW_CFG": str(fw)},
        capture_output=True,
        text=True,
        timeout=2,
        check=False,
    )
    return result, log.read_text()


def test_b8_launch_defaults_stay_in_the_script_and_variables_replace_them(tmp_path: Path):
    text = LAUNCH.read_text()
    assert "/sys/firmware/qemu_fw_cfg" in text
    assert "/dev/vdb" in text
    assert "/run/drydock/program" in text

    result, trace = _run(tmp_path, None)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert '"/sys/firmware/qemu_fw_cfg' not in trace
    assert '"/dev/vdb"' not in trace
    assert '"/run/drydock/program"' not in trace
    assert "mount(" not in trace


def test_b9_a_missing_or_unusable_record_does_not_mount(tmp_path: Path):
    missing, missing_trace = _run(tmp_path / "missing", None)
    assert missing.returncode == 0, missing.stderr
    assert missing.stdout == ""
    assert "mount(" not in missing_trace

    for name, text in (("empty", ""), ("relative", "autopilot\n")):
        result, trace = _run(tmp_path / name, text)
        assert result.returncode == 1, name
        assert result.stderr.startswith("error:"), result.stderr
        assert "mount(" not in trace
        assert '"/dev/vdb"' not in trace
