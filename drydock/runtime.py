"""Start and stop Gazebo, the state printer, and the guest."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

from drydock.config import Config

_SYSTEM_PYTHON = Path("/usr/bin/python3")


class SceneError(Exception):
    """The scene cannot be started or stopped."""


_SESSION_PIDS = ("printer_pid", "bridge_pid", "pid", "qemu_pid", "i2c_pid", "virtiofsd_pid")


def launch_scene(config: Config) -> int:
    world = world_file(config.scene_path)
    _require_tools(config)
    if _session_alive():
        raise SceneError("a session is already running; run drydock down first")

    state = _state_dir()
    state.mkdir(parents=True, exist_ok=True)
    guest = _start_guest(config, state)
    log_path = state / "gazebo.log"
    env = os.environ.copy()
    # Gazebo's Python bindings ship their own protobuf. A user-site protobuf
    # of a different version crashes the server while importing gz.msgs.
    env["PYTHONNOUSERSITE"] = "1"
    plugin_dir = str(world.parent)
    previous = env.get("GZ_SIM_SYSTEM_PLUGIN_PATH", "")
    env["GZ_SIM_SYSTEM_PLUGIN_PATH"] = plugin_dir if not previous else plugin_dir + os.pathsep + previous

    log = log_path.open("w", encoding="utf-8")
    gazebo = subprocess.Popen(
        ["gz", "sim", "-r", "-v", "2", str(world)],
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    printer_env = os.environ.copy()
    printer_env["PYTHONNOUSERSITE"] = "1"
    printer = subprocess.Popen(
        [_SYSTEM_PYTHON, str(_printer_script()), config.object_name, str(config.rate_hz)],
        env=printer_env,
        start_new_session=True,
    )
    bridge = subprocess.Popen(
        [_SYSTEM_PYTHON, str(_bridge_script()), config.object_name, str(guest["control"])],
        env=printer_env,
        start_new_session=True,
    )
    _write_session(
        {
            "pid": gazebo.pid,
            "printer_pid": printer.pid,
            "bridge_pid": bridge.pid,
            "qemu_pid": guest["qemu"].pid,
            "i2c_pid": guest["i2c"].pid,
            "virtiofsd_pid": guest["virtiofsd"].pid,
            "world": str(world),
        }
    )
    print(f"drydock: gazebo window starting ({world})", flush=True)
    print(f"drydock: gazebo log: {log_path}", flush=True)
    print(f"drydock: guest log: {guest['log_dir'] / 'sensors.log'}", flush=True)
    try:
        code = gazebo.wait()
    except KeyboardInterrupt:
        code = 130
    finally:
        _stop_process(printer)
        _stop_process(bridge)
        _stop_process(gazebo)
        _stop_guest(guest)
        _clear_session_if(gazebo.pid)
        log.close()
    if code not in (0, 130) and code != -signal.SIGTERM:
        tail = _tail(log_path)
        if tail:
            print("drydock: gazebo exited early")
            print(tail)
        return 1
    return 0


def stop_session() -> int:
    session = _read_session()
    if session is None or not any(_pid_alive(session.get(key)) for key in _SESSION_PIDS):
        if session is not None:
            _clear_session_if(session.get("pid"))
        print("drydock: nothing to stop")
        return 0
    for key in _SESSION_PIDS:
        _stop_pid(session.get(key))
    _clear_session_if(session.get("pid"))
    print("drydock: stopped")
    return 0


def world_file(scene_path: Path) -> Path:
    if scene_path.is_file():
        return scene_path
    world = scene_path / "world.sdf"
    if not world.is_file():
        raise SceneError(f"scene directory has no world.sdf: {scene_path}")
    return world


def _require_tools(config: Config) -> None:
    if shutil.which("gz") is None:
        raise SceneError("gz is not on PATH; install Gazebo Sim")
    if not _SYSTEM_PYTHON.is_file():
        raise SceneError(f"system python not found: {_SYSTEM_PYTHON}")
    if shutil.which("qemu-system-aarch64") is None:
        raise SceneError("qemu-system-aarch64 is not on PATH")
    if not Path("/usr/lib/qemu/virtiofsd").is_file():
        raise SceneError("virtiofsd not found: /usr/lib/qemu/virtiofsd")
    if not _i2c_backend().is_file():
        raise SceneError(f"i2c backend not built: {_i2c_backend()}")
    kernel = config.image_path.parent / "Image"
    if not kernel.is_file():
        raise SceneError(f"guest kernel not found: {kernel}")


def _printer_script() -> Path:
    return Path(__file__).with_name("state_printer.py")


def _bridge_script() -> Path:
    return Path(__file__).with_name("bridge.py")


def _i2c_backend() -> Path:
    return Path(__file__).resolve().parents[1] / "guest" / "i2c-backend" / "i2c-backend"


def _start_guest(config: Config, state: Path) -> dict:
    log_dir = state / "guest-log"
    log_dir.mkdir(parents=True, exist_ok=True)
    fs_sock = state / "virtiofs.sock"
    i2c_sock = state / "i2c.sock"
    ctrl_sock = state / "i2c-ctrl.sock"
    for sock in (fs_sock, i2c_sock, ctrl_sock):
        if sock.exists():
            sock.unlink()

    virtiofsd_log = (state / "virtiofsd.log").open("w", encoding="utf-8")
    i2c_log = (state / "i2c-backend.log").open("w", encoding="utf-8")
    serial_log = state / "guest-serial.log"
    kernel = config.image_path.parent / "Image"
    virtiofsd = subprocess.Popen(
        [
            "sudo",
            "-n",
            "/usr/lib/qemu/virtiofsd",
            f"--socket-path={fs_sock}",
            "-o",
            f"source={log_dir}",
            "-o",
            "cache=always",
        ],
        stdout=virtiofsd_log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    i2c = subprocess.Popen(
        [str(_i2c_backend()), str(i2c_sock), str(ctrl_sock)],
        stdout=i2c_log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    guest = {"virtiofsd": virtiofsd, "i2c": i2c, "log_dir": log_dir, "control": ctrl_sock}
    try:
        _wait_socket(fs_sock)
        _wait_socket(i2c_sock)
        _wait_socket(ctrl_sock)
        subprocess.run(["sudo", "-n", "chmod", "666", str(fs_sock)], check=True)
        qemu = subprocess.Popen(
            [
                "qemu-system-aarch64",
                "-machine",
                "virt,memory-backend=mem",
                "-m",
                f"{config.memory_mb}M",
                "-cpu",
                "cortex-a53",
                "-smp",
                str(config.cpus),
                "-object",
                f"memory-backend-memfd,id=mem,size={config.memory_mb}M,share=on",
                "-kernel",
                str(kernel),
                "-append",
                "root=/dev/vda rootwait console=ttyAMA0",
                "-drive",
                f"file={config.image_path},if=virtio,format=qcow2",
                "-chardev",
                f"socket,id=i2c,path={i2c_sock},server=off",
                "-device",
                "vhost-user-i2c-pci,chardev=i2c",
                "-chardev",
                f"socket,id=fs,path={fs_sock},server=off",
                "-device",
                "vhost-user-fs-pci,chardev=fs,tag=drydock-log",
                "-display",
                "none",
                "-serial",
                f"file:{serial_log}",
                "-monitor",
                "none",
            ],
            start_new_session=True,
        )
    except Exception:
        _stop_guest(guest)
        virtiofsd_log.close()
        i2c_log.close()
        raise
    guest["qemu"] = qemu
    time.sleep(0.5)
    if qemu.poll() is not None or virtiofsd.poll() is not None or i2c.poll() is not None:
        _stop_guest(guest)
        virtiofsd_log.close()
        i2c_log.close()
        detail = _tail(serial_log) or _tail(state / "i2c-backend.log") or _tail(state / "virtiofsd.log")
        raise SceneError("guest failed to start\n" + detail)
    return guest


def _stop_guest(guest: dict) -> None:
    for key in ("qemu", "i2c", "virtiofsd"):
        proc = guest.get(key)
        if isinstance(proc, subprocess.Popen):
            _stop_process(proc)


def _wait_socket(path: Path) -> None:
    for _ in range(50):
        if path.is_socket():
            return
        time_sleep()
    raise SceneError(f"socket did not appear: {path}")


def _state_dir() -> Path:
    root = os.environ.get("XDG_STATE_HOME")
    base = Path(root) if root else Path.home() / ".local" / "state"
    return base / "drydock"


def _session_path() -> Path:
    return _state_dir() / "session.json"


def _write_session(payload: dict) -> None:
    path = _session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _read_session() -> dict | None:
    path = _session_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _clear_session() -> None:
    path = _session_path()
    if path.is_file():
        path.unlink()


def _clear_session_if(pid: object) -> None:
    """Drop the session file only when it still belongs to this run."""
    session = _read_session()
    if session is not None and session.get("pid") == pid:
        _clear_session()


def _session_alive() -> bool:
    session = _read_session()
    return session is not None and any(_pid_alive(session.get(key)) for key in _SESSION_PIDS)


def _pid_alive(pid: object) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _stop_pid(pid: object) -> None:
    if not isinstance(pid, int) or pid <= 0:
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        return
    _wait_pid(pid)
    if _pid_alive(pid):
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            return
        _wait_pid(pid)


def _stop_process(proc: subprocess.Popen) -> None:
    _stop_pid(proc.pid)
    if proc.poll() is None:
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait(timeout=2)


def _wait_pid(pid: int) -> None:
    for _ in range(50):
        if not _pid_alive(pid):
            return
        time_sleep()


def time_sleep() -> None:
    time.sleep(0.1)


def _tail(path: Path, lines: int = 40) -> str:
    if not path.is_file():
        return ""
    content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(content[-lines:])
