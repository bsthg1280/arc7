"""Hộp thoại nén tệp với Preset nhanh 1 chạm và đầy đủ tùy chọn nâng cao 7-Zip."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from gi.repository import Adw, Gio, GLib, Gtk

from arc7.core.formatting import COMPOUND_ARCHIVE_EXTS
from arc7.core.models import CompressOptions

FORMATS = [
    ("7z", "7z — Nén mạnh nhất, hỗ trợ AES-256"),
    ("zip", "zip — Tương thích Windows / macOS"),
    ("rar", "rar — Định dạng RAR (dùng rar CLI nếu đã cài)"),
    ("tar.zst", "tar.zst — Zstandard siêu nhanh (nhiều tệp/thư mục)"),
    ("zst", "zst — Zstandard đơn lẻ (1 tệp duy nhất)"),
    ("tar.xz", "tar.xz — Chuẩn Linux tỷ lệ cao"),
    ("tar.gz", "tar.gz — Chuẩn Linux phổ biến"),
    ("tar.bz2", "tar.bz2 — BZip2"),
    ("tar", "tar — Chỉ gom tệp (không nén)"),
    ("wim", "wim — Windows Imaging"),
]

LEVELS = [
    (0, "0 — Không nén (Store)"),
    (1, "1 — Siêu nhanh (Fastest)"),
    (3, "3 — Nhanh (Fast)"),
    (5, "5 — Cân bằng (Normal)"),
    (7, "7 — Cao (Maximum)"),
    (9, "9 — Siêu nén (Ultra)"),
]

METHODS_7Z = ["Auto", "LZMA2", "LZMA", "PPMd", "BZip2"]
METHODS_ZIP = ["Auto", "Deflate", "Deflate64", "BZip2", "LZMA"]
DICT_SIZES = ["Auto", "4m", "16m", "32m", "64m", "128m", "256m"]
WORD_SIZES = ["Auto", "32", "64", "128", "273"]
SOLID_SIZES = ["Auto", "Non-solid", "64m", "256m", "1g", "4g", "Solid"]


def _strip_known_ext(filename: str) -> str:
    low = filename.lower()
    for ext in (*COMPOUND_ARCHIVE_EXTS, ".7z", ".zip", ".rar", ".zst", ".tar", ".wim"):
        if low.endswith(ext):
            return filename[: -len(ext)]
    return filename


class CompressDialog(Adw.Dialog):
    """Hộp thoại tạo tệp nén mới (Preset nhanh + Tùy chọn nâng cao 7-Zip)."""

    def __init__(
        self,
        sources: list[str],
        default_dir: str,
        on_start: Callable[[CompressOptions], None],
    ) -> None:
        super().__init__()
        self.set_title("Nén tệp")
        self.set_content_width(560)
        self.set_content_height(640)

        self._sources = sources
        self._dest_dir = os.path.abspath(default_dir)
        self._on_start = on_start
        self._updating_preset = False

        if len(sources) == 1:
            base_name = Path(sources[0]).name
            if os.path.isfile(sources[0]):
                base_name = Path(sources[0]).stem or base_name
        else:
            base_name = os.path.basename(self._dest_dir) or "archive"

        self._working_dir = os.path.dirname(os.path.abspath(sources[0])) or "/"

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        cancel_btn = Gtk.Button(label="Hủy")
        cancel_btn.connect("clicked", lambda *_: self.close())
        self._start_btn = Gtk.Button(label="Bắt đầu nén")
        self._start_btn.add_css_class("suggested-action")
        self._start_btn.connect("clicked", lambda *_: self._submit())
        header.pack_start(cancel_btn)
        header.pack_end(self._start_btn)
        toolbar.add_top_bar(header)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(540)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)
        clamp.set_margin_top(12)
        clamp.set_margin_bottom(20)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        clamp.set_child(body)
        scroller.set_child(clamp)
        toolbar.set_content(scroller)
        self.set_child(toolbar)

        # Summary subtitle
        if len(sources) == 1:
            src_summary = f"Nguồn: {os.path.basename(sources[0])}"
        else:
            src_summary = f"Nguồn: {len(sources)} mục đã chọn"
        summary_lbl = Gtk.Label(label=src_summary, xalign=0.0)
        summary_lbl.add_css_class("dim-label")
        body.append(summary_lbl)

        # Quick presets
        preset_group = Adw.PreferencesGroup(title="Cấu hình nhanh (Preset)")
        preset_flow = Gtk.FlowBox()
        preset_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        preset_flow.set_max_children_per_line(3)
        preset_flow.set_column_spacing(6)
        preset_flow.set_row_spacing(6)

        self._preset_btns: dict[str, Gtk.ToggleButton] = {}
        first_btn: Gtk.ToggleButton | None = None
        for key, label in (
            ("store", "Lưu trữ"),
            ("fast", "Nhanh"),
            ("normal", "Cân bằng"),
            ("ultra", "Siêu nén"),
            ("secure", "Bảo mật AES"),
            ("zstd", "Siêu nhanh .tar.zst"),
        ):
            btn = Gtk.ToggleButton(label=label)
            btn.add_css_class("preset-btn")
            if first_btn is not None:
                btn.set_group(first_btn)
            else:
                first_btn = btn
            btn.connect("toggled", self._on_preset_toggled, key)
            self._preset_btns[key] = btn
            preset_flow.append(btn)

        preset_group.add(preset_flow)
        body.append(preset_group)

        # Primary output group
        out_group = Adw.PreferencesGroup(title="Tệp đầu ra")
        self._name_row = Adw.EntryRow(title="Tên tệp nén")
        self._name_row.set_text(f"{base_name}.7z")
        out_group.add(self._name_row)

        self._dir_row = Adw.ActionRow(title="Thư mục lưu", subtitle=self._dest_dir)
        pick_btn = Gtk.Button(label="Chọn...")
        pick_btn.set_valign(Gtk.Align.CENTER)
        pick_btn.connect("clicked", lambda *_: self._choose_folder())
        self._dir_row.add_suffix(pick_btn)
        out_group.add(self._dir_row)

        self._fmt_row = Adw.ComboRow(title="Định dạng")
        self._fmt_row.set_model(Gtk.StringList.new([lbl for _, lbl in FORMATS]))
        self._fmt_row.set_selected(0)
        self._fmt_row.connect("notify::selected", self._on_format_changed)
        out_group.add(self._fmt_row)

        self._level_row = Adw.ComboRow(title="Mức nén")
        self._level_row.set_model(Gtk.StringList.new([lbl for _, lbl in LEVELS]))
        self._level_row.set_selected(3)  # Normal (5)
        out_group.add(self._level_row)

        body.append(out_group)

        # Security group
        self._sec_group = Adw.PreferencesGroup(
            title="Bảo mật &amp; Mã hóa",
            description="Hỗ trợ mã hóa AES-256 cho định dạng 7z và zip.",
        )
        self._pw_row = Adw.PasswordEntryRow(title="Mật khẩu (tùy chọn)")
        self._pw2_row = Adw.PasswordEntryRow(title="Nhập lại mật khẩu")
        self._mhe_row = Adw.SwitchRow(
            title="Mã hóa tên tệp (-mhe=on)",
            subtitle="Ẩn cả danh sách tệp bên trong (chỉ hỗ trợ 7z)",
        )
        self._sec_group.add(self._pw_row)
        self._sec_group.add(self._pw2_row)
        self._sec_group.add(self._mhe_row)
        body.append(self._sec_group)

        # Advanced expander
        adv_group = Adw.PreferencesGroup()
        self._adv_expander = Adw.ExpanderRow(
            title="Tùy chọn nâng cao 7-Zip",
            subtitle="Thuật toán, từ điển, solid block, luồng CPU, chia nhỏ volume, SFX",
        )

        self._method_row = Adw.ComboRow(title="Thuật toán")
        self._method_row.set_model(Gtk.StringList.new(METHODS_7Z))
        self._adv_expander.add_row(self._method_row)

        self._dict_row = Adw.ComboRow(title="Dictionary size")
        self._dict_row.set_model(Gtk.StringList.new(DICT_SIZES))
        self._adv_expander.add_row(self._dict_row)

        self._word_row = Adw.ComboRow(title="Word size")
        self._word_row.set_model(Gtk.StringList.new(WORD_SIZES))
        self._adv_expander.add_row(self._word_row)

        self._solid_row = Adw.ComboRow(title="Solid block size")
        self._solid_row.set_model(Gtk.StringList.new(SOLID_SIZES))
        self._adv_expander.add_row(self._solid_row)

        cpus = os.cpu_count() or 4
        adj = Gtk.Adjustment(value=cpus, lower=1, upper=max(1, cpus), step_increment=1, page_increment=2)
        self._threads_row = Adw.SpinRow(title="Số luồng CPU", adjustment=adj)
        self._adv_expander.add_row(self._threads_row)

        self._split_row = Adw.EntryRow(title="Chia nhỏ volume (vd: 100m, 1g, 4g)")
        self._adv_expander.add_row(self._split_row)

        self._sfx_row = Adw.SwitchRow(
            title="Tạo tệp tự giải nén (SFX)",
            subtitle="Nhúng module 7zCon.sfx (chỉ định dạng 7z)",
        )
        self._adv_expander.add_row(self._sfx_row)

        adv_group.add(self._adv_expander)
        body.append(adv_group)

        self._error_lbl = Gtk.Label(xalign=0.0, wrap=True)
        self._error_lbl.add_css_class("error")
        self._error_lbl.set_visible(False)
        body.append(self._error_lbl)

        # Default preset
        self._preset_btns["normal"].set_active(True)

    def _current_format(self) -> str:
        idx = self._fmt_row.get_selected()
        if 0 <= idx < len(FORMATS):
            return FORMATS[idx][0]
        return "7z"

    def _set_format(self, fmt: str) -> None:
        for idx, (code, _) in enumerate(FORMATS):
            if code == fmt:
                self._fmt_row.set_selected(idx)
                return

    def _set_level(self, level: int) -> None:
        for idx, (val, _) in enumerate(LEVELS):
            if val == level:
                self._level_row.set_selected(idx)
                return

    def _on_format_changed(self, *_args: object) -> None:
        fmt = self._current_format()
        stem = _strip_known_ext(self._name_row.get_text().strip() or "archive")
        self._name_row.set_text(f"{stem}.{fmt}")

        is_7z = fmt == "7z"
        is_zip = fmt == "zip"
        is_rar = fmt == "rar"
        is_single_zst = fmt == "zst"
        is_tar_pipe = fmt.startswith("tar.")

        self._sec_group.set_sensitive(is_7z or is_zip or is_rar)
        self._mhe_row.set_sensitive(is_7z or is_rar)
        self._dict_row.set_sensitive(is_7z)
        self._word_row.set_sensitive(is_7z)
        self._solid_row.set_sensitive(is_7z)
        self._sfx_row.set_sensitive(is_7z)
        self._split_row.set_sensitive(not is_tar_pipe and not is_single_zst)

        if is_7z:
            self._method_row.set_model(Gtk.StringList.new(METHODS_7Z))
            self._method_row.set_sensitive(True)
        elif is_zip:
            self._method_row.set_model(Gtk.StringList.new(METHODS_ZIP))
            self._method_row.set_sensitive(True)
        else:
            self._method_row.set_sensitive(False)

    def _on_preset_toggled(self, btn: Gtk.ToggleButton, key: str) -> None:
        if not btn.get_active() or self._updating_preset:
            return
        self._updating_preset = True
        try:
            if key == "store":
                self._set_format("7z")
                self._set_level(0)
                self._method_row.set_selected(0)
                self._mhe_row.set_active(False)
            elif key == "fast":
                self._set_format("7z")
                self._set_level(3)
                self._method_row.set_selected(1)  # LZMA2
                self._mhe_row.set_active(False)
            elif key == "normal":
                self._set_format("7z")
                self._set_level(5)
                self._method_row.set_selected(1)  # LZMA2
                self._dict_row.set_selected(0)
                self._word_row.set_selected(0)
                self._solid_row.set_selected(0)
            elif key == "ultra":
                self._set_format("7z")
                self._set_level(9)
                self._method_row.set_selected(1)  # LZMA2
                self._dict_row.set_selected(4)  # 64m
                self._word_row.set_selected(2)  # 64
                self._solid_row.set_selected(6)  # Solid
            elif key == "secure":
                self._set_format("7z")
                self._set_level(5)
                self._method_row.set_selected(1)
                self._mhe_row.set_active(True)
            elif key == "zstd":
                self._set_format("tar.zst")
                self._set_level(3)
                self._mhe_row.set_active(False)
        finally:
            self._updating_preset = False

    def _choose_folder(self) -> None:
        dialog = Gtk.FileDialog(title="Chọn thư mục lưu tệp nén")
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
        self._error_lbl.set_visible(False)
        name = self._name_row.get_text().strip()
        if not name:
            self._error_lbl.set_text("Vui lòng nhập tên tệp nén.")
            self._error_lbl.set_visible(True)
            return

        fmt = self._current_format()
        pw = self._pw_row.get_text()
        pw2 = self._pw2_row.get_text()
        if (fmt in ("7z", "zip", "rar")) and (pw or pw2) and pw != pw2:
            self._error_lbl.set_text("Hai mật khẩu nhập vào không khớp nhau.")
            self._error_lbl.set_visible(True)
            return

        level = LEVELS[self._level_row.get_selected()][0]
        method_model = self._method_row.get_model()
        method = method_model.get_string(self._method_row.get_selected()) if method_model and self._method_row.get_sensitive() else ""
        dict_size = DICT_SIZES[self._dict_row.get_selected()] if self._dict_row.get_sensitive() else ""
        word_size = WORD_SIZES[self._word_row.get_selected()] if self._word_row.get_sensitive() else ""
        solid_size = SOLID_SIZES[self._solid_row.get_selected()] if self._solid_row.get_sensitive() else ""

        out_path = os.path.join(self._dest_dir, name)
        opts = CompressOptions(
            sources=list(self._sources),
            output_path=out_path,
            fmt=fmt,
            level=level,
            method=method or "",
            dict_size=dict_size,
            word_size=word_size,
            solid_size=solid_size,
            threads=int(self._threads_row.get_value()),
            split_volume=self._split_row.get_text().strip() if self._split_row.get_sensitive() else "",
            sfx=self._sfx_row.get_active() if self._sfx_row.get_sensitive() else False,
            password=pw if fmt in ("7z", "zip", "rar") else "",
            encrypt_headers=self._mhe_row.get_active() if fmt in ("7z", "rar") else False,
            working_dir=self._working_dir,
        )
        self.close()
        self._on_start(opts)
