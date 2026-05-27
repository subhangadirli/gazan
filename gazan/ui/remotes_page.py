import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from gazan.ui import icons  # noqa: E402
from gazan.ui.edit_remote_dialog import EditRemoteDialog  # noqa: E402
from gazan.ui.transfer_panel import TransferPanel  # noqa: E402
from gazan.backend import rclone  # noqa: E402
from gazan.backend import config as gazan_config  # noqa: E402
from gazan.backend import systemd as gazan_systemd  # noqa: E402
from gazan.backend import autostart as gazan_autostart  # noqa: E402
from gazan.backend.providers import find_provider  # noqa: E402


def _format_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def _format_usage(info: dict) -> str:
    used = info.get("used")
    total = info.get("total")
    if used is None:
        return ""
    if total:
        return f"{_format_bytes(used)} / {_format_bytes(total)}"
    return f"{_format_bytes(used)} used"


class RemotesPage(Gtk.Box):
    def __init__(
        self,
        on_add_remote_requested: Callable[[], None],
        on_status_message: Callable[[str], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)

        self._on_add_remote_requested = on_add_remote_requested
        self._on_status_message = on_status_message
        self._remotes: list[dict] = []
        self._rows: list[Adw.ActionRow] = []
        self._mount_dirs: dict[str, str] = {}
        self._mount_procs: dict[str, subprocess.Popen] = {}
        self._saved_mount_paths: dict[str, str] = gazan_config.load_mount_paths()
        self._usage_refresh_source: int | None = None
        self._narrow: bool = False
        self._systemd_available: bool = (
            not rclone.is_flatpak() and gazan_systemd.is_available()
        )
        self._systemd_mounts: set[str] = set()
        self._daemon_mounts: set[str] = set()
        # per-row widget refs for live state updates
        self._row_widgets: dict[str, dict] = {}

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_hexpand(True)
        self.append(self._stack)

        self._stack.add_named(self._build_loading_page(), "loading")
        self._stack.add_named(self._build_empty_page(), "empty")
        self._stack.add_named(self._build_error_page(), "error")

        self._list_page = Adw.PreferencesPage()
        self._list_group = Adw.PreferencesGroup(title="Cloud storage")
        self._list_page.add(self._list_group)
        self._stack.add_named(self._list_page, "list")

        self._transfer_panel = TransferPanel()
        self.append(self._transfer_panel)

        self._mount_dirs = rclone.list_active_mounts()
        if self._systemd_available:
            self._systemd_mounts = {
                name for name in self._mount_dirs if gazan_systemd.has_unit(name)
            }
        self._stack.set_visible_child_name("loading")
        self._load_remotes()

    @property
    def remotes(self) -> list[dict]:
        return list(self._remotes)

    def refresh(self) -> None:
        self._stack.set_visible_child_name("loading")
        self._load_remotes()

    def set_narrow(self, narrow: bool) -> None:
        self._narrow = narrow
        for name, widgets in self._row_widgets.items():
            is_mounted = name in self._mount_dirs
            widgets["mount_btn"].set_visible(not is_mounted and not narrow)
            widgets["unmount_btn"].set_visible(is_mounted and not narrow)
            widgets["open_btn"].set_visible(is_mounted and not narrow)
            widgets["menu_mount_btn"].set_visible(not is_mounted and narrow)
            widgets["menu_unmount_btn"].set_visible(is_mounted and narrow)
            widgets["menu_open_btn"].set_visible(is_mounted and narrow)

    def _build_loading_page(self) -> Gtk.Widget:
        spinner = Gtk.Spinner(spinning=True)
        spinner.set_size_request(48, 48)
        spinner.set_halign(Gtk.Align.CENTER)
        spinner.set_valign(Gtk.Align.CENTER)
        return spinner

    def _build_empty_page(self) -> Adw.StatusPage:
        page = Adw.StatusPage(
            icon_name="folder-cloud-symbolic",
            title="No cloud storage",
            description="Add a cloud storage provider to get started",
        )
        button = Gtk.Button(label="Add cloud storage")
        button.add_css_class("pill")
        button.add_css_class("suggested-action")
        button.set_halign(Gtk.Align.CENTER)
        button.connect("clicked", lambda _b: self._on_add_remote_requested())
        page.set_child(button)
        return page

    def _build_error_page(self) -> Adw.StatusPage:
        self._error_page = Adw.StatusPage(icon_name="dialog-error-symbolic")
        return self._error_page

    def _load_remotes(self) -> None:
        def worker() -> None:
            try:
                remotes = rclone.list_remotes()
                configs = rclone.get_all_remote_configs()
                for r in remotes:
                    vendor = configs.get(r["name"], {}).get("vendor")
                    if vendor:
                        r["vendor"] = vendor
                error: BaseException | None = None
            except (rclone.RcloneNotFoundError, rclone.RcloneError) as e:
                remotes = []
                error = e
            GLib.idle_add(self._on_remotes_loaded, remotes, error)

        threading.Thread(target=worker, daemon=True).start()

    def _on_remotes_loaded(
        self,
        remotes: list[dict],
        error: BaseException | None,
    ) -> bool:
        if error is not None:
            if isinstance(error, rclone.RcloneNotFoundError):
                self._error_page.set_title("rclone not found")
                self._error_page.set_description(
                    "Gazan needs the rclone command-line tool. "
                    "Install it from your distribution's package manager."
                )
            else:
                self._error_page.set_title("Failed to load remotes")
                self._error_page.set_description(str(error))
            self._stack.set_visible_child_name("error")
            return False

        self._remotes = remotes
        self._row_widgets.clear()
        self._clear_rows()

        if not remotes:
            self._stack.set_visible_child_name("empty")
            return False

        for remote in remotes:
            row = Adw.ActionRow(title=remote["name"], subtitle=remote["type"])
            p = find_provider(remote["type"], remote.get("vendor"))
            icon = icons.provider_image(p.icon_file if p else None, size=32)
            row.add_prefix(icon)
            self._add_row_actions(row, remote)
            self._list_group.add(row)
            self._rows.append(row)

        self._stack.set_visible_child_name("list")
        for remote in remotes:
            self._fetch_usage(remote["name"])
        self._schedule_usage_refresh()
        return False

    def _clear_rows(self) -> None:
        for row in self._rows:
            self._list_group.remove(row)
        self._rows.clear()

    def _add_row_actions(self, row: Adw.ActionRow, remote: dict) -> None:
        name = remote["name"]
        is_mounted = name in self._mount_dirs

        # Mount status icon (shown when mounted)
        badge = Gtk.Image.new_from_icon_name("object-select-symbolic")
        badge.add_css_class("success")
        badge.set_tooltip_text("Mounted")
        badge.set_pixel_size(16)
        badge.set_margin_end(4)
        badge.set_visible(is_mounted)

        open_button = Gtk.Button()
        open_icon = "folder-symbolic" if rclone.is_flatpak() else "folder-open-symbolic"
        open_button.set_child(Gtk.Image.new_from_icon_name(open_icon))
        open_button.set_tooltip_text("Open mounted folder")
        open_button.add_css_class("flat")
        open_button.set_visible(is_mounted)
        open_button.connect("clicked", lambda _b: self._open_mounted_folder(name))

        mount_button = Gtk.Button(icon_name="drive-harddisk-symbolic")
        mount_button.set_tooltip_text("Mount")
        mount_button.add_css_class("flat")
        mount_button.set_visible(not is_mounted)
        if rclone.is_flatpak():
            mount_button.connect("clicked", lambda _b: self._open_flatpak_mount_info(remote))
        else:
            mount_button.connect("clicked", lambda _b: self._open_mount_dialog(remote))

        unmount_button = Gtk.Button(icon_name="media-eject-symbolic")
        unmount_button.set_tooltip_text("Unmount")
        unmount_button.add_css_class("flat")
        unmount_button.set_visible(is_mounted)
        unmount_button.connect("clicked", lambda _b: self._open_unmount_dialog(remote))

        # ⋮ menu — mount/open/unmount only shown in narrow mode; suffix buttons cover wide mode.
        popover = Gtk.Popover()
        popover.set_has_arrow(False)
        menu_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        menu_box.set_margin_top(4)
        menu_box.set_margin_bottom(4)
        menu_box.set_margin_start(4)
        menu_box.set_margin_end(4)

        menu_open_btn = Gtk.Button(label="Open folder")
        menu_open_btn.add_css_class("flat")
        menu_open_btn.set_visible(False)
        menu_open_btn.connect("clicked", lambda _b: (popover.popdown(), self._open_mounted_folder(name)))

        menu_mount_btn = Gtk.Button(label="Mount")
        menu_mount_btn.add_css_class("flat")
        menu_mount_btn.set_visible(False)
        if rclone.is_flatpak():
            menu_mount_btn.connect("clicked", lambda _b: (popover.popdown(), self._open_flatpak_mount_info(remote)))
        else:
            menu_mount_btn.connect("clicked", lambda _b: (popover.popdown(), self._open_mount_dialog(remote)))

        menu_unmount_btn = Gtk.Button(label="Unmount")
        menu_unmount_btn.add_css_class("flat")
        menu_unmount_btn.set_visible(False)
        menu_unmount_btn.connect("clicked", lambda _b: (popover.popdown(), self._open_unmount_dialog(remote)))

        sync_btn = Gtk.Button(label="Sync")
        sync_btn.add_css_class("flat")
        sync_btn.connect("clicked", lambda _b: (popover.popdown(), self._open_sync_dialog(remote)))

        provider = find_provider(remote["type"], remote.get("vendor"))
        edit_btn: Gtk.Button | None = None
        if provider is not None and provider.auth_kind == "credentials" and provider.supports_edit:
            edit_btn = Gtk.Button(label="Edit")
            edit_btn.add_css_class("flat")
            edit_btn.connect("clicked", lambda _b: (popover.popdown(), self._open_edit_dialog(remote)))

        rename_btn = Gtk.Button(label="Rename")
        rename_btn.add_css_class("flat")
        rename_btn.connect("clicked", lambda _b: (popover.popdown(), self._open_rename_dialog(remote)))

        delete_btn = Gtk.Button(label="Delete")
        delete_btn.add_css_class("destructive-action")
        delete_btn.connect("clicked", lambda _b: (popover.popdown(), self._confirm_delete(remote)))

        menu_box.append(menu_open_btn)
        menu_box.append(menu_mount_btn)
        menu_box.append(menu_unmount_btn)
        menu_box.append(sync_btn)
        if edit_btn is not None:
            menu_box.append(edit_btn)
        menu_box.append(rename_btn)
        menu_box.append(delete_btn)
        popover.set_child(menu_box)

        more_button = Gtk.MenuButton(
            icon_name="view-more-symbolic",
            tooltip_text="More actions",
            popover=popover,
        )
        more_button.add_css_class("flat")

        self._row_widgets[name] = {
            "row": row,
            "badge": badge,
            "mount_btn": mount_button,
            "unmount_btn": unmount_button,
            "open_btn": open_button,
            "menu_mount_btn": menu_mount_btn,
            "menu_unmount_btn": menu_unmount_btn,
            "menu_open_btn": menu_open_btn,
            "rtype": remote["type"],
        }

        row.add_suffix(badge)
        row.add_suffix(unmount_button)
        row.add_suffix(mount_button)
        row.add_suffix(open_button)
        row.add_suffix(more_button)

    def _schedule_usage_refresh(self) -> None:
        if self._usage_refresh_source is not None:
            GLib.source_remove(self._usage_refresh_source)
        self._usage_refresh_source = GLib.timeout_add_seconds(
            300, self._refresh_usage
        )

    def _refresh_usage(self) -> bool:
        for remote in self._remotes:
            self._fetch_usage(remote["name"])
        return True  # keep repeating

    def _fetch_usage(self, name: str) -> None:
        def worker() -> None:
            info = rclone.get_remote_about(name)
            GLib.idle_add(self._on_usage_ready, name, info)

        threading.Thread(target=worker, daemon=True).start()

    def _on_usage_ready(self, name: str, info: dict | None) -> bool:
        widgets = self._row_widgets.get(name)
        if widgets is None or info is None:
            return False
        usage = _format_usage(info)
        rtype = widgets["rtype"]
        subtitle = f"{rtype} · {usage}" if usage else rtype
        widgets["row"].set_subtitle(subtitle)
        return False

    def _update_row_state(self, name: str, is_mounted: bool) -> None:
        widgets = self._row_widgets.get(name)
        if widgets is None:
            return
        widgets["badge"].set_visible(is_mounted)
        widgets["mount_btn"].set_visible(not is_mounted and not self._narrow)
        widgets["unmount_btn"].set_visible(is_mounted and not self._narrow)
        widgets["open_btn"].set_visible(is_mounted and not self._narrow)
        widgets["menu_mount_btn"].set_visible(not is_mounted and self._narrow)
        widgets["menu_unmount_btn"].set_visible(is_mounted and self._narrow)
        widgets["menu_open_btn"].set_visible(is_mounted and self._narrow)

    # ── open mounted folder ──────────────────────────────────────────────────

    def _open_mounted_folder(self, remote_name: str) -> None:
        mount_dir = self._mount_dirs.get(remote_name)
        if mount_dir is None:
            mount_dir = rclone.list_active_mounts().get(
                remote_name,
                self._default_dir(remote_name),
            )
        path = Path(mount_dir).expanduser()
        if not path.exists():
            self._on_status_message(f"Mount folder not found: {path}")
            return
        try:
            Gio.AppInfo.launch_default_for_uri(path.resolve().as_uri(), None)
        except GLib.Error as e:
            self._on_status_message(f"Couldn't open folder: {e.message}")

    def _default_dir(self, remote_name: str) -> str:
        return gazan_config.remote_dir(remote_name)

    # ── mount ────────────────────────────────────────────────────────────────

    def _open_flatpak_mount_info(self, remote: dict) -> None:
        name = remote["name"]
        mount_dir = self._default_dir(name)
        command = f"rclone mount {name}: {mount_dir} --vfs-cache-mode writes"

        dialog = Adw.Dialog()
        dialog.set_title("Mounting not available")
        dialog.set_content_width(520)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())

        body_label = Gtk.Label(
            label=(
                "Mounting is not available in the Flatpak version due to sandbox restrictions.\n\n"
                "To use this feature, install rclone on your system and run the following "
                "command in a terminal:"
            ),
            wrap=True,
            justify=Gtk.Justification.LEFT,
        )
        body_label.set_halign(Gtk.Align.START)

        cmd_label = Gtk.Label(label=command, selectable=True, wrap=True)
        cmd_label.set_halign(Gtk.Align.START)
        cmd_label.add_css_class("monospace")
        cmd_frame = Gtk.Frame()
        cmd_frame.set_child(cmd_label)
        cmd_label.set_margin_top(8)
        cmd_label.set_margin_bottom(8)
        cmd_label.set_margin_start(8)
        cmd_label.set_margin_end(8)

        copy_button = Gtk.Button(label="Copy Command")
        copy_button.add_css_class("pill")
        copy_button.set_halign(Gtk.Align.CENTER)

        def _copy(_b: Gtk.Button) -> None:
            clipboard = Gdk.Display.get_default().get_clipboard()
            clipboard.set_content(
                Gdk.ContentProvider.new_for_value(
                    GObject.Value(GObject.TYPE_STRING, command)
                )
            )
            copy_button.set_label("Copied!")
            GLib.timeout_add(1500, lambda: copy_button.set_label("Copy Command") or False)

        copy_button.connect("clicked", _copy)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.append(body_label)
        box.append(cmd_frame)
        box.append(copy_button)

        clamp = Adw.Clamp(maximum_size=520)
        clamp.set_child(box)
        toolbar.set_content(clamp)
        dialog.set_child(toolbar)
        dialog.present(self.get_root())

    def _open_mount_dialog(self, remote: dict) -> None:
        dialog = Adw.Dialog()
        dialog.set_title(f"Mount {remote['name']}")
        dialog.set_content_width(520)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        mount_button = Gtk.Button(label="Mount")
        mount_button.add_css_class("suggested-action")
        header.pack_end(mount_button)
        toolbar.add_top_bar(header)

        group = Adw.PreferencesGroup(
            title="Mount Options",
            description="Mounted folders can be opened from Nautilus, Thunar, and other file managers.",
        )
        mount_dir = Adw.EntryRow(title="Mount folder")
        mount_dir.set_text(
            self._saved_mount_paths.get(remote["name"]) or self._default_dir(remote["name"])
        )
        group.add(mount_dir)

        enable_row: Adw.SwitchRow | None = None
        if not rclone.is_flatpak():
            enable_row = Adw.SwitchRow(
                title="Enable at login",
                subtitle="Automatically mount this remote when you log in",
            )
            group.add(enable_row)

        clamp = Adw.Clamp(maximum_size=560, margin_top=12, margin_bottom=12)
        clamp.set_child(group)
        toolbar.set_content(clamp)
        dialog.set_child(toolbar)

        mount_button.connect(
            "clicked",
            lambda _b: self._run_mount(
                remote["name"],
                mount_dir.get_text().strip(),
                enable_row.get_active() if enable_row else False,
                dialog,
            ),
        )
        dialog.present(self.get_root())

    def _run_mount(
        self, remote_name: str, mount_dir: str, enable_at_login: bool, dialog: Adw.Dialog
    ) -> None:
        if not mount_dir:
            self._on_status_message("Mount folder is required")
            return
        dialog.close()
        self._on_status_message(f"Mounting {remote_name}…")

        if self._systemd_available:
            def worker() -> None:
                try:
                    gazan_systemd.write_unit(remote_name, mount_dir, rclone.RCLONE_BIN)
                    gazan_systemd.daemon_reload()
                    gazan_systemd.start(remote_name, mount_dir)
                    if enable_at_login:
                        gazan_systemd.enable(remote_name)
                    error: str | None = None
                except Exception as e:
                    error = str(e)
                GLib.idle_add(self._on_mount_done, remote_name, mount_dir, None, error, True)
        else:
            def worker() -> None:
                try:
                    rclone.mount_remote_daemon(remote_name, mount_dir)
                    if enable_at_login:
                        gazan_autostart.write_entry(remote_name, mount_dir, rclone.RCLONE_BIN)
                    error: str | None = None
                except (rclone.RcloneError, rclone.RcloneNotFoundError) as e:
                    error = str(e)
                GLib.idle_add(self._on_mount_done, remote_name, mount_dir, None, error, False, True)

        threading.Thread(target=worker, daemon=True).start()

    def _on_mount_done(
        self,
        remote_name: str,
        mount_dir: str,
        proc: subprocess.Popen | None,
        error: str | None,
        is_systemd: bool = False,
        is_daemon: bool = False,
    ) -> bool:
        if error is not None:
            self._on_status_message(f"Mount failed: {error}")
            self._send_notification("Mount failed", f'"{remote_name}": {error}', error=True)
            return False
        self._mount_dirs[remote_name] = mount_dir
        if is_systemd:
            self._systemd_mounts.add(remote_name)
        elif is_daemon:
            self._daemon_mounts.add(remote_name)
        elif proc is not None:
            self._mount_procs[remote_name] = proc
        self._saved_mount_paths[remote_name] = mount_dir
        gazan_config.save_mount_paths(self._saved_mount_paths)
        self._update_row_state(remote_name, is_mounted=True)
        self._on_status_message(f"Mounted {remote_name} at {mount_dir}")
        self._send_notification("Mounted", f'"{remote_name}" mounted at {mount_dir}')
        return False

    # ── unmount ──────────────────────────────────────────────────────────────

    def _open_unmount_dialog(self, remote: dict) -> None:
        dialog = Adw.Dialog()
        dialog.set_title(f"Unmount {remote['name']}")
        dialog.set_content_width(520)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        unmount_button = Gtk.Button(label="Unmount")
        unmount_button.add_css_class("destructive-action")
        header.pack_end(unmount_button)
        toolbar.add_top_bar(header)

        group = Adw.PreferencesGroup(
            title="Unmount Options",
            description="Provide the mount folder used when mounting this remote.",
        )
        mount_dir = Adw.EntryRow(title="Mount folder")
        mount_dir.set_text(
            self._mount_dirs.get(
                remote["name"],
                rclone.list_active_mounts().get(
                    remote["name"],
                    self._default_dir(remote["name"]),
                ),
            )
        )
        group.add(mount_dir)

        clamp = Adw.Clamp(maximum_size=560, margin_top=12, margin_bottom=12)
        clamp.set_child(group)
        toolbar.set_content(clamp)
        dialog.set_child(toolbar)

        unmount_button.connect(
            "clicked",
            lambda _b: self._run_unmount(remote["name"], mount_dir.get_text().strip(), dialog),
        )
        dialog.present(self.get_root())

    def _run_unmount(self, remote_name: str, mount_dir: str, dialog: Adw.Dialog) -> None:
        if not mount_dir:
            self._on_status_message("Mount folder is required")
            return
        dialog.close()
        self._on_status_message("Unmounting…")
        is_systemd = remote_name in self._systemd_mounts
        proc = self._mount_procs.get(remote_name)

        def worker() -> None:
            try:
                if is_systemd:
                    if gazan_systemd.is_enabled(remote_name):
                        gazan_systemd.disable(remote_name)
                    gazan_systemd.stop(remote_name)
                    gazan_systemd.remove_unit(remote_name)
                    gazan_systemd.daemon_reload()
                else:
                    rclone.unmount_remote(mount_dir, proc)
                error: str | None = None
            except Exception as e:
                error = str(e)
            GLib.idle_add(self._on_unmount_done, remote_name, mount_dir, error)

        threading.Thread(target=worker, daemon=True).start()

    def _on_unmount_done(self, remote_name: str, mount_dir: str, error: str | None) -> bool:
        if error is not None:
            self._on_status_message(f"Unmount failed: {error}")
            return False
        self._mount_dirs.pop(remote_name, None)
        self._mount_procs.pop(remote_name, None)
        self._systemd_mounts.discard(remote_name)
        self._daemon_mounts.discard(remote_name)
        gazan_autostart.remove_entry(remote_name)
        self._update_row_state(remote_name, is_mounted=False)
        self._on_status_message(f"Unmounted {mount_dir}")
        return False

    # ── sync ─────────────────────────────────────────────────────────────────

    def _open_sync_dialog(self, remote: dict) -> None:
        if self._transfer_panel.is_active():
            self._on_status_message("A sync is already in progress")
            return
        dialog = Adw.Dialog()
        dialog.set_title(f"Sync {remote['name']}")
        dialog.set_content_width(520)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        run_button = Gtk.Button(label="Run")
        run_button.add_css_class("suggested-action")
        header.pack_end(run_button)
        toolbar.add_top_bar(header)

        group = Adw.PreferencesGroup(
            title="Sync Options",
            description="Choose direction and paths for this sync job.",
        )
        direction = Adw.ComboRow(title="Direction")
        directions = Gtk.StringList.new(["Upload local → cloud", "Download cloud → local"])
        direction.set_model(directions)
        direction.set_selected(0)

        local_dir = Adw.EntryRow(title="Local folder")
        local_dir.set_text(self._default_dir(remote["name"]))

        remote_path = Adw.EntryRow(title="Remote path (optional)")
        remote_path.set_text("")

        group.add(direction)
        group.add(local_dir)
        group.add(remote_path)

        clamp = Adw.Clamp(maximum_size=560, margin_top=12, margin_bottom=12)
        clamp.set_child(group)
        toolbar.set_content(clamp)
        dialog.set_child(toolbar)

        run_button.connect(
            "clicked",
            lambda _b: self._run_sync(
                remote_name=remote["name"],
                local_dir=local_dir.get_text().strip(),
                remote_path=remote_path.get_text().strip(),
                upload=direction.get_selected() == 0,
                dialog=dialog,
            ),
        )
        dialog.present(self.get_root())

    def _run_sync(
        self,
        remote_name: str,
        local_dir: str,
        remote_path: str,
        upload: bool,
        dialog: Adw.Dialog,
    ) -> None:
        if not local_dir:
            self._on_status_message("Local folder is required")
            return
        if self._transfer_panel.is_active():
            self._on_status_message("A sync is already in progress")
            return
        dialog.close()

        local_path = Path(local_dir).expanduser()
        remote_spec = f"{remote_name}:{remote_path.lstrip('/')}"

        local_path.mkdir(parents=True, exist_ok=True)
        if upload:
            src, dst = str(local_path), remote_spec
        else:
            src, dst = remote_spec, str(local_path)

        direction = "upload" if upload else "download"
        proc = rclone.start_sync_live(
            src=src,
            dst=dst,
            on_progress=lambda p: GLib.idle_add(self._transfer_panel.update, p),
            on_done=lambda err: GLib.idle_add(self._on_sync_done, remote_name, err),
        )
        self._transfer_panel.start(remote_name, direction, proc)

    def _send_notification(self, title: str, body: str, error: bool = False) -> None:
        app = Gio.Application.get_default()
        if app is None:
            return
        notif = Gio.Notification.new(title)
        notif.set_body(body)
        notif.set_priority(
            Gio.NotificationPriority.URGENT if error else Gio.NotificationPriority.NORMAL
        )
        app.send_notification(None, notif)

    def _on_sync_done(self, remote_name: str, error: str | None) -> bool:
        self._transfer_panel.finish(error)
        if error is None:
            self._fetch_usage(remote_name)
            self._on_status_message(f"Sync complete: {remote_name}")
            self._send_notification(
                "Sync complete", f'"{remote_name}" synced successfully'
            )
        else:
            self._on_status_message(f"Sync failed: {error}")
            self._send_notification("Sync failed", f'"{remote_name}": {error}', error=True)
        return False

    # ── edit ─────────────────────────────────────────────────────────────────

    def _open_edit_dialog(self, remote: dict) -> None:
        dialog = EditRemoteDialog(
            remote=remote,
            on_remote_updated=self._on_remote_updated,
        )
        dialog.present(self.get_root())

    def _on_remote_updated(self, name: str) -> None:
        self._on_status_message(f"Updated {name}")

    # ── rename ───────────────────────────────────────────────────────────────

    def _open_rename_dialog(self, remote: dict) -> None:
        old_name = remote["name"]
        dialog = Adw.Dialog()
        dialog.set_title(f"Rename {old_name}")
        dialog.set_content_width(520)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        rename_button = Gtk.Button(label="Rename")
        rename_button.add_css_class("suggested-action")
        header.pack_end(rename_button)
        toolbar.add_top_bar(header)

        group = Adw.PreferencesGroup(title="New name")
        name_row = Adw.EntryRow(title="Remote name")
        name_row.set_text(old_name)
        group.add(name_row)

        clamp = Adw.Clamp(maximum_size=560, margin_top=12, margin_bottom=12)
        clamp.set_child(group)
        toolbar.set_content(clamp)
        dialog.set_child(toolbar)

        rename_button.connect(
            "clicked",
            lambda _b: self._run_rename(old_name, name_row.get_text().strip(), dialog),
        )
        dialog.present(self.get_root())

    def _run_rename(self, old_name: str, new_name: str, dialog: Adw.Dialog) -> None:
        if not new_name:
            self._on_status_message("Remote name is required")
            return
        if any(c in new_name for c in ":/ \t"):
            self._on_status_message("Name can't contain spaces, slashes, or colons")
            return
        existing = {r["name"] for r in self._remotes} - {old_name}
        if new_name in existing:
            self._on_status_message(f'A connection named “{new_name}” already exists')
            return
        if new_name == old_name:
            dialog.close()
            return
        dialog.close()
        self._on_status_message(f"Renaming {old_name}…")
        had_systemd_unit = old_name in self._systemd_mounts
        had_daemon_mount = old_name in self._daemon_mounts
        old_mount_dir = self._mount_dirs.get(old_name, "")

        def worker() -> None:
            try:
                rclone.rename_remote(old_name, new_name)
                if had_systemd_unit:
                    was_enabled = gazan_systemd.is_enabled(old_name)
                    gazan_systemd.stop(old_name)
                    if was_enabled:
                        gazan_systemd.disable(old_name)
                    gazan_systemd.remove_unit(old_name)
                    if old_mount_dir:
                        gazan_systemd.write_unit(new_name, old_mount_dir, rclone.RCLONE_BIN)
                        gazan_systemd.daemon_reload()
                        gazan_systemd.start(new_name, old_mount_dir)
                        if was_enabled:
                            gazan_systemd.enable(new_name)
                    else:
                        gazan_systemd.daemon_reload()
                elif had_daemon_mount and old_mount_dir:
                    had_autostart = gazan_autostart.has_entry(old_name)
                    rclone.unmount_remote(old_mount_dir, None)
                    gazan_autostart.remove_entry(old_name)
                    rclone.mount_remote_daemon(new_name, old_mount_dir)
                    if had_autostart:
                        gazan_autostart.write_entry(new_name, old_mount_dir, rclone.RCLONE_BIN)
                error: str | None = None
            except Exception as e:
                error = str(e)
            GLib.idle_add(self._on_rename_done, old_name, new_name, error, had_systemd_unit, had_daemon_mount)

        threading.Thread(target=worker, daemon=True).start()

    def _on_rename_done(
        self, old_name: str, new_name: str, error: str | None,
        had_systemd_unit: bool = False, had_daemon_mount: bool = False,
    ) -> bool:
        if error is not None:
            self._on_status_message(f"Rename failed: {error}")
            return False
        if old_name in self._mount_dirs:
            self._mount_dirs[new_name] = self._mount_dirs.pop(old_name)
        if old_name in self._mount_procs:
            self._mount_procs[new_name] = self._mount_procs.pop(old_name)
        if had_systemd_unit:
            self._systemd_mounts.discard(old_name)
            self._systemd_mounts.add(new_name)
        if had_daemon_mount:
            self._daemon_mounts.discard(old_name)
            self._daemon_mounts.add(new_name)
        if old_name in self._saved_mount_paths:
            self._saved_mount_paths[new_name] = self._saved_mount_paths.pop(old_name)
            gazan_config.save_mount_paths(self._saved_mount_paths)
        self._on_status_message(f"Renamed {old_name} to {new_name}")
        self.refresh()
        return False

    # ── delete ────────────────────────────────────────────────────────────────

    def _confirm_delete(self, remote: dict) -> None:
        name = remote["name"]
        alert = Adw.AlertDialog(
            heading=f"Delete “{name}”?",
            body="This removes the connection from Gazan and rclone. It does not delete any files.",
        )
        alert.add_response("cancel", "Cancel")
        alert.add_response("delete", "Delete")
        alert.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_default_response("cancel")
        alert.set_close_response("cancel")
        alert.connect("response", self._on_delete_response, remote)
        alert.present(self.get_root())

    def _on_delete_response(self, _alert: Adw.AlertDialog, response: str, remote: dict) -> None:
        if response != "delete":
            return
        name = remote["name"]
        self._on_status_message(f"Deleting {name}…")
        had_unit = name in self._systemd_mounts
        had_daemon_mount = name in self._daemon_mounts
        mount_dir = self._mount_dirs.get(name, "")

        def worker() -> None:
            try:
                if had_unit:
                    if gazan_systemd.is_enabled(name):
                        gazan_systemd.disable(name)
                    gazan_systemd.stop(name)
                    gazan_systemd.remove_unit(name)
                    gazan_systemd.daemon_reload()
                elif had_daemon_mount and mount_dir:
                    rclone.unmount_remote(mount_dir, None)
                    gazan_autostart.remove_entry(name)
                rclone.delete_remote(name)
                error: str | None = None
            except Exception as e:
                error = str(e)
            GLib.idle_add(self._on_delete_done, name, error)

        threading.Thread(target=worker, daemon=True).start()

    def _on_delete_done(self, name: str, error: str | None) -> bool:
        if error is not None:
            self._on_status_message(f"Delete failed: {error}")
            return False
        self._systemd_mounts.discard(name)
        self._daemon_mounts.discard(name)
        self._saved_mount_paths.pop(name, None)
        gazan_config.save_mount_paths(self._saved_mount_paths)
        self._on_status_message(f"Deleted {name}")
        self.refresh()
        return False

    # ── cleanup ───────────────────────────────────────────────────────────────

    def cleanup(self) -> None:
        if self._usage_refresh_source is not None:
            GLib.source_remove(self._usage_refresh_source)
            self._usage_refresh_source = None
        self._transfer_panel.terminate()
        for name, proc in self._mount_procs.items():
            if name not in self._systemd_mounts and name not in self._daemon_mounts:
                if proc is not None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
        self._mount_procs.clear()
