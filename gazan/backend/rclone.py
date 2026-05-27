import json
import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

RCLONE_BIN = "rclone"

_bg_procs: list[subprocess.Popen] = []
_bg_lock = threading.Lock()
_config_path_cache: Path | None = None


def _run_tracked(args: list[str]) -> subprocess.CompletedProcess:
    """Run a cancellable background rclone process (e.g. usage polling)."""
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    with _bg_lock:
        _bg_procs.append(proc)
    try:
        stdout, stderr = proc.communicate()
        return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)
    finally:
        with _bg_lock:
            try:
                _bg_procs.remove(proc)
            except ValueError:
                pass


def _cancel_background_ops() -> None:
    """Kill all tracked background rclone processes before starting OAuth."""
    with _bg_lock:
        procs = list(_bg_procs)
        _bg_procs.clear()
    for proc in procs:
        try:
            proc.kill()
            proc.wait()
        except OSError:
            pass


def is_flatpak() -> bool:
    return os.path.exists("/.flatpak-info")


@dataclass
class TransferProgress:
    percent: int    # 0-100, or -1 if unknown
    speed: str      # e.g. "10.1 MiB/s"
    eta: str        # e.g. "6m10s"
    files_done: int
    files_total: int


# Matches the bytes-transferred stats line (contains "/s, ETA")
_BYTES_RE = re.compile(
    r"Transferred:\s+[\d.]+\s+\S+\s*/\s+[\d.]+\s+\S+,"
    r"\s*(-|\d+)%,"
    r"\s*([\d.]+\s+\S+/s),"
    r"\s*ETA\s+(\S+)"
)
# Matches the file-count stats line (plain integers, no unit suffix)
_FILES_RE = re.compile(r"Transferred:\s+(\d+)\s*/\s*(\d+),")


def _parse_stats_msg(msg: str) -> TransferProgress | None:
    m = _BYTES_RE.search(msg)
    if m is None:
        return None
    percent = int(m.group(1)) if m.group(1) != "-" else -1
    speed = m.group(2)
    eta = m.group(3) if m.group(3) != "-" else ""
    files_done = files_total = 0
    fm = _FILES_RE.search(msg)
    if fm:
        files_done = int(fm.group(1))
        files_total = int(fm.group(2))
    return TransferProgress(percent, speed, eta, files_done, files_total)


def start_sync_live(
    src: str,
    dst: str,
    on_progress: Callable[[TransferProgress], None],
    on_done: Callable[[str | None], None],
) -> subprocess.Popen:
    proc = subprocess.Popen(
        [
            RCLONE_BIN, "sync", src, dst,
            "--use-json-log", "--stats", "0.5s",
            "--stats-log-level", "NOTICE", "--log-level", "NOTICE",
        ],
        stderr=subprocess.PIPE,
        text=True,
    )

    def _reader() -> None:
        for raw in proc.stderr:
            raw = raw.strip()
            if not raw:
                continue
            try:
                data = json.loads(raw)
                progress = _parse_stats_msg(data.get("msg", ""))
                if progress is not None:
                    on_progress(progress)
            except (json.JSONDecodeError, ValueError):
                pass
        proc.wait()
        error = None if proc.returncode == 0 else f"rclone exited with code {proc.returncode}"
        on_done(error)

    threading.Thread(target=_reader, daemon=True).start()
    return proc


class RcloneNotFoundError(Exception):
    """Raised when the rclone binary is not available on PATH."""


class RcloneError(Exception):
    """Raised when rclone returns a non-zero exit code."""


def _run(args: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, capture_output=True, text=True)
    except FileNotFoundError as e:
        raise RcloneNotFoundError(
            f"rclone binary not found (looked for '{RCLONE_BIN}')"
        ) from e


def list_remotes() -> list[dict]:
    result = _run([RCLONE_BIN, "listremotes", "--long"])
    if result.returncode != 0:
        raise RcloneError(result.stderr.strip() or "rclone returned a non-zero exit code")

    remotes: list[dict] = []
    for line in result.stdout.strip().splitlines():
        if ":" in line:
            name, rtype = line.split(":", 1)
            remotes.append({"name": name.strip(), "type": rtype.strip()})
    return remotes


def _get_config_path() -> Path:
    global _config_path_cache
    if _config_path_cache is not None:
        return _config_path_cache
    result = _run([RCLONE_BIN, "config", "file"])
    if result.returncode != 0:
        raise RcloneError("Could not determine rclone config file path")
    for line in result.stdout.strip().splitlines():
        stripped = line.strip()
        if stripped and not stripped.lower().startswith("configuration"):
            _config_path_cache = Path(stripped)
            return _config_path_cache
    raise RcloneError("Could not parse rclone config file path")


def create_remote_oauth(name: str, remote_type: str, token: str) -> None:
    """Write an OAuth remote directly to the config file.

    Avoids rclone config create, which starts a token-refresh webserver on
    port 53682 and conflicts with the just-completed rclone authorize session.
    """
    import configparser
    config_path = _get_config_path()
    config = configparser.RawConfigParser()
    config.optionxform = str  # preserve key case
    if config_path.exists():
        config.read(config_path, encoding="utf-8")
    if config.has_section(name):
        config.remove_section(name)
    config.add_section(name)
    config.set(name, "type", remote_type)
    config.set(name, "token", token)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with open(config_path, "w", encoding="utf-8") as f:
        config.write(f)


def create_remote(name: str, remote_type: str, params: dict[str, str]) -> None:
    args = [RCLONE_BIN, "config", "create", name, remote_type, "--obscure"]
    for key, value in params.items():
        if value:
            args += [key, value]
    result = _run(args)
    if result.returncode != 0:
        raise RcloneError(
            result.stderr.strip() or "rclone returned a non-zero exit code"
        )


def _run_checked(args: list[str]) -> None:
    result = _run(args)
    if result.returncode != 0:
        raise RcloneError(result.stderr.strip() or "rclone returned a non-zero exit code")


def mount_remote(remote_name: str, mount_dir: str) -> subprocess.Popen:
    mount_path = Path(mount_dir).expanduser()
    mount_path.mkdir(parents=True, exist_ok=True)
    cmd = [
        RCLONE_BIN, "mount", f"{remote_name}:", str(mount_path),
        "--vfs-cache-mode", "full", "--log-level", "ERROR",
    ]
    proc = subprocess.Popen(cmd, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            stderr = proc.stderr.read() if proc.stderr else ""
            raise RcloneError(stderr.strip() or f"rclone mount exited with code {proc.returncode}")
        if mount_path.is_mount():
            return proc
        time.sleep(0.1)
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
    raise RcloneError(f"Timed out waiting for mount point: {mount_path}")


def mount_remote_daemon(remote_name: str, mount_dir: str) -> None:
    """Mount using --daemon so the process outlives Gazan."""
    mount_path = Path(mount_dir).expanduser()
    mount_path.mkdir(parents=True, exist_ok=True)
    cmd = [
        RCLONE_BIN, "mount", f"{remote_name}:", str(mount_path),
        "--vfs-cache-mode", "full", "--log-level", "ERROR", "--daemon",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError as e:
        raise RcloneNotFoundError(
            f"rclone binary not found (looked for '{RCLONE_BIN}')"
        ) from e
    if result.returncode != 0:
        raise RcloneError(result.stderr.strip() or f"rclone mount exited with code {result.returncode}")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if mount_path.is_mount():
            return
        time.sleep(0.1)
    raise RcloneError(f"Timed out waiting for mount point: {mount_path}")


def unmount_remote(mount_dir: str, proc: subprocess.Popen | None = None) -> None:
    mount_path = str(Path(mount_dir).expanduser())
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    elif proc is None:
        _run_checked(["fusermount3", "-u", mount_path])


def sync_to_remote(local_dir: str, remote_name: str, remote_path: str = "") -> None:
    src = str(Path(local_dir).expanduser())
    dst = f"{remote_name}:{remote_path.lstrip('/')}"
    _run_checked([RCLONE_BIN, "sync", src, dst])


def sync_from_remote(remote_name: str, local_dir: str, remote_path: str = "") -> None:
    src = f"{remote_name}:{remote_path.lstrip('/')}"
    dst = str(Path(local_dir).expanduser())
    Path(dst).mkdir(parents=True, exist_ok=True)
    _run_checked([RCLONE_BIN, "sync", src, dst])


def kill_oauth_proc(proc: subprocess.Popen) -> None:
    """Kill the process group (including any child webservers).

    Uses proc.pid directly as the PGID — valid because authorize_remote starts
    the process with start_new_session=True, making PGID == PID. This works even
    after communicate() has reaped the parent, as long as children are still alive.
    """
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass


def _free_oauth_port(port: int = 53682) -> None:
    """Kill any process listening on the rclone OAuth callback port.

    Tries several methods to find the PID(s) holding the TCP port:
    1. `ss -tnlp` (preferred)
    2. `lsof -nP -iTCP:PORT -sTCP:LISTEN`
    3. `netstat -tnlp`
    4. /proc/net/tcp(/tcp6) -> socket inode -> /proc/*/fd lookup

    Each method is attempted in order and PIDs found are killed with SIGKILL.
    This makes behavior more consistent across distributions and sandboxed
    environments while remaining defensive about missing commands or perms.
    """
    def _kill_pids(pids: set[int]) -> None:
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def _pids_from_ss(p: int) -> set[int]:
        try:
            result = subprocess.run(["ss", "-tnlp", f"sport = :{p}"], capture_output=True, text=True)
            out = result.stdout
            return {int(m.group(1)) for m in re.finditer(r"pid=(\d+)", out)}
        except FileNotFoundError:
            return set()

    def _pids_from_lsof(p: int) -> set[int]:
        try:
            result = subprocess.run(["lsof", "-nP", f"-iTCP:{p}", "-sTCP:LISTEN"], capture_output=True, text=True)
            pids = set()
            for line in result.stdout.splitlines()[1:]:
                cols = line.split()
                if len(cols) >= 2 and cols[1].isdigit():
                    pids.add(int(cols[1]))
            return pids
        except FileNotFoundError:
            return set()

    def _pids_from_netstat(p: int) -> set[int]:
        try:
            result = subprocess.run(["netstat", "-tnlp"], capture_output=True, text=True)
            pids = set()
            for line in result.stdout.splitlines():
                if f":{p} " in line or f":{p}\n" in line:
                    m2 = re.search(r"(\d+)/(?:\S+)", line)
                    if m2:
                        try:
                            pids.add(int(m2.group(1)))
                        except ValueError:
                            pass
            return pids
        except FileNotFoundError:
            return set()

    def _pids_from_proc_inode(p: int) -> set[int]:
        import glob
        port_hex = f"{p:04X}"
        inodes = set()
        for tcp_file in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                with open(tcp_file, encoding="utf-8") as f:
                    for line in f:
                        parts = line.split()
                        if len(parts) >= 10 and parts[3] == "0A":
                            # parts[1] is local_address in form IP:PORTHEX
                            local_port = parts[1].split(":")[1]
                            if local_port.upper() == port_hex:
                                inode = parts[9]
                                inodes.add(inode)
            except OSError:
                pass

        pids = set()
        if not inodes:
            return pids
        for pid_fd in glob.glob("/proc/[0-9]*/fd/*"):
            try:
                target = os.readlink(pid_fd)
            except OSError:
                continue
            # look for socket:[<inode>]
            m = re.match(r"socket:\[(\d+)\]", target)
            if m and m.group(1) in inodes:
                try:
                    pid = int(pid_fd.split("/")[2])
                    pids.add(pid)
                except (IndexError, ValueError):
                    pass
        return pids

    pids = set()
    pids |= _pids_from_ss(port)
    if not pids:
        pids |= _pids_from_lsof(port)
    if not pids:
        pids |= _pids_from_netstat(port)
    if not pids:
        pids |= _pids_from_proc_inode(port)

    _kill_pids(pids)


def _is_port_free(port: int) -> bool:
    import socket as _socket
    with _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM) as s:
        s.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _free_port_via_proc(port: int) -> None:
    """Kill rclone processes when port is in use — Flatpak-safe.

    Reading /proc/<pid>/fd/* for other processes is unreliable inside Flatpak's
    sandbox, so we skip the fd-inode ownership check entirely: if the port is
    occupied and rclone processes exist, they are the holders (all rclone here
    is started by Gazan itself).
    """
    import glob
    port_hex = f"{port:04X}"

    port_in_use = False
    for tcp_file in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(tcp_file, encoding="utf-8") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 10 and parts[3] == "0A":
                        if parts[1].split(":")[1] == port_hex:
                            port_in_use = True
        except OSError:
            pass

    if not port_in_use:
        return

    for comm_path in glob.glob("/proc/[0-9]*/comm"):
        try:
            with open(comm_path, encoding="utf-8") as f:
                if f.read().strip() == "rclone":
                    pid = int(comm_path.split("/")[2])
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except OSError:
                        pass
        except (OSError, ValueError):
            pass

    time.sleep(0.15)


def authorize_remote(
    remote_type: str,
    on_proc_started: "Callable[[subprocess.Popen], None] | None" = None,
) -> tuple[subprocess.Popen, str]:
    """Run rclone authorize for OAuth providers. Opens the browser and blocks until done.

    on_proc_started is called immediately after the rclone subprocess starts (before
    communicate() blocks), allowing the caller to track and cancel the proc if needed.

    Returns (proc, token). The caller should use kill_oauth_proc(proc) to clean up
    if authorization is cancelled, as rclone may spawn child processes.

    Uses an isolated empty config so rclone doesn't try to refresh existing remotes'
    tokens during the new OAuth flow (which would conflict on port 53682).
    """
    # Kill background usage-polling processes; any of them might have triggered
    # a token-refresh webserver on port 53682 that would block rclone authorize.
    _cancel_background_ops()
    _free_oauth_port()

    # Wait up to 5 s for the port to be free, retrying the kill each attempt.
    # Inside Flatpak we can't read other processes' fd symlinks, so we fall back
    # to killing all rclone processes (safe there because the sandbox isolates us).
    # On a regular install we retry the precise port-owner kill instead, to avoid
    # hitting rclone mounts the user started outside Gazan.
    for _ in range(10):
        if _is_port_free(53682):
            break
        if is_flatpak():
            _free_port_via_proc(53682)
        else:
            _free_oauth_port()
        time.sleep(0.5)
    else:
        raise RcloneError(
            "Port 53682 is still in use after trying to free it.\n"
            "Another rclone process (e.g. a mounted drive refreshing its OAuth token) "
            "is holding the port. Try unmounting your cloud drives and then adding the "
            "new account."
        )

    import tempfile
    tmp = tempfile.NamedTemporaryFile(suffix=".conf", delete=False)
    tmp.close()
    isolated_config = tmp.name
    try:
        try:
            proc = subprocess.Popen(
                [RCLONE_BIN, "--config", isolated_config, "authorize", remote_type],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
        except FileNotFoundError as e:
            raise RcloneNotFoundError(
                f"rclone binary not found (looked for '{RCLONE_BIN}')"
            ) from e
        if on_proc_started is not None:
            on_proc_started(proc)
        stdout, stderr = proc.communicate()
        # Kill the entire process group to clean up any child processes rclone may
        # have spawned (e.g. the OAuth callback webserver) that outlive the parent.
        kill_oauth_proc(proc)
        if proc.returncode != 0:
            raise RcloneError(stderr.strip() or "Authorization failed")
        combined = stdout + "\n" + stderr
        m = re.search(r"--->\n({.+?})\n<---", combined, re.DOTALL)
        if m:
            return proc, m.group(1).strip()
        raise RcloneError("Could not read authorization token from rclone output")
    finally:
        try:
            os.unlink(isolated_config)
        except OSError:
            pass


def rename_remote(old_name: str, new_name: str) -> None:
    import configparser
    config_path = _get_config_path()
    config = configparser.RawConfigParser()
    config.optionxform = str
    if config_path.exists():
        config.read(str(config_path), encoding="utf-8")
    if not config.has_section(old_name):
        raise RcloneError(f"Remote '{old_name}' not found in config")
    items = list(config.items(old_name))
    config.remove_section(old_name)
    config.add_section(new_name)
    for key, value in items:
        config.set(new_name, key, value)
    with open(config_path, "w", encoding="utf-8") as f:
        config.write(f)


def delete_remote(name: str) -> None:
    _run_checked([RCLONE_BIN, "config", "delete", name])


def _read_config_file() -> "configparser.RawConfigParser":
    import configparser
    config_path = _get_config_path()
    config = configparser.RawConfigParser()
    config.optionxform = str  # preserve key case
    config.read(str(config_path), encoding="utf-8")
    return config


def get_remote_config(name: str) -> dict[str, str]:
    import configparser
    try:
        config = _read_config_file()
    except RcloneError:
        raise
    except configparser.Error as e:
        raise RcloneError(f"Could not parse rclone config: {e}") from e
    if config.has_section(name):
        return dict(config.items(name))
    return {}


def get_all_remote_configs() -> dict[str, dict[str, str]]:
    import configparser
    try:
        config = _read_config_file()
    except RcloneError:
        raise
    except configparser.Error as e:
        raise RcloneError(f"Could not parse rclone config: {e}") from e
    return {section: dict(config.items(section)) for section in config.sections()}


def update_remote(name: str, params: dict[str, str]) -> None:
    args = [RCLONE_BIN, "config", "update", name, "--obscure"]
    for key, value in params.items():
        if value:
            args += [key, value]
    result = _run(args)
    if result.returncode != 0:
        raise RcloneError(result.stderr.strip() or "rclone returned a non-zero exit code")


def get_remote_about(name: str) -> dict | None:
    import json
    result = _run_tracked([RCLONE_BIN, "about", f"{name}:", "--json"])
    if result.returncode != 0:
        return None
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return None


def list_active_mounts() -> dict[str, str]:
    mounts: dict[str, str] = {}
    try:
        with open("/proc/mounts", encoding="utf-8") as handle:
            for line in handle:
                parts = line.split()
                if len(parts) < 3:
                    continue
                source, target, fstype = parts[0], parts[1], parts[2]
                if fstype != "fuse.rclone":
                    continue
                if not source.endswith(":"):
                    continue
                remote_name = source[:-1]
                mount_point = target.replace("\\040", " ")
                mounts[remote_name] = mount_point
    except OSError:
        return {}
    return mounts


