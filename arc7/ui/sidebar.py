"""Thanh bên trái dạng thẻ kính nổi đồng bộ với Luciole Finder."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Callable

from gi.repository import Gio, GLib, Gtk

from arc7.core.formatting import format_size, is_archive_path

RECENT_FILE = Path.home() / ".config" / "arc7" / "recent.json"
MAX_RECENT = 10


def load_recent_archives() -> list[str]:
    try:
        if RECENT_FILE.is_file():
            data = json.loads(RECENT_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(p) for p in data if isinstance(p, str) and os.path.isfile(p)][:MAX_RECENT]
    except (OSError, ValueError):
        pass
    return []


def save_recent_archive(path: str) -> list[str]:
    abs_path = os.path.abspath(path)
    items = [p for p in load_recent_archives() if p != abs_path]
    items.insert(0, abs_path)
    items = items[:MAX_RECENT]
    try:
        RECENT_FILE.parent.mkdir(parents=True, exist_ok=True)
        RECENT_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return items


class SidebarView(Gtk.Box):
    """Thanh bên thẻ kính nổi với Địa điểm, Ổ đĩa (kèm thanh dung lượng) và Tệp nén gần đây."""

    def __init__(self, on_navigate: Callable[[str, bool], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("floating-glass-card")
        self.add_css_class("arc7-sidebar")
        self.set_size_request(214, -1)
        self._on_navigate = on_navigate
        self._all_rows: list[Gtk.ListBoxRow] = []
        self._active_path = ""

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.append(scroller)

        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._content.set_margin_top(4)
        self._content.set_margin_bottom(10)
        scroller.set_child(self._content)

        # Địa điểm (Places)
        self._content.append(self._make_section_label("Địa điểm"))
        self._quick_list = self._make_listbox()
        self._content.append(self._quick_list)
        self._populate_quick_access()

        # Ổ đĩa (Drives)
        self._content.append(self._make_section_label("Ổ đĩa"))
        self._drives_list = self._make_listbox()
        self._content.append(self._drives_list)
        self._monitor = Gio.VolumeMonitor.get()
        self._monitor.connect("mount-added", lambda *_: self._populate_drives())
        self._monitor.connect("mount-removed", lambda *_: self._populate_drives())
        self._populate_drives()

        # Tệp nén gần đây
        self._recent_header = self._make_section_label("Tệp nén gần đây")
        self._content.append(self._recent_header)
        self._recent_list = self._make_listbox()
        self._content.append(self._recent_list)
        self.refresh_recent()

    def _make_section_label(self, text: str) -> Gtk.Label:
        lbl = Gtk.Label(label=text, xalign=0.0)
        lbl.add_css_class("arc7-sidebar-header")
        return lbl

    def _make_listbox(self) -> Gtk.ListBox:
        lb = Gtk.ListBox()
        lb.set_selection_mode(Gtk.SelectionMode.NONE)
        lb.add_css_class("arc7-sidebar-list")
        lb.connect("row-activated", self._on_row_activated)
        return lb

    def _make_row(
        self,
        label: str,
        icon_name: str,
        target_path: str,
        *,
        is_archive: bool = False,
        tooltip: str = "",
        usage_fraction: float | None = None,
    ) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.add_css_class("arc7-sidebar-row")
        row.target_path = os.path.abspath(target_path)  # type: ignore[attr-defined]
        row.is_archive = is_archive  # type: ignore[attr-defined]
        if tooltip:
            row.set_tooltip_text(tooltip)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=9)
        icon = Gtk.Image.new_from_icon_name(icon_name)
        icon.set_pixel_size(16)
        lbl = Gtk.Label(label=label, xalign=0.0)
        lbl.set_ellipsize(3)  # Pango.EllipsizeMode.END
        lbl.set_hexpand(True)
        top.append(icon)
        top.append(lbl)
        outer.append(top)

        if usage_fraction is not None:
            bar = Gtk.ProgressBar()
            bar.set_fraction(max(0.0, min(1.0, usage_fraction)))
            bar.add_css_class("drive-usage-bar")
            if usage_fraction >= 0.90:
                bar.add_css_class("usage-warn")
            bar.set_margin_start(25)
            outer.append(bar)

        row.set_child(outer)
        self._all_rows.append(row)
        return row

    def _clear_listbox(self, lb: Gtk.ListBox) -> None:
        while (child := lb.get_first_child()) is not None:
            if child in self._all_rows:
                self._all_rows.remove(child)
            lb.remove(child)

    def _disk_usage_info(self, path: str) -> tuple[float | None, str]:
        try:
            usage = shutil.disk_usage(path)
            if usage.total <= 0:
                return None, path
            frac = usage.used / usage.total
            tip = f"{path} — Còn trống {format_size(usage.free)} / {format_size(usage.total)}"
            return frac, tip
        except OSError:
            return None, path

    def _populate_quick_access(self) -> None:
        home = str(Path.home())
        places: list[tuple[str, str, str | None]] = [
            ("Trang chủ", "user-home-symbolic", home),
            ("Màn hình nền", "user-desktop-symbolic", GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP)),
            ("Tài liệu", "folder-documents-symbolic", GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS)),
            ("Tải xuống", "folder-download-symbolic", GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)),
            ("Nhạc", "folder-music-symbolic", GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_MUSIC)),
            ("Hình ảnh", "folder-pictures-symbolic", GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)),
            ("Video", "folder-videos-symbolic", GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_VIDEOS)),
        ]
        seen: set[str] = set()
        for label, icon, path in places:
            if not path or not os.path.isdir(path) or os.path.abspath(path) in seen:
                continue
            abs_p = os.path.abspath(path)
            seen.add(abs_p)
            self._quick_list.append(self._make_row(label, icon, abs_p, tooltip=abs_p))

    def _populate_drives(self) -> None:
        self._clear_listbox(self._drives_list)
        frac, tip = self._disk_usage_info("/")
        self._drives_list.append(
            self._make_row(
                "Hệ thống tệp",
                "drive-harddisk-system-symbolic",
                "/",
                tooltip=tip,
                usage_fraction=frac,
            )
        )
        seen_mounts = {"/"}
        for mount in self._monitor.get_mounts():
            root = mount.get_root()
            path = root.get_path()
            if not path or path in seen_mounts:
                continue
            seen_mounts.add(path)
            name = mount.get_name() or os.path.basename(path)
            mfrac, mtip = self._disk_usage_info(path)
            self._drives_list.append(
                self._make_row(
                    name,
                    "drive-removable-media-symbolic",
                    path,
                    tooltip=mtip,
                    usage_fraction=mfrac,
                )
            )
        self._apply_active_highlight()

    def refresh_recent(self) -> None:
        self._clear_listbox(self._recent_list)
        recents = load_recent_archives()
        if not recents:
            hint = Gtk.ListBoxRow()
            hint.set_activatable(False)
            hint.set_selectable(False)
            lbl = Gtk.Label(label="Chưa có tệp nén nào", xalign=0.0)
            lbl.add_css_class("dim-label")
            lbl.add_css_class("caption")
            lbl.set_margin_start(14)
            lbl.set_margin_top(4)
            lbl.set_margin_bottom(4)
            hint.set_child(lbl)
            self._recent_list.append(hint)
            return

        for path in recents:
            self._recent_list.append(
                self._make_row(
                    os.path.basename(path),
                    "package-x-generic-symbolic",
                    path,
                    is_archive=is_archive_path(path),
                    tooltip=path,
                )
            )
        self._apply_active_highlight()

    def set_active_path(self, path: str) -> None:
        self._active_path = os.path.abspath(path) if path else ""
        self._apply_active_highlight()

    def _apply_active_highlight(self) -> None:
        for row in self._all_rows:
            target = getattr(row, "target_path", "")
            if self._active_path and target == self._active_path:
                row.add_css_class("sidebar-row-active")
            else:
                row.remove_css_class("sidebar-row-active")

    def _on_row_activated(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        target = getattr(row, "target_path", None)
        is_arc = getattr(row, "is_archive", False)
        if target:
            self._on_navigate(target, is_arc)
