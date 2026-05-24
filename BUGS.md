# Known Issues

## Critical

- [x] **Circular import between `application.py` and `window.py`** (`gazan/application.py`, `gazan/ui/window.py`) — `application.py` imports `GazanWindow` at module level before `APP_ID`/`APP_VERSION` are defined; `window.py` now imports those constants from `application.py`. Python resolves the partially-initialised module and raises `ImportError`. App does not start. Fix: move `from gazan.ui.window import GazanWindow` inside `do_activate()`.

- [x] **WebDAV provider lookup broken** (`gazan/backend/providers.py`) — `find_provider()` returns the first provider matching `rclone_type`. WebDAV, Nextcloud, ownCloud, and SharePoint all share `rclone_type="webdav"`, so editing any Nextcloud/ownCloud/SharePoint remote shows WebDAV fields. Affects edit dialog for 3 of 4 WebDAV-based providers.

- [x] **ComboRow invalid selection not handled** (`gazan/ui/add_remote_dialog.py`) — `ComboRow.get_selected()` returns `GTK_INVALID_LIST_POSITION` when nothing is selected; using that value as a list index crashes or silently picks the wrong choice. Affects S3 region, SharePoint vendor, and all choice fields.

- [x] **Placeholder text never displayed** (`gazan/ui/add_remote_dialog.py`) — providers define helpful placeholders (e.g. `"you@proton.me"`, `"example.com"`) but `_make_field_widget()` never calls `set_placeholder_text()`, so users see empty fields with no hints.

## Medium

- [x] **No process cleanup on app exit** (`gazan/application.py`) — mount and sync rclone processes are not terminated when the window closes; they linger after the UI exits.

- [x] **`time.sleep(1.5)` in mount path** (`gazan/backend/rclone.py`) — fixed sleep to wait for mount success is fragile; fails on slow machines, wastes time on fast ones. Should poll the mountpoint instead.

- [x] **Assertions used for control flow** (`gazan/ui/add_remote_dialog.py`) — `assert` statements guard OAuth and save logic; disabled by `python -O`. Replace with explicit `if`/`raise`.

- [x] **Assertions used for control flow** (`gazan/ui/edit_remote_dialog.py`) — three `assert` statements in `_build_form`, `_on_save`, and `_on_save_done`; disabled by `python -O`. Replace with explicit `if`/`raise`.

- [x] **ComboRow invalid selection not handled** (`gazan/ui/edit_remote_dialog.py`) — `_on_save` calls `widget.get_selected()` and indexes into `f.choices` without guarding against `GTK_INVALID_LIST_POSITION`. Same crash as the fixed bug in `add_remote_dialog.py`.

- [x] **Placeholder text never displayed** (`gazan/ui/edit_remote_dialog.py`) — `_make_field_widget()` never calls `set_placeholder_text()`. Same bug as the fixed one in `add_remote_dialog.py`.

- [x] **Unused variable `rtype`** (`gazan/ui/edit_remote_dialog.py`) — `rtype = self._remote["type"]` in `_on_save` is assigned but never read.

- [x] **No guard in `GLib.idle_add` OAuth callback** (`gazan/ui/add_remote_dialog.py`) — fixed: `_closed` flag is set in `_on_dialog_closed` and checked in both `_on_oauth_ready` and `_on_save_done`.

## Minor

- [x] **`__version__` stale** (`gazan/__init__.py`) — reports `"0.2.0"` while the project is at `0.3.0`.

- [x] **`_on_mount_done` parameter typed as `object`** (`gazan/ui/remotes_page.py`) — `proc: object` should be `proc: subprocess.Popen | None`.

- [x] **`_mount_procs` typed as `dict[str, object]`** (`gazan/ui/remotes_page.py`) — should be `dict[str, subprocess.Popen]`.

- [x] **Bare `except Exception` in `_load_image`** (`gazan/ui/icons.py`) — catches too broadly; use specific exception types like `GLib.Error`, `OSError`, `ValueError`.

- [x] **`APP_ID` / `APP_VERSION` not centralized** (`gazan/ui/window.py`, `gazan/application.py`) — `APP_ID` is duplicated in both files; `APP_VERSION` exists only in `window.py`. Both should be defined once in `application.py` and imported where needed.
