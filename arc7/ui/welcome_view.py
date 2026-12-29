"""Màn hình khởi đầu chuyên dụng (Welcome Drop Zone) kiểu MacPacker + Keka."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from gi.repository import Gdk, Gio, GLib, Gtk

from arc7.core.formatting import format_size, gicon_for_entry, is_archive_path
from arc7.ui.sidebar import load_recent_archives

APP_LOGO_PATH = Path(__file__).resolve().parents[2] / "assets" / "arc7.png"


class WelcomeView(Gtk.Box):
    """Vùng kéo-thả trung tâm để mở tệp nén hoặc tạo gói nén mới + danh sách gần đây."""

    def __init__(
        self,
        *,
        on_open_archive_dialog: Callable[[], None],
        on_compress_files_dialog: Callable[[], None],
        on_compress_folder_dialog: Callable[[], None],
        on_open_archive: Callable[[str], None],
        on_smart_extract_recent: Callable[[str], None],
        on_drop_paths: Callable[[list[str]], None],
        on_pick_hash: Callable[[], None],
        on_open_benchmark: Callable[[], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_vexpand(True)
        self.set_hexpand(True)

        self._on_open_archive = on_open_archive
        self._on_smart_extract_recent = on_smart_extract_recent
        self._on_drop_paths = on_drop_paths

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.append(scroller)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        outer.set_halign(Gtk.Align.CENTER)
        outer.set_valign(Gtk.Align.CENTER)
        outer.set_margin_start(28)
        outer.set_margin_end(28)
        outer.set_margin_top(24)
        outer.set_margin_bottom(28)
        outer.set_size_request(580, -1)
        scroller.set_child(outer)

        # Central Drop Zone Glass Card
        self._drop_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self._drop_card.add_css_class("floating-glass-card")
        self._drop_card.add_css_class("welcome-drop-card")
        self._drop_card.set_halign(Gtk.Align.FILL)

        if APP_LOGO_PATH.is_file():
            try:
                tex = Gdk.Texture.new_from_filename(str(APP_LOGO_PATH))
                icon = Gtk.Picture.new_for_paintable(tex)
                icon.set_can_shrink(True)
                icon.set_content_fit(Gtk.ContentFit.CONTAIN)
                icon.set_size_request(92, 92)
            except GLib.Error:
                icon = Gtk.Image.new_from_gicon(Gio.ThemedIcon.new("package-x-generic"))
                icon.set_pixel_size(72)
        else:
            icon = Gtk.Image.new_from_gicon(Gio.ThemedIcon.new("package-x-generic"))
            icon.set_pixel_size(72)
        icon.set_halign(Gtk.Align.CENTER)
        icon.set_margin_top(6)
        self._drop_card.append(icon)

        title = Gtk.Label(label="Arc7 — Nén & Giải Nén Chuyên Dụng", justify=Gtk.Justification.CENTER)
        title.add_css_class("title-2")
        self._drop_card.append(title)

        subtitle = Gtk.Label(
            label="Kéo thả tệp nén vào đây để mở ngay — hoặc thả tệp/thư mục bất kỳ để đóng gói mới",
            justify=Gtk.Justification.CENTER,
            wrap=True,
        )
        subtitle.add_css_class("dim-label")
        self._drop_card.append(subtitle)

        # Primary CTAs
        cta_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        cta_box.set_halign(Gtk.Align.CENTER)
        cta_box.set_margin_top(6)

        open_btn = Gtk.Button()
        open_btn.add_css_class("preview-action-pill")
        open_btn.add_css_class("primary")
        open_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        open_content.append(Gtk.Image.new_from_icon_name("document-open-symbolic"))
        open_content.append(Gtk.Label(label="Mở tệp nén..."))
        open_btn.set_child(open_content)
        open_btn.connect("clicked", lambda *_: on_open_archive_dialog())
        cta_box.append(open_btn)

        create_btn = Gtk.MenuButton()
        create_btn.add_css_class("welcome-create-pill")
        create_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        create_content.append(Gtk.Image.new_from_icon_name("list-add-symbolic"))
        create_content.append(Gtk.Label(label="Tạo tệp nén mới"))
        create_content.append(Gtk.Image.new_from_icon_name("pan-down-symbolic"))
        create_btn.set_child(create_content)

        create_pop = Gtk.Popover()
        pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        pop_box.set_margin_start(6)
        pop_box.set_margin_end(6)
        pop_box.set_margin_top(6)
        pop_box.set_margin_bottom(6)

        pick_files_btn = Gtk.Button(label="Chọn tệp để nén...")
        pick_files_btn.add_css_class("flat")
        pick_files_btn.connect("clicked", lambda *_: (create_pop.popdown(), on_compress_files_dialog()))
        pick_dir_btn = Gtk.Button(label="Chọn thư mục để nén...")
        pick_dir_btn.add_css_class("flat")
        pick_dir_btn.connect("clicked", lambda *_: (create_pop.popdown(), on_compress_folder_dialog()))
        pop_box.append(pick_files_btn)
        pop_box.append(pick_dir_btn)
        create_pop.set_child(pop_box)
        create_btn.set_popover(create_pop)
        cta_box.append(create_btn)

        self._drop_card.append(cta_box)

        # Format pills
        fmt_row = Gtk.FlowBox()
        fmt_row.set_selection_mode(Gtk.SelectionMode.NONE)
        fmt_row.set_max_children_per_line(8)
        fmt_row.set_column_spacing(6)
        fmt_row.set_row_spacing(6)
        fmt_row.set_halign(Gtk.Align.CENTER)
        fmt_row.set_margin_top(8)
        fmt_row.set_margin_bottom(4)
        for badge_txt, css in (
            ("7Z", "badge-accent"),
            ("ZIP", ""),
            ("RAR5", ""),
            ("TAR.ZST", "badge-solid"),
            ("TAR.XZ", ""),
            ("ISO", ""),
            ("AES-256", "badge-locked"),
        ):
            lbl = Gtk.Label(label=badge_txt)
            lbl.add_css_class("badge-pill")
            if css:
                lbl.add_css_class(css)
            fmt_row.append(lbl)
        self._drop_card.append(fmt_row)

        outer.append(self._drop_card)

        # Recent archives floating card
        self._recent_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._recent_card.add_css_class("floating-glass-card")
        self._recent_card.add_css_class("welcome-recent-card")

        rec_header = Gtk.Label(label="Tệp nén gần đây", xalign=0.0)
        rec_header.add_css_class("arc7-sidebar-header")
        self._recent_card.append(rec_header)

        self._recent_list = Gtk.ListBox()
        self._recent_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._recent_list.add_css_class("arc7-sidebar-list")
        self._recent_list.connect("row-activated", self._on_recent_activated)
        self._recent_card.append(self._recent_list)
        outer.append(self._recent_card)

        # Bottom quick tool links
        tools_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        tools_row.set_halign(Gtk.Align.CENTER)

        hash_btn = Gtk.Button()
        hash_btn.add_css_class("preview-action-pill")
        h_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        h_box.append(Gtk.Image.new_from_icon_name("security-high-symbolic"))
        h_box.append(Gtk.Label(label="Tính mã kiểm tra Hash"))
        hash_btn.set_child(h_box)
        hash_btn.connect("clicked", lambda *_: on_pick_hash())

        bench_btn = Gtk.Button()
        bench_btn.add_css_class("preview-action-pill")
        b_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        b_box.append(Gtk.Image.new_from_icon_name("utilities-system-monitor-symbolic"))
        b_box.append(Gtk.Label(label="Benchmark CPU 7-Zip"))
        bench_btn.set_child(b_box)
        bench_btn.connect("clicked", lambda *_: on_open_benchmark())

        tools_row.append(hash_btn)
        tools_row.append(bench_btn)
        outer.append(tools_row)

        self._setup_drop_target()
        self.refresh_recent()

    def _setup_drop_target(self) -> None:
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("enter", self._on_drag_enter)
        drop.connect("leave", self._on_drag_leave)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

    def _on_drag_enter(self, *_args: object) -> Gdk.DragAction:
        self._drop_card.add_css_class("welcome-drop-zone-active")
        return Gdk.DragAction.COPY

    def _on_drag_leave(self, *_args: object) -> None:
        self._drop_card.remove_css_class("welcome-drop-zone-active")

    def _on_drop(self, _target: Gtk.DropTarget, value: Gdk.FileList, _x: float, _y: float) -> bool:
        self._drop_card.remove_css_class("welcome-drop-zone-active")
        files = value.get_files()
        paths = [f.get_path() for f in files if f.get_path()]
        if not paths:
            return False
        self._on_drop_paths(paths)
        return True

    def refresh_recent(self) -> None:
        while (child := self._recent_list.get_first_child()) is not None:
            self._recent_list.remove(child)

        recents = load_recent_archives()
        if not recents:
            self._recent_card.set_visible(False)
            return
        self._recent_card.set_visible(True)

        for path in recents[:6]:
            row = Gtk.ListBoxRow()
            row.add_css_class("arc7-sidebar-row")
            row.archive_path = path  # type: ignore[attr-defined]
            row.set_tooltip_text(path)

            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            icon = Gtk.Image.new_from_gicon(
                gicon_for_entry(os.path.basename(path), False, is_archive_path(path), local_path=path)
            )
            icon.set_pixel_size(24)
            box.append(icon)

            text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            text_box.set_hexpand(True)
            name_lbl = Gtk.Label(label=os.path.basename(path), xalign=0.0)
            name_lbl.set_ellipsize(3)
            try:
                size_str = format_size(os.path.getsize(path))
            except OSError:
                size_str = "—"
            sub_lbl = Gtk.Label(
                label=f"{os.path.dirname(path)}  •  {size_str}",
                xalign=0.0,
            )
            sub_lbl.add_css_class("dim-label")
            sub_lbl.add_css_class("caption")
            sub_lbl.set_ellipsize(2)
            text_box.append(name_lbl)
            text_box.append(sub_lbl)
            box.append(text_box)

            ext_btn = Gtk.Button.new_from_icon_name("extract-archive-symbolic")
            ext_btn.add_css_class("circular")
            ext_btn.add_css_class("nav-circle-btn")
            ext_btn.set_tooltip_text("Giải nén thông minh (Smart Extract)")
            ext_btn.set_valign(Gtk.Align.CENTER)
            ext_btn.connect("clicked", lambda *_, p=path: self._on_smart_extract_recent(p))
            box.append(ext_btn)

            row.set_child(box)
            self._recent_list.append(row)

    def _on_recent_activated(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        path = getattr(row, "archive_path", None)
        if path and os.path.isfile(path):
            self._on_open_archive(path)
