"""Thanh thông tin kỹ thuật & trạng thái ở đáy cửa sổ (Inspector Bar)."""

from __future__ import annotations

from typing import Callable, Optional

from gi.repository import Gtk

from arc7.core.formatting import format_size
from arc7.core.models import ArchiveInfo, FileItem


class InspectorBar(Gtk.Box):
    """Hiển thị tóm tắt số mục, dung lượng chọn và thông số kỹ thuật của tệp nén."""

    def __init__(self, on_show_properties: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.add_css_class("inspector-bar")

        self._summary_lbl = Gtk.Label(label="0 mục", xalign=0.0)
        self._summary_lbl.set_ellipsize(3)
        self.append(self._summary_lbl)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        self.append(spacer)

        self._badges_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.append(self._badges_box)

        self._props_btn = Gtk.Button.new_from_icon_name("dialog-information-symbolic")
        self._props_btn.add_css_class("flat")
        self._props_btn.add_css_class("circular")
        self._props_btn.set_tooltip_text("Xem thông tin chi tiết")
        self._props_btn.connect("clicked", lambda *_: on_show_properties())
        self.append(self._props_btn)

    def _clear_badges(self) -> None:
        while (child := self._badges_box.get_first_child()) is not None:
            self._badges_box.remove(child)

    def _add_badge(self, text: str, css_class: str = "") -> None:
        lbl = Gtk.Label(label=text)
        lbl.add_css_class("badge-pill")
        if css_class:
            lbl.add_css_class(css_class)
        self._badges_box.append(lbl)

    def update(
        self,
        *,
        total_items: int,
        selected_items: list[FileItem],
        archive_info: Optional[ArchiveInfo],
    ) -> None:
        if selected_items:
            sel_count = len(selected_items)
            sel_size = sum(i.size for i in selected_items if i.size > 0)
            if sel_size > 0:
                self._summary_lbl.set_text(
                    f"{total_items} mục  •  Đã chọn {sel_count} mục ({format_size(sel_size)})"
                )
            else:
                self._summary_lbl.set_text(f"{total_items} mục  •  Đã chọn {sel_count} mục")
        else:
            self._summary_lbl.set_text(f"{total_items} mục")

        self._clear_badges()
        if archive_info is None:
            return

        if archive_info.archive_type:
            self._add_badge(archive_info.archive_type.upper(), "badge-accent")
        if archive_info.method:
            short_method = archive_info.method.split()[0]
            self._add_badge(short_method)
        if archive_info.solid:
            self._add_badge("Solid", "badge-solid")
        if archive_info.blocks > 0:
            self._add_badge(f"{archive_info.blocks} khối")
        if archive_info.volumes > 1:
            self._add_badge(f"{archive_info.volumes} phần", "badge-accent")
        if archive_info.encrypted_headers:
            self._add_badge("🔒 Mã hóa", "badge-locked")
        if archive_info.physical_size > 0:
            self._add_badge(format_size(archive_info.physical_size))
