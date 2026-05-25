# TODO

## Bugs

### Critical

- [x] **Circular import between `application.py` and `window.py`** (`gazan/application.py`, `gazan/ui/window.py`) — `application.py` imports `GazanWindow` at module level before `APP_ID`/`APP_VERSION` are defined; `window.py` now imports those constants from `application.py`. Python resolves the partially-initialised module and raises `ImportError`. App does not start. Fix: move `from gazan.ui.window import GazanWindow` inside `do_activate()`.

- [x] **WebDAV provider lookup broken** (`gazan/backend/providers.py`) — `find_provider()` returns the first provider matching `rclone_type`. WebDAV, Nextcloud, ownCloud, and SharePoint all share `rclone_type="webdav"`, so editing any Nextcloud/ownCloud/SharePoint remote shows WebDAV fields. Affects edit dialog for 3 of 4 WebDAV-based providers.

- [x] **ComboRow invalid selection not handled** (`gazan/ui/add_remote_dialog.py`) — `ComboRow.get_selected()` returns `GTK_INVALID_LIST_POSITION` when nothing is selected; using that value as a list index crashes or silently picks the wrong choice. Affects S3 region, SharePoint vendor, and all choice fields.

- [x] **Placeholder text never displayed** (`gazan/ui/add_remote_dialog.py`) — providers define helpful placeholders (e.g. `"you@proton.me"`, `"example.com"`) but `_make_field_widget()` never calls `set_placeholder_text()`, so users see empty fields with no hints.

### Medium

- [x] **No process cleanup on app exit** (`gazan/application.py`) — mount and sync rclone processes are not terminated when the window closes; they linger after the UI exits.

- [x] **`time.sleep(1.5)` in mount path** (`gazan/backend/rclone.py`) — fixed sleep to wait for mount success is fragile; fails on slow machines, wastes time on fast ones. Should poll the mountpoint instead.

- [x] **Assertions used for control flow** (`gazan/ui/add_remote_dialog.py`) — `assert` statements guard OAuth and save logic; disabled by `python -O`. Replace with explicit `if`/`raise`.

- [x] **Assertions used for control flow** (`gazan/ui/edit_remote_dialog.py`) — three `assert` statements in `_build_form`, `_on_save`, and `_on_save_done`; disabled by `python -O`. Replace with explicit `if`/`raise`.

- [x] **ComboRow invalid selection not handled** (`gazan/ui/edit_remote_dialog.py`) — `_on_save` calls `widget.get_selected()` and indexes into `f.choices` without guarding against `GTK_INVALID_LIST_POSITION`. Same crash as the fixed bug in `add_remote_dialog.py`.

- [x] **Placeholder text never displayed** (`gazan/ui/edit_remote_dialog.py`) — `_make_field_widget()` never calls `set_placeholder_text()`. Same bug as the fixed one in `add_remote_dialog.py`.

- [x] **Unused variable `rtype`** (`gazan/ui/edit_remote_dialog.py`) — `rtype = self._remote["type"]` in `_on_save` is assigned but never read.

- [x] **No guard in `GLib.idle_add` OAuth callback** (`gazan/ui/add_remote_dialog.py`) — fixed: `_closed` flag is set in `_on_dialog_closed` and checked in both `_on_oauth_ready` and `_on_save_done`.

- [x] **Concurrent sync leaks first process** (`gazan/ui/remotes_page.py`, `gazan/ui/transfer_panel.py`) — `_run_sync` calls `TransferPanel.start()` which overwrites `_proc` without terminating the previous one. The first rclone sync process runs uncancellable and untracked; when it finishes its `on_done` fires `finish()`, hiding the panel while the second sync is still running. Fixed by guarding `_open_sync_dialog` and `_run_sync` with `TransferPanel.is_active()`.

- [x] **`list_remotes()` swallows rclone errors** (`gazan/backend/rclone.py`) — if rclone is found but exits non-zero (e.g. corrupt config, permission error), `list_remotes()` returns `[]` and `get_all_remote_configs()` returns `{}` silently. `_load_remotes` only catches `RcloneNotFoundError`, so the UI shows the "No cloud storage" empty page instead of the error page. Fixed: both functions now raise `RcloneError` on non-zero exit; `_load_remotes` catches it and shows the error page with the actual message.

- [x] **`get_remote_config()` swallows rclone errors** (`gazan/backend/rclone.py`) — same pattern as the fixed `list_remotes()` bug. If rclone fails, `get_remote_config()` returns `{}` silently, causing the edit dialog to open with all fields blank instead of showing an error.

### Minor

- [x] **`__version__` stale** (`gazan/__init__.py`) — reports `"0.2.0"` while the project is at `0.3.0`.

- [x] **`_on_mount_done` parameter typed as `object`** (`gazan/ui/remotes_page.py`) — `proc: object` should be `proc: subprocess.Popen | None`.

- [x] **`_mount_procs` typed as `dict[str, object]`** (`gazan/ui/remotes_page.py`) — should be `dict[str, subprocess.Popen]`.

- [x] **Edit dialog `find_provider` called without vendor at init** (`gazan/ui/edit_remote_dialog.py`) — `find_provider(remote["type"])` on line 28 ignores the `"vendor"` key already present in the remote dict. For Nextcloud/ownCloud/SharePoint remotes `self._provider` is the plain WebDAV provider until `_build_form` corrects it.

- [x] **No guard against starting a second sync while one is running** (`gazan/ui/remotes_page.py`) — the Sync dialog opens fresh each time with no indication that a sync is already active.

- [x] **Bare `except Exception` in `_load_image`** (`gazan/ui/icons.py`) — catches too broadly; use specific exception types like `GLib.Error`, `OSError`, `ValueError`.

- [x] **`APP_ID` / `APP_VERSION` not centralized** (`gazan/ui/window.py`, `gazan/application.py`) — `APP_ID` is duplicated in both files; `APP_VERSION` exists only in `window.py`. Both should be defined once in `application.py` and imported where needed.

- [x] **`AGENTS.md` Known Bugs section is stale** — still lists all the bugs above as unfixed. Should be updated to reflect current state.

---

## Features

- [x] **Usage info goes stale** (`gazan/ui/remotes_page.py`) — `_fetch_usage` is called once when remotes load and never again. Storage usage shown in row subtitles becomes outdated if the app is left open. Add a periodic refresh or a manual refresh button.

- [x] **No system notification on successful mount** (`gazan/ui/remotes_page.py`) — mount failure sends a `Gio.Notification`, but mount success only shows a toast. If the window is in the background the user gets no feedback. Send a notification on success too.

- [x] **No rename remote** (`gazan/ui/remotes_page.py`, `gazan/backend/rclone.py`) — rclone supports `rclone config rename` but Gazan has no UI for it. The edit dialog only edits credentials, not the remote's name.

- [x] **Mount directory not persisted** (`gazan/ui/remotes_page.py`) — if a remote is mounted to a non-default path, the mount dialog resets to `~/Sync/<name>` next time it is opened. The chosen path should be remembered per remote.
