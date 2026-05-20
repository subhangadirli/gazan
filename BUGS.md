# Known Issues

## Critical

- [ ] **WebDAV provider lookup broken** (`gazan/backend/providers.py`) — `find_provider()` returns the first provider matching `rclone_type`. WebDAV, Nextcloud, ownCloud, and SharePoint all share `rclone_type="webdav"`, so editing any Nextcloud/ownCloud/SharePoint remote shows WebDAV fields. Affects edit dialog for 3 of 4 WebDAV-based providers.

- [ ] **ComboRow invalid selection not handled** (`gazan/ui/add_remote_dialog.py`) — `ComboRow.get_selected()` returns `GTK_INVALID_LIST_POSITION` when nothing is selected; using that value as a list index crashes or silently picks the wrong choice. Affects S3 region, SharePoint vendor, and all choice fields.

- [ ] **Placeholder text never displayed** (`gazan/ui/add_remote_dialog.py`) — providers define helpful placeholders (e.g. `"you@proton.me"`, `"example.com"`) but `_make_field_widget()` never calls `set_placeholder_text()`, so users see empty fields with no hints.

## Medium

- [ ] **No process cleanup on app exit** (`gazan/application.py`) — mount and sync rclone processes are not terminated when the window closes; they linger after the UI exits.

- [ ] **`time.sleep(1.5)` in mount path** (`gazan/backend/rclone.py`) — fixed sleep to wait for mount success is fragile; fails on slow machines, wastes time on fast ones. Should poll the mountpoint instead.

- [ ] **Assertions used for control flow** (`gazan/ui/add_remote_dialog.py`) — `assert` statements guard OAuth and save logic; disabled by `python -O`. Replace with explicit `if`/`raise`.

- [ ] **No guard in `GLib.idle_add` OAuth callback** (`gazan/ui/add_remote_dialog.py`) — if the dialog is closed before the idle callback fires, widget access will fail. Need a `self._closed` check inside the callback.

## Minor

- [ ] **`_mount_procs` typed as `dict[str, object]`** (`gazan/ui/remotes_page.py`) — should be `dict[str, subprocess.Popen]`.

- [ ] **Bare `except Exception` in `_load_image`** (`gazan/ui/icons.py`) — catches too broadly; use specific exception types like `GLib.Error`, `OSError`, `ValueError`.

- [ ] **`APP_ID` / `APP_VERSION` not centralized** (`gazan/ui/window.py`) — defined in `window.py` instead of `application.py`, making version bumps error-prone.
