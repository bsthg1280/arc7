"""Hộp thoại giải nén tệp nén."""

from __future__ import annotations

import os
from typing import Callable, Optional

from gi.repository import Adw, Gio, GLib, Gtk

from arc7.core.formatting import get_archive_stem, is_single_zst_path, is_tar_zst_path
from arc7.core.models import ExtractOptions

OVERWRITE_MODES = [
    ("rename_extract", "Tự đổi tên tệp giải nén (-aou)"),
    ("overwrite", "Ghi đè tất cả (-aoa)"),
    ("skip", "Bỏ qua tệp đã có (-aos)"),
    ("rename_existing", "Tự đổi tên tệp cũ (-aot)"),
]


class ExtractDialog(Adw.Dialog):
    """Hộp thoại chọn thư mục đích và tùy chọn giải nén."""

    def __init__(
        self,
        archive_path: str,
        default_dest: str,
        on_start: Callable[[ExtractOptions], None],
        *,
        members: Optional[list[str]] = None,
        initial_password: str = "",
    ) -> None:
        super().__init__()
        self.set_title("Giải nén tệp")
        self.set_content_width(480)

        self._archive_path = archive_path
        self._dest_dir = os.path.abspath(default_dest)
        self._members = members
        self._on_start = on_start

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        cancel_btn = Gtk.Button(label="Hủy")
        cancel_btn.connect("clicked", lambda *_: self.close())
        ok_btn = Gtk.Button(label="Giải nén")
        ok_btn.add_css_class("suggested-action")
        ok_btn.connect("clicked", lambda *_: self._submit())
        header.pack_start(cancel_btn)
        header.pack_end(ok_btn)
        toolbar.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        content.set_margin_start(16)
        content.set_margin_end(16)
        content.set_margin_top(12)
        content.set_margin_bottom(18)

        arc_name = os.path.basename(archive_path)
        if members:
            desc_txt = f"Giải nén {len(members)} mục đã chọn từ {arc_name}"
        else:
            desc_txt = f"Giải nén toàn bộ {arc_name}"
        desc_lbl = Gtk.Label(label=desc_txt, xalign=0.0, wrap=True)
        desc_lbl.add_css_class("dim-label")
        content.append(desc_lbl)

        dest_group = Adw.PreferencesGroup(title="Vị trí đích")
        self._dir_row = Adw.ActionRow(title="Thư mục giải nén", subtitle=self._dest_dir)
        pick_btn = Gtk.Button(label="Chọn...")
        pick_btn.set_valign(Gtk.Align.CENTER)
        pick_btn.connect("clicked", lambda *_: self._choose_folder())
        self._dir_row.add_suffix(pick_btn)
        dest_group.add(self._dir_row)

        stem = get_archive_stem(archive_path)
        self._subfolder_row = Adw.SwitchRow(
            title=f"Tạo thư mục con \"{stem}/\"",
            subtitle="Tránh làm lộn xộn thư mục đích",
            active=True,
        )
        dest_group.add(self._subfolder_row)
        content.append(dest_group)

        opt_group = Adw.PreferencesGroup(title="Tùy chọn")
        self._overwrite_row = Adw.ComboRow(title="Khi trùng tệp")
        self._overwrite_row.set_model(Gtk.StringList.new([lbl for _, lbl in OVERWRITE_MODES]))
        self._overwrite_row.set_selected(0)
        opt_group.add(self._overwrite_row)

        self._full_paths_row = Adw.SwitchRow(
            title="Giữ nguyên cấu trúc thư mục",
            active=True,
        )
        if is_tar_zst_path(archive_path) or is_single_zst_path(archive_path):
            self._full_paths_row.set_sensitive(False)
        opt_group.add(self._full_paths_row)

        self._pw_row = Adw.PasswordEntryRow(title="Mật khẩu (nếu có)")
        if initial_password:
            self._pw_row.set_text(initial_password)
        if is_tar_zst_path(archive_path) or is_single_zst_path(archive_path):
            self._pw_row.set_sensitive(False)
        opt_group.add(self._pw_row)
        content.append(opt_group)

        toolbar.set_content(content)
        self.set_child(toolbar)

    def _choose_folder(self) -> None:
        dialog = Gtk.FileDialog(title="Chọn thư mục giải nén")
        if os.path.isdir(self._dest_dir):
            dialog.set_initial_folder(Gio.File.new_for_path(self._dest_dir))
        parent = self.get_root()
        dialog.select_folder(parent if isinstance(parent, Gtk.Window) else None, None, self._on_folder_chosen)

    def _on_folder_chosen(self, dialog: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
        try:
            folder = dialog.select_folder_finish(res)
        except GLib.Error:
            return
        path = folder.get_path()
        if path:
            self._dest_dir = path
            self._dir_row.set_subtitle(path)

    def _submit(self) -> None:
        mode = OVERWRITE_MODES[self._overwrite_row.get_selected()][0]
        opts = ExtractOptions(
            archive_path=self._archive_path,
            dest_dir=self._dest_dir,
            members=self._members,
            overwrite_mode=mode,
            password=self._pw_row.get_text(),
            create_subfolder=self._subfolder_row.get_active(),
            full_paths=self._full_paths_row.get_active(),
        )
        self.close()
        self._on_start(opts)
