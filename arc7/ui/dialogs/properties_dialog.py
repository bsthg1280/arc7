"""Hộp thoại xem thông tin chi tiết của tệp hoặc tệp nén."""

from __future__ import annotations

import os
from typing import Optional

from gi.repository import Adw, Gtk

from arc7.core.formatting import format_size
from arc7.core.models import ArchiveInfo, FileItem


class PropertiesDialog(Adw.Dialog):
    """Hiển thị thông số kỹ thuật đầy đủ của tệp cục bộ hoặc tệp nén đang mở."""

    def __init__(
        self,
        *,
        archive_info: Optional[ArchiveInfo] = None,
        item: Optional[FileItem] = None,
    ) -> None:
        super().__init__()
        self.set_title("Thuộc tính")
        self.set_content_width(480)
        self.set_content_height(460)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(460)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)
        clamp.set_margin_top(12)
        clamp.set_margin_bottom(20)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)

        if item is not None:
            g = Adw.PreferencesGroup(title=item.name)
            rows = [
                ("Loại", item.type_display),
                ("Đường dẫn", item.internal_path or item.full_path),
                ("Kích thước gốc", item.size_display or format_size(item.size)),
            ]
            if item.packed_size >= 0:
                rows.append(("Kích thước sau nén", item.packed_display))
                rows.append(("Tỷ lệ nén", item.ratio_display))
            if item.modified:
                rows.append(("Ngày sửa đổi", item.modified))
            if item.method:
                rows.append(("Thuật toán", item.method))
            if item.crc:
                rows.append(("CRC32", item.crc))
            if item.attributes:
                rows.append(("Thuộc tính", item.attributes))
            rows.append(("Mã hóa", "Có" if item.encrypted else "Không"))
            for title, val in rows:
                r = Adw.ActionRow(title=title, subtitle=str(val))
                r.set_subtitle_selectable(True)
                g.add(r)
            body.append(g)

        if archive_info is not None:
            ag = Adw.PreferencesGroup(
                title=f"Thông tin tệp nén: {os.path.basename(archive_info.path)}",
            )
            summary_rows = [
                ("Định dạng", archive_info.archive_type or "—"),
                ("Kích thước vật lý", format_size(archive_info.physical_size)),
                ("Thuật toán", archive_info.method or "—"),
                ("Solid", "Có (+)" if archive_info.solid else "Không (-)"),
                ("Số khối (Blocks)", str(archive_info.blocks) if archive_info.blocks else "—"),
                ("Số phần (Volumes)", str(archive_info.volumes)),
                ("Mã hóa header", "Có" if archive_info.encrypted_headers else "Không"),
            ]
            for title, val in summary_rows:
                r = Adw.ActionRow(title=title, subtitle=val)
                r.set_subtitle_selectable(True)
                ag.add(r)
            body.append(ag)

            if archive_info.raw_properties:
                rg = Adw.PreferencesGroup(title="Thuộc tính gốc từ 7-Zip")
                for k, v in archive_info.raw_properties.items():
                    if not v:
                        continue
                    r = Adw.ActionRow(title=k, subtitle=v)
                    r.set_subtitle_selectable(True)
                    rg.add(r)
                body.append(rg)

        clamp.set_child(body)
        scroller.set_child(clamp)
        toolbar.set_content(scroller)
        self.set_child(toolbar)
