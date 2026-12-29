"""Thanh bên trái của chế độ Archiver: Tóm tắt gói nén & Cây thư mục bên trong archive."""

from __future__ import annotations

from typing import Callable, Optional

from gi.repository import Gio, Gtk

from arc7.core.formatting import format_ratio, format_size, is_writable_archive
from arc7.core.models import ArchiveInfo
from arc7.core.vfs import ArchiveTree


class ArchiveSidebar(Gtk.Box):
    """Thẻ kính bên trái hiển thị thống kê tỷ lệ nén và cây thư mục bên trong gói nén."""

    def __init__(self, on_select_dir: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("floating-glass-card")
        self.add_css_class("arc7-sidebar")
        self.set_size_request(246, -1)

        self._on_select_dir = on_select_dir
        self._rows: list[Gtk.ListBoxRow] = []
        self._active_dir = ""
        self._suppress_activate = False

        # Top Stats Card
        self._stats_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        self._stats_box.add_css_class("archive-stats-card")
        self.append(self._stats_box)

        # Tree header
        hdr = Gtk.Label(label="Cấu trúc gói nén", xalign=0.0)
        hdr.add_css_class("arc7-sidebar-header")
        self.append(hdr)

        # Tree list
        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.append(scroller)

        self._tree_list = Gtk.ListBox()
        self._tree_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._tree_list.add_css_class("arc7-sidebar-list")
        self._tree_list.connect("row-activated", self._on_row_activated)
        scroller.set_child(self._tree_list)

    def _clear_stats(self) -> None:
        while (child := self._stats_box.get_first_child()) is not None:
            self._stats_box.remove(child)

    def _clear_tree(self) -> None:
        self._rows.clear()
        while (child := self._tree_list.get_first_child()) is not None:
            self._tree_list.remove(child)

    def update(
        self,
        *,
        archive_path: str,
        info: Optional[ArchiveInfo],
        tree: ArchiveTree,
        active_dir: str,
        is_nested: bool = False,
    ) -> None:
        self._clear_stats()
        self._clear_tree()
        self._active_dir = active_dir.strip("/")

        # Badges
        badges_flow = Gtk.FlowBox()
        badges_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        badges_flow.set_max_children_per_line(4)
        badges_flow.set_column_spacing(4)
        badges_flow.set_row_spacing(4)

        def add_badge(text: str, css: str = "") -> None:
            lbl = Gtk.Label(label=text)
            lbl.add_css_class("badge-pill")
            if css:
                lbl.add_css_class(css)
            badges_flow.append(lbl)

        if info and info.archive_type:
            add_badge(info.archive_type.upper(), "badge-accent")
        if info and info.method:
            add_badge(info.method.split()[0])
        if info and info.solid:
            add_badge("Solid", "badge-solid")
        if info and info.volumes > 1:
            add_badge(f"{info.volumes} phần", "badge-accent")
        if info and info.encrypted_headers:
            add_badge("🔒 Mã hóa", "badge-locked")
        if is_nested:
            add_badge("Gói lồng", "badge-accent")
        else:
            writable = is_writable_archive(archive_path)
            add_badge("Sửa được" if writable else "Chỉ đọc", "badge-solid" if writable else "badge-locked")
        self._stats_box.append(badges_flow)

        # Compression ratio visual bar
        raw_total = tree.total_uncompressed_size
        packed_total = info.physical_size if (info and info.physical_size > 0) else tree.total_packed_size
        if raw_total > 0 and packed_total > 0:
            ratio = min(1.0, packed_total / raw_total)
            ratio_bar = Gtk.ProgressBar()
            ratio_bar.set_fraction(ratio)
            ratio_bar.add_css_class("ratio-progress-bar")
            if packed_total > raw_total:
                ratio_bar.add_css_class("usage-warn")
            self._stats_box.append(ratio_bar)

            size_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            s_lbl = Gtk.Label(
                label=f"{format_size(raw_total)} → {format_size(packed_total)}",
                xalign=0.0,
            )
            s_lbl.add_css_class("caption")
            s_lbl.add_css_class("cell-mono")
            s_lbl.set_hexpand(True)
            s_lbl.set_ellipsize(3)
            pct_str = format_ratio(raw_total, packed_total)
            pct_lbl = Gtk.Label(label=pct_str)
            pct_lbl.add_css_class("ratio-pill")
            if pct_str.startswith("+"):
                pct_lbl.add_css_class("ratio-pill-warn")
            size_line.append(s_lbl)
            size_line.append(pct_lbl)
            self._stats_box.append(size_line)

        counts_lbl = Gtk.Label(
            label=f"{tree.total_files} tệp  •  {tree.total_dirs} thư mục",
            xalign=0.0,
        )
        counts_lbl.add_css_class("caption")
        counts_lbl.add_css_class("dim-label")
        self._stats_box.append(counts_lbl)

        # Build folder tree rows
        dir_counts = tree.dir_file_counts()
        self._add_tree_row("Gốc gói nén", "", 0, dir_counts.get("", 0), is_root=True)
        for d in tree.all_directories():
            depth = d.path.count("/") + 1
            self._add_tree_row(d.name, d.path, depth, dir_counts.get(d.path, 0), is_root=False)

        self._apply_highlight()

    def _add_tree_row(
        self,
        label: str,
        inner_dir: str,
        depth: int,
        child_count: int,
        *,
        is_root: bool,
    ) -> None:
        row = Gtk.ListBoxRow()
        row.add_css_class("arc7-sidebar-row")
        row.inner_dir = inner_dir  # type: ignore[attr-defined]
        row.set_tooltip_text(inner_dir or "Gốc gói nén")

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        box.set_margin_start(min(depth * 13, 65))
        if is_root:
            icon = Gtk.Image.new_from_gicon(Gio.ThemedIcon.new("package-x-generic"))
        else:
            icon = Gtk.Image.new_from_gicon(Gio.ThemedIcon.new("folder"))
        icon.set_pixel_size(16)
        lbl = Gtk.Label(label=label, xalign=0.0)
        lbl.set_ellipsize(3)
        lbl.set_hexpand(True)
        cnt = Gtk.Label(label=str(child_count))
        cnt.add_css_class("caption")
        cnt.add_css_class("dim-label")
        cnt.add_css_class("cell-mono")
        box.append(icon)
        box.append(lbl)
        box.append(cnt)
        row.set_child(box)
        self._tree_list.append(row)
        self._rows.append(row)

    def set_active_dir(self, inner_dir: str) -> None:
        self._active_dir = inner_dir.strip("/")
        self._apply_highlight()

    def _apply_highlight(self) -> None:
        for row in self._rows:
            d = getattr(row, "inner_dir", "")
            if d == self._active_dir:
                row.add_css_class("sidebar-row-active")
            else:
                row.remove_css_class("sidebar-row-active")

    def _on_row_activated(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        if self._suppress_activate:
            return
        inner = getattr(row, "inner_dir", "")
        self._on_select_dir(inner)
