"""Hộp thoại nhập mật khẩu cho tệp nén mã hóa."""

from __future__ import annotations

import os
from typing import Callable

from gi.repository import Adw, Gtk


class PasswordDialog(Adw.Dialog):
    """Hộp thoại yêu cầu nhập mật khẩu mở/giải nén tệp nén mã hóa."""

    def __init__(
        self,
        archive_path: str,
        on_submit: Callable[[str], None],
        *,
        error_message: str = "",
    ) -> None:
        super().__init__()
        self.set_title("Tệp nén có mật khẩu")
        self.set_content_width(420)
        self._on_submit = on_submit

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        cancel_btn = Gtk.Button(label="Hủy")
        cancel_btn.connect("clicked", lambda *_: self.close())
        ok_btn = Gtk.Button(label="Mở khóa")
        ok_btn.add_css_class("suggested-action")
        ok_btn.connect("clicked", lambda *_: self._confirm())
        header.pack_start(cancel_btn)
        header.pack_end(ok_btn)
        toolbar.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        content.set_margin_start(18)
        content.set_margin_end(18)
        content.set_margin_top(14)
        content.set_margin_bottom(18)

        desc = Gtk.Label(
            label=f"Nhập mật khẩu để truy cập:\n{os.path.basename(archive_path)}",
            xalign=0.0,
            wrap=True,
        )
        content.append(desc)

        if error_message:
            err_lbl = Gtk.Label(label=error_message, xalign=0.0, wrap=True)
            err_lbl.add_css_class("error")
            content.append(err_lbl)

        group = Adw.PreferencesGroup()
        self._pw_row = Adw.PasswordEntryRow(title="Mật khẩu")
        self._pw_row.connect("entry-activated", lambda *_: self._confirm())
        group.add(self._pw_row)
        content.append(group)

        toolbar.set_content(content)
        self.set_child(toolbar)

    def _confirm(self) -> None:
        pw = self._pw_row.get_text()
        self.close()
        self._on_submit(pw)
