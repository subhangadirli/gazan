# Gazan Agent Instructions

Gazan is a GTK 4 / libadwaita desktop front-end for rclone (v0.3.0). It lets users add, edit, delete, mount, unmount, and sync cloud storage remotes through a native GNOME UI. Target platform: Linux / GNOME with rclone on PATH (or bundled via Flatpak).

---

## Architecture

```
gazan/
├── application.py          # GazanApplication (Adw.Application), icon-theme setup, entry point
├── backend/
│   ├── config.py           # SYNC_BASE path (~~/Sync) and remote_dir() helper
│   ├── providers.py        # Provider / ProviderField dataclasses + PROVIDERS list + find_provider()
│   └── rclone.py           # Thin subprocess wrapper around the rclone CLI
└── ui/
    ├── window.py           # GazanWindow (Adw.ApplicationWindow), header bar, about dialog
    ├── remotes_page.py     # RemotesPage — list, usage, mount/unmount/sync/edit/delete actions
    ├── add_remote_dialog.py# AddRemoteDialog — provider picker → credentials/OAuth → name flow
    ├── edit_remote_dialog.py# EditRemoteDialog — pre-filled credential form, OAuth remotes unsupported
    ├── transfer_panel.py   # TransferPanel (Gtk.Revealer) — live progress bar for sync jobs
    └── icons.py            # provider_image() / provider_picture() — loads SVG/PNG provider logos
```

### Layer rules

- **`gazan/backend/rclone.py`** — all rclone subprocess calls live here. Never shell out to rclone from UI code. Raises `RcloneError` or `RcloneNotFoundError` on failure.
- **`gazan/backend/providers.py`** — all provider definitions live here. Do not hardcode provider-specific logic in UI code; extend `PROVIDERS` or `Provider`/`ProviderField` instead.
- **`gazan/backend/config.py`** — local path policy (sync/mount base dir). Import `remote_dir()` where a default local path is needed.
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

### Mount / unmount (`rclone.py` + `remotes_page.py`)
- `mount_remote()` runs `rclone mount <remote>: <path> --vfs-cache-mode full` then sleeps 1.5 s to detect immediate failure (fragile — see BUGS.md).
- `unmount_remote()` tries `proc.terminate()` if a tracked proc exists, otherwise `fusermount3 -u`.
- Inside Flatpak, mounting is not available; the UI shows a dialog with the manual rclone command and a Copy button.
- Active mounts are detected from `/proc/mounts` (fstype `fuse.rclone`) at startup and after refresh.

### Background polling
- `get_remote_about()` uses `_run_tracked()` so its process is registered in `_bg_procs`.
- `_cancel_background_ops()` kills all tracked background processes before starting OAuth to prevent port conflicts.

---

## Working Rules

- Preserve the 3-layer shape: `ui/` → `backend/rclone.py` + `backend/providers.py` + `backend/config.py`. No cross-layer shortcuts.
- All rclone calls are off the GTK main thread; results return via `GLib.idle_add`. Never call `_run()` or any subprocess function from a widget callback directly.
- Keep provider metadata in `providers.py`; never hardcode provider strings in UI files.
- Maintain Python type hints throughout.
- `APP_ID` and `APP_VERSION` are currently duplicated in `application.py` and `window.py` — consolidate into `application.py` and import from there when touching either file.
- Flatpak sandbox limitations: no FUSE mounts, no `ss` pid info. `_free_port_via_proc()` handles the port-free path that works inside the sandbox.
- Asset paths are relative to the installed package; use `importlib.resources.files("gazan")` (as in `icons.py`) rather than `__file__`-relative paths for assets.
- Respect the packaging setup in `pyproject.toml`; keep asset globs in `[tool.setuptools.package-data]` up to date when adding new assets.

---

## Known Bugs (from BUGS.md)

- **ComboRow invalid selection not handled** (`ui/add_remote_dialog.py`) — `ComboRow.get_selected()` can return `GTK_INVALID_LIST_POSITION`; must guard before indexing into `f.choices`.
- **Placeholder text never displayed** (`ui/add_remote_dialog.py`) — `_make_field_widget()` does not call `set_placeholder_text()` even though `ProviderField.placeholder` is set.
- **No process cleanup on app exit** (`application.py`) — mount/sync rclone procs are not terminated on window close.
- **`time.sleep(1.5)` in mount path** (`rclone.py:mount_remote`) — should poll the mountpoint instead.
- **Assertions used for control flow** (`ui/add_remote_dialog.py`) — replace `assert` with explicit `if`/`raise` so `-O` doesn't silently skip guards.
- **`_mount_procs` typed as `dict[str, object]`** (`ui/remotes_page.py`) — should be `dict[str, subprocess.Popen]`.
- **Bare `except Exception` in `_load_image`** (`ui/icons.py`) — narrow to `GLib.Error`, `OSError`, `ValueError`.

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
| `gazan/backend/config.py` | Local path policy |
