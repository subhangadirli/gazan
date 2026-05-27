# Gazan Agent Instructions

Gazan is a GTK 4 / libadwaita desktop front-end for rclone (v0.5.0). It lets users add, edit, delete, mount, unmount, and sync cloud storage remotes through a native GNOME UI. Target platform: Linux / GNOME with rclone on PATH (or bundled via Flatpak).

---

## Architecture

```
gazan/
├── application.py          # GazanApplication (Adw.Application), icon-theme setup, entry point
├── backend/
│   ├── config.py           # SYNC_BASE path (~/Sync), remote_dir(), and mount path persistence
│   ├── providers.py        # Provider / ProviderField dataclasses + PROVIDERS list + find_provider()
│   ├── rclone.py           # Thin subprocess wrapper around the rclone CLI
│   ├── systemd.py          # systemd user service management for persistent mounts (non-Flatpak)
│   └── autostart.py        # XDG autostart .desktop entry fallback for non-systemd systems
└── ui/
    ├── window.py           # GazanWindow (Adw.ApplicationWindow), header bar, about dialog
    ├── remotes_page.py     # RemotesPage — list, usage, mount/unmount/sync/edit/rename/delete actions
    ├── add_remote_dialog.py# AddRemoteDialog — provider picker → credentials/OAuth → name flow
    ├── edit_remote_dialog.py# EditRemoteDialog — pre-filled credential form, OAuth remotes unsupported
    ├── transfer_panel.py   # TransferPanel (Gtk.Revealer) — live progress bar for sync jobs
    └── icons.py            # provider_image() / provider_picture() — loads SVG/PNG provider logos
```

### Layer rules

- **`gazan/backend/rclone.py`** — all rclone subprocess calls live here. Never shell out to rclone from UI code. Raises `RcloneError` or `RcloneNotFoundError` on failure.
- **`gazan/backend/providers.py`** — all provider definitions live here. Do not hardcode provider-specific logic in UI code; extend `PROVIDERS` or `Provider`/`ProviderField` instead.
- **`gazan/backend/config.py`** — local path policy (sync/mount base dir) and mount path persistence (`~/.config/gazan/mount_paths.json`). Import `remote_dir()` where a default local path is needed.
- **`gazan/backend/systemd.py`** — write, start, stop, enable, disable, and remove systemd user services for mounts. Only used when `systemd.is_available()` is true and not inside Flatpak.
- **`gazan/backend/autostart.py`** — write and remove XDG autostart `.desktop` entries. Used as the autostart fallback on non-systemd systems.
- **`gazan/ui/`** — GTK widgets only. All rclone calls must be made off the main thread (via `threading.Thread`) and results posted back with `GLib.idle_add`.

---

## Key Behaviours

### Provider model (`providers.py`)
- `Provider.auth_kind` is `"oauth"` or `"credentials"`.
- `Provider.show_intro` — if True, the credentials page is shown first (collects nothing for OAuth providers; acts as an intro screen) before launching `rclone authorize`.
- Multiple providers can share the same `rclone_type` (e.g. WebDAV, Nextcloud, ownCloud, SharePoint all use `rclone_type="webdav"`). `find_provider(rclone_type, vendor)` disambiguates by checking which provider has a single-item vendor choice matching the stored vendor value.

### OAuth flow (`add_remote_dialog.py` + `rclone.py`)
1. `authorize_remote()` in `rclone.py` kills background polling processes, frees port 53682 (used by rclone's OAuth callback server), creates an isolated temp config, and spawns `rclone authorize <type>` with `start_new_session=True`.
2. The token is extracted from rclone's stdout/stderr between `-->` / `<---` markers.
3. The token is written directly to the rclone config file via `create_remote_oauth()` (using `configparser`) — this avoids a second rclone config process that would conflict on port 53682.
4. The dialog tracks `_oauth_proc` so it can call `kill_oauth_proc()` (which kills the entire process group) if the user cancels.

### Live sync progress (`rclone.py` + `transfer_panel.py`)
- `start_sync_live()` spawns `rclone sync` with `--use-json-log --stats 0.5s` and reads JSON lines from stderr in a daemon thread.
- Progress is parsed by `_parse_stats_msg()` using two regexes (`_BYTES_RE`, `_FILES_RE`).
- `TransferPanel.update()` is called via `GLib.idle_add` from `RemotesPage._run_sync()`.
- Cancel sends `SIGTERM` to the rclone process.

### Mount / unmount (`rclone.py` + `systemd.py` + `autostart.py` + `remotes_page.py`)
- **systemd path** (default on non-Flatpak systems with systemd): `systemd.write_unit()` generates a user service file, then `systemd.start()` polls `mount_path.is_mount()` (100 ms interval, 15 s deadline). Enable at login via `systemd.enable()`. On rename, the old unit is replaced with a new one for the new remote name.
- **Daemon path** (non-systemd fallback): `mount_remote_daemon()` runs `rclone mount --daemon` and polls the mount point (100 ms interval, 10 s deadline).
- **Autostart** (daemon path only): `autostart.write_entry()` writes an XDG `.desktop` file to `~/.config/autostart/`.
- `unmount_remote()` uses `fusermount3 -u` for daemon/systemd mounts; falls back to `proc.terminate()` if a tracked process exists.
- Inside Flatpak, mounting is not available; the UI shows a dialog with the manual rclone command and a Copy button.
- Active mounts are detected from `/proc/mounts` (fstype `fuse.rclone`) at startup and after refresh.
- Mount paths are persisted per remote in `~/.config/gazan/mount_paths.json` so the dialog pre-fills the last used path.

### Background polling
- `get_remote_about()` uses `_run_tracked()` so its process is registered in `_bg_procs`.
- `_cancel_background_ops()` kills all tracked background processes before starting OAuth to prevent port conflicts.

---

## Working Rules

- Preserve the 3-layer shape: `ui/` → `backend/rclone.py` + `backend/providers.py` + `backend/config.py`. No cross-layer shortcuts.
- All rclone calls are off the GTK main thread; results return via `GLib.idle_add`. Never call `_run()` or any subprocess function from a widget callback directly.
- Keep provider metadata in `providers.py`; never hardcode provider strings in UI files.
- Maintain Python type hints throughout.
- Flatpak sandbox limitations: no FUSE mounts, no systemd. `_free_port_via_proc()` is the Flatpak-only fallback for freeing port 53682 — it kills all processes named `rclone` (safe inside the sandbox where Gazan owns all rclone processes). On non-Flatpak systems the retry loop calls `_free_oauth_port()` again instead, to avoid killing the user's own rclone mounts.
- Asset paths are relative to the installed package; use `importlib.resources.files("gazan")` (as in `icons.py`) rather than `__file__`-relative paths for assets.
- Respect the packaging setup in `pyproject.toml`; keep asset globs in `[tool.setuptools.package-data]` up to date when adding new assets.

---

## Known Bugs (see TODO.md for full list)

All previously known bugs and previously listed open features have been fixed. See `TODO.md` for the full history.

---

## Entry Points

| File | Purpose |
|------|---------|
| `gazan/application.py` | App startup, icon theme, `main()` |
| `gazan/ui/window.py` | Main window, header bar, about dialog |
| `gazan/ui/remotes_page.py` | Remote list, all per-remote actions |
| `gazan/ui/add_remote_dialog.py` | Add-remote wizard (provider → credentials/OAuth → name) |
| `gazan/ui/edit_remote_dialog.py` | Edit credential fields for an existing remote |
| `gazan/ui/transfer_panel.py` | Live sync progress bar |
| `gazan/ui/icons.py` | Provider logo loading helpers |
| `gazan/backend/providers.py` | Provider definitions and `find_provider()` |
| `gazan/backend/rclone.py` | All rclone subprocess calls |
| `gazan/backend/config.py` | Local path policy and mount path persistence (`~/.config/gazan/mount_paths.json`) |
| `gazan/backend/systemd.py` | systemd user service management for mounts (non-Flatpak only) |
| `gazan/backend/autostart.py` | XDG autostart entry management (non-systemd fallback) |
