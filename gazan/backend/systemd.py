import os
import subprocess
import time
from pathlib import Path

_UNIT_DIR = Path("~/.config/systemd/user").expanduser()


def is_available() -> bool:
    uid = os.getuid()
    return Path(f"/run/user/{uid}/systemd/private").exists()


def unit_name(remote_name: str) -> str:
    return f"gazan-mount-{remote_name.replace('/', '-')}.service"


def unit_path(remote_name: str) -> Path:
    return _UNIT_DIR / unit_name(remote_name)


def has_unit(remote_name: str) -> bool:
    return unit_path(remote_name).exists()


def write_unit(remote_name: str, mount_path: str, rclone_bin: str) -> None:
    _UNIT_DIR.mkdir(parents=True, exist_ok=True)
    expanded = str(Path(mount_path).expanduser())
    content = (
        "[Unit]\n"
        f"Description=rclone mount for {remote_name}\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f'ExecStartPre=/bin/mkdir -p "{expanded}"\n'
        f'ExecStart="{rclone_bin}" mount "{remote_name}": "{expanded}"'
        " --vfs-cache-mode full --log-level ERROR\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
    unit_path(remote_name).write_text(content)


def remove_unit(remote_name: str) -> None:
    p = unit_path(remote_name)
    if p.exists():
        p.unlink()


def daemon_reload() -> None:
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, capture_output=True)


def start(remote_name: str, mount_path: str) -> None:
    subprocess.run(
        ["systemctl", "--user", "start", unit_name(remote_name)],
        check=True,
        capture_output=True,
    )
    mount = Path(mount_path).expanduser()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if mount.is_mount():
            return
        time.sleep(0.1)
    raise RuntimeError(f"Timed out waiting for mount point: {mount}")


def stop(remote_name: str) -> None:
    subprocess.run(
        ["systemctl", "--user", "stop", unit_name(remote_name)],
        capture_output=True,
    )


def enable(remote_name: str) -> None:
    subprocess.run(
        ["systemctl", "--user", "enable", unit_name(remote_name)],
        check=True,
        capture_output=True,
    )


def disable(remote_name: str) -> None:
    subprocess.run(
        ["systemctl", "--user", "disable", unit_name(remote_name)],
        capture_output=True,
    )


def is_enabled(remote_name: str) -> bool:
    result = subprocess.run(
        ["systemctl", "--user", "is-enabled", unit_name(remote_name)],
        capture_output=True,
    )
    return result.returncode == 0
