"""Bảng Xem trước dạng thẻ kính nổi bên phải — hỗ trợ xem trước trực tiếp ảnh & văn bản bên trong archive."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Callable, Optional

from gi.repository import Gdk, Gio, GLib, Gtk

from arc7.core.formatting import format_size, is_image_previewable, is_text_previewable
from arc7.core.models import ArchiveInfo, FileItem
from arc7.core.sevenz_engine import extract_single_member

_MAX_IMAGE_PREVIEW_BYTES = 10 * 1024 * 1024
_MAX_TEXT_PREVIEW_BYTES = 512 * 1024
_MAX_TEXT_CHARS = 4000


class PreviewPanel(Gtk.Box):
    """Thẻ kính bên phải xem trước ảnh/text trực tiếp từ bên trong tệp nén (không cần giải nén cả gói)."""

    def __init__(
        self,
        *,
        on_close: Callable[[], None],
        on_primary_action: Callable[[], None],
        on_secondary_action: Callable[[], None],
        on_show_properties: Callable[[], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("floating-glass-card")
        self.add_css_class("preview-card")
        self.set_size_request(276, -1)

        self._on_primary_action = on_primary_action
        self._on_secondary_action = on_secondary_action
        self._on_show_properties = on_show_properties

        self._archive_path: Optional[str] = None
        self._password: str = ""
        self._temp_dir: Optional[str] = None
        self._preview_gen = 0
        self._cache: dict[tuple[str, str], str] = {}

        # Header
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        eye = Gtk.Image.new_from_icon_name("view-reveal-symbolic")
        eye.set_pixel_size(15)
        eye.add_css_class("accent")
        title = Gtk.Label(label="Xem trước", xalign=0.0)
        title.add_css_class("heading")
        title.set_hexpand(True)
        close_btn = Gtk.Button.new_from_icon_name("window-close-symbolic")
        close_btn.add_css_class("flat")
        close_btn.add_css_class("circular")
        close_btn.set_tooltip_text("Ẩn bảng Xem trước (F4 / Space)")
        close_btn.connect("clicked", lambda *_: on_close())
        header.append(eye)
        header.append(title)
        header.append(close_btn)
        self.append(header)

        # Scrollable content area
        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.append(scroller)

        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        scroller.set_child(self._body)

        # Footer action pills
        self._footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._footer.set_homogeneous(True)
        self._footer.set_margin_top(4)

        self._primary_btn = Gtk.Button(label="Xem nhanh")
        self._primary_btn.add_css_class("preview-action-pill")
        self._primary_btn.connect("clicked", lambda *_: self._on_primary_action())

        self._secondary_btn = Gtk.Button(label="Giải nén...")
        self._secondary_btn.add_css_class("preview-action-pill")
        self._secondary_btn.connect("clicked", lambda *_: self._on_secondary_action())

        self._footer.append(self._primary_btn)
        self._footer.append(self._secondary_btn)
        self.append(self._footer)

        self.update(selected_items=[], archive_info=None, in_archive=False)

    def set_archive_context(
        self,
        archive_path: Optional[str],
        password: str,
        temp_dir: str,
    ) -> None:
        self._archive_path = archive_path
        self._password = password
        self._temp_dir = temp_dir

    def _clear_body(self) -> None:
        while (child := self._body.get_first_child()) is not None:
            self._body.remove(child)

    def _add_meta_row(self, key: str, value: str) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.add_css_class("preview-meta-row")
        k_lbl = Gtk.Label(label=key, xalign=0.0)
        k_lbl.add_css_class("preview-meta-key")
        v_lbl = Gtk.Label(label=value, xalign=1.0)
        v_lbl.set_hexpand(True)
        v_lbl.set_ellipsize(2)
        v_lbl.set_selectable(True)
        row.append(k_lbl)
        row.append(v_lbl)
        self._body.append(row)

    def _make_badge_flow(self, badges: list[tuple[str, str]]) -> Gtk.FlowBox:
        fb = Gtk.FlowBox()
        fb.set_selection_mode(Gtk.SelectionMode.NONE)
        fb.set_max_children_per_line(4)
        fb.set_column_spacing(5)
        fb.set_row_spacing(5)
        fb.set_halign(Gtk.Align.CENTER)
        for text, css in badges:
            lbl = Gtk.Label(label=text)
            lbl.add_css_class("badge-pill")
            if css:
                lbl.add_css_class(css)
            fb.append(lbl)
        return fb

    def _build_image_widget(self, file_path: str) -> Optional[Gtk.Widget]:
        try:
            tex = Gdk.Texture.new_from_filename(file_path)
        except GLib.Error:
            return None
        pic = Gtk.Picture.new_for_paintable(tex)
        pic.set_can_shrink(True)
        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        pic.set_size_request(-1, 160)
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        frame.add_css_class("preview-thumb-frame")
        frame.set_overflow(Gtk.Overflow.HIDDEN)
        frame.set_halign(Gtk.Align.FILL)
        frame.append(pic)
        return frame

    def _build_text_widget(self, file_path: str) -> Optional[Gtk.Widget]:
        try:
            raw = Path(file_path).read_bytes()
        except OSError:
            return None
        text = raw[: _MAX_TEXT_CHARS * 4].decode("utf-8", errors="replace")
        truncated = len(text) > _MAX_TEXT_CHARS or len(raw) > _MAX_TEXT_CHARS * 4
        if len(text) > _MAX_TEXT_CHARS:
            text = text[:_MAX_TEXT_CHARS]
        if truncated:
            text += "\n…"
        tv = Gtk.TextView()
        tv.set_editable(False)
        tv.set_cursor_visible(False)
        tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        tv.add_css_class("preview-code-box")
        tv.get_buffer().set_text(text)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_max_content_height(190)
        scroll.set_min_content_height(100)
        scroll.set_propagate_natural_height(True)
        scroll.set_child(tv)
        scroll.add_css_class("preview-thumb-frame")
        scroll.set_overflow(Gtk.Overflow.HIDDEN)
        return scroll

    def _append_archive_summary(self, archive_info: ArchiveInfo) -> None:
        badges: list[tuple[str, str]] = []
        if archive_info.archive_type:
            badges.append((archive_info.archive_type.upper(), "badge-accent"))
        if archive_info.method:
            badges.append((archive_info.method.split()[0], ""))
        if archive_info.solid:
            badges.append(("Solid", "badge-solid"))
        if archive_info.volumes > 1:
            badges.append((f"{archive_info.volumes} phần", "badge-accent"))
        if archive_info.encrypted_headers:
            badges.append(("🔒 Mã hóa", "badge-locked"))
        if badges:
            self._body.append(self._make_badge_flow(badges))

        if archive_info.physical_size > 0:
            self._add_meta_row("Kích thước gói", format_size(archive_info.physical_size))
        if archive_info.headers_size > 0:
            self._add_meta_row("Header", format_size(archive_info.headers_size))
        if archive_info.blocks > 0:
            self._add_meta_row("Số khối", str(archive_info.blocks))

    def _schedule_in_archive_preview(self, slot: Gtk.Box, item: FileItem, gen: int) -> None:
        if not self._archive_path or not self._temp_dir or item.is_dir:
            return
        want_img = is_image_previewable(item.name) and item.size <= _MAX_IMAGE_PREVIEW_BYTES
        want_txt = (not want_img) and is_text_previewable(item.name) and item.size <= _MAX_TEXT_PREVIEW_BYTES
        if not want_img and not want_txt:
            return

        key = (os.path.abspath(self._archive_path), item.internal_path)
        cached = self._cache.get(key)
        if cached and os.path.isfile(cached):
            widget = self._build_image_widget(cached) if want_img else self._build_text_widget(cached)
            if widget is not None:
                self._replace_slot(slot, widget)
            return

        # Show compact loading spinner while extracting member to temp cache
        spin_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        spin_row.set_halign(Gtk.Align.CENTER)
        sp = Gtk.Spinner()
        sp.start()
        lbl = Gtk.Label(label="Đang nạp bản xem trước...")
        lbl.add_css_class("caption")
        lbl.add_css_class("dim-label")
        spin_row.append(sp)
        spin_row.append(lbl)
        slot.append(spin_row)

        arc_path = self._archive_path
        pw = self._password
        dest_dir = os.path.join(self._temp_dir, "inline_preview")
        member = item.internal_path

        def worker() -> None:
            try:
                extracted = extract_single_member(arc_path, member, dest_dir, password=pw)
            except Exception:
                GLib.idle_add(self._on_preview_failed, slot, spin_row, gen)
                return
            self._cache[key] = extracted
            GLib.idle_add(self._on_preview_ready, slot, spin_row, extracted, want_img, gen)

        threading.Thread(target=worker, daemon=True).start()

    def _replace_slot(self, slot: Gtk.Box, new_widget: Gtk.Widget) -> None:
        while (child := slot.get_first_child()) is not None:
            slot.remove(child)
        slot.append(new_widget)

    def _on_preview_failed(self, slot: Gtk.Box, spin_row: Gtk.Widget, gen: int) -> bool:
        if gen != self._preview_gen:
            return GLib.SOURCE_REMOVE
        if spin_row.get_parent() is slot:
            slot.remove(spin_row)
        return GLib.SOURCE_REMOVE

    def _on_preview_ready(
        self,
        slot: Gtk.Box,
        spin_row: Gtk.Widget,
        file_path: str,
        want_img: bool,
        gen: int,
    ) -> bool:
        if gen != self._preview_gen:
            return GLib.SOURCE_REMOVE
        widget = self._build_image_widget(file_path) if want_img else self._build_text_widget(file_path)
        if widget is not None:
            self._replace_slot(slot, widget)
        elif spin_row.get_parent() is slot:
            slot.remove(spin_row)
        return GLib.SOURCE_REMOVE

    def update(
        self,
        *,
        selected_items: list[FileItem],
        archive_info: Optional[ArchiveInfo],
        in_archive: bool,
    ) -> None:
        self._preview_gen += 1
        gen = self._preview_gen
        self._clear_body()

        if not selected_items:
            if in_archive and archive_info is not None:
                icon = Gtk.Image.new_from_gicon(Gio.ThemedIcon.new("package-x-generic"))
                icon.set_pixel_size(64)
                icon.set_halign(Gtk.Align.CENTER)
                icon.set_margin_top(10)
                self._body.append(icon)

                name_lbl = Gtk.Label(
                    label=os.path.basename(archive_info.path),
                    wrap=True,
                    justify=Gtk.Justification.CENTER,
                )
                name_lbl.add_css_class("heading")
                self._body.append(name_lbl)

                self._append_archive_summary(archive_info)

                hint = Gtk.Label(
                    label="Chọn một tệp ảnh hoặc văn bản để xem trước trực tiếp (phím Space)",
                    wrap=True,
                    justify=Gtk.Justification.CENTER,
                )
                hint.add_css_class("caption")
                hint.add_css_class("dim-label")
                hint.set_margin_top(4)
                self._body.append(hint)

                props_btn = Gtk.Button(label="Xem thuộc tính gốc")
                props_btn.add_css_class("flat")
                props_btn.add_css_class("caption")
                props_btn.connect("clicked", lambda *_: self._on_show_properties())
                self._body.append(props_btn)

                self._primary_btn.set_label("Kiểm tra")
                self._secondary_btn.set_label("Giải nén")
                self._primary_btn.set_sensitive(True)
                self._secondary_btn.set_sensitive(True)
                self._footer.set_visible(True)
            else:
                hint = Gtk.Label(label="Chọn một mục để xem trước", xalign=0.0, wrap=True)
                hint.add_css_class("dim-label")
                self._body.append(hint)
                self._footer.set_visible(False)
            return

        if len(selected_items) > 1:
            total_size = sum(i.size for i in selected_items if i.size > 0)
            icon = Gtk.Image.new_from_icon_name("edit-select-all-symbolic")
            icon.set_pixel_size(56)
            icon.set_halign(Gtk.Align.CENTER)
            icon.add_css_class("dim-label")
            icon.set_margin_top(14)
            self._body.append(icon)

            title = Gtk.Label(label=f"Đã chọn {len(selected_items)} mục", justify=Gtk.Justification.CENTER)
            title.add_css_class("heading")
            self._body.append(title)
            if total_size > 0:
                self._add_meta_row("Tổng dung lượng", format_size(total_size))

            self._primary_btn.set_label("Mở" if not in_archive else "Xem nhanh")
            self._secondary_btn.set_label("Giải nén mục chọn" if in_archive else "Nén...")
            self._primary_btn.set_sensitive(False)
            self._secondary_btn.set_sensitive(True)
            self._footer.set_visible(True)
            return

        # Single item selected
        item = selected_items[0]
        preview_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        preview_slot.set_margin_top(6)

        icon = Gtk.Image()
        if item.gicon is not None:
            icon.set_from_gicon(item.gicon)
        else:
            icon.set_from_icon_name(item.icon_name)
        icon.set_pixel_size(64)
        icon.set_halign(Gtk.Align.CENTER)
        preview_slot.append(icon)
        self._body.append(preview_slot)

        name_lbl = Gtk.Label(label=item.name, wrap=True, justify=Gtk.Justification.CENTER)
        name_lbl.add_css_class("heading")
        self._body.append(name_lbl)

        badges: list[tuple[str, str]] = []
        if item.type_display:
            badges.append((item.type_display, "badge-accent" if item.is_archive else ""))
        if item.ratio_display and item.ratio_display.startswith("-"):
            badges.append((item.ratio_display, "badge-solid"))
        if item.encrypted:
            badges.append(("🔒 Mã hóa", "badge-locked"))
        if badges:
            self._body.append(self._make_badge_flow(badges))

        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        sep.set_margin_top(4)
        self._body.append(sep)

        if item.size_display:
            self._add_meta_row("Kích thước", item.size_display)
        if in_archive and item.packed_display and item.packed_display != "—":
            self._add_meta_row("Sau nén", item.packed_display)
        if item.modified and item.modified != "—":
            self._add_meta_row("Ngày sửa", item.modified)
        if item.method:
            self._add_meta_row("Thuật toán", item.method)
        if item.crc:
            self._add_meta_row("CRC32", item.crc)

        props_btn = Gtk.Button(label="Chi tiết thuộc tính")
        props_btn.add_css_class("flat")
        props_btn.add_css_class("caption")
        props_btn.set_margin_top(4)
        props_btn.connect("clicked", lambda *_: self._on_show_properties())
        self._body.append(props_btn)

        if in_archive:
            if item.is_dir:
                self._primary_btn.set_label("Mở thư mục")
            elif item.is_archive:
                self._primary_btn.set_label("Mở gói lồng")
            else:
                self._primary_btn.set_label("Mở ngoài")
            self._secondary_btn.set_label("Giải nén...")
            self._primary_btn.set_sensitive(True)
            self._secondary_btn.set_sensitive(True)
            self._schedule_in_archive_preview(preview_slot, item, gen)
        else:
            self._primary_btn.set_label("Mở")
            self._secondary_btn.set_label("Nén...")
            self._primary_btn.set_sensitive(True)
            self._secondary_btn.set_sensitive(True)
        self._footer.set_visible(True)
