from pathlib import Path

_AUTOSTART_DIR = Path("~/.config/autostart").expanduser()


def entry_name(remote_name: str) -> str:
    return f"gazan-mount-{remote_name.replace('/', '-')}.desktop"


def entry_path(remote_name: str) -> Path:
    return _AUTOSTART_DIR / entry_name(remote_name)


def has_entry(remote_name: str) -> bool:
    return entry_path(remote_name).exists()


def write_entry(remote_name: str, mount_path: str, rclone_bin: str) -> None:
    _AUTOSTART_DIR.mkdir(parents=True, exist_ok=True)
    expanded = str(Path(mount_path).expanduser())
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name=Mount {remote_name} (Gazan)\n"
        f'Exec="{rclone_bin}" mount "{remote_name}": "{expanded}"'
        " --vfs-cache-mode full --daemon\n"
        "Hidden=false\n"
        "NoDisplay=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    entry_path(remote_name).write_text(content)


def remove_entry(remote_name: str) -> None:
    p = entry_path(remote_name)
    if p.exists():
        p.unlink()
