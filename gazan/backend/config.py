import json
from pathlib import Path

# All cloud storage operations (mount and sync) use the same base directory.
SYNC_BASE = Path("~/Sync").expanduser()

_CONFIG_DIR = Path("~/.config/gazan").expanduser()
_MOUNT_PATHS_FILE = _CONFIG_DIR / "mount_paths.json"


def remote_dir(remote_name: str) -> str:
    """Local folder for a remote: ~/Sync/<name>"""
    return str(SYNC_BASE / remote_name.replace("/", "-"))


def load_mount_paths() -> dict[str, str]:
    try:
        return json.loads(_MOUNT_PATHS_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_mount_paths(paths: dict[str, str]) -> None:
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    _MOUNT_PATHS_FILE.write_text(json.dumps(paths, indent=2))
