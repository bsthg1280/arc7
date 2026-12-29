"""Cửa sổ chính MainWindow của Arc7 — Trình nén & giải nén chuyên dụng Liquid Glass."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Callable, Optional

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from arc7 import APP_NAME, __version__
from arc7.core.formatting import COMPOUND_ARCHIVE_EXTS, SIMPLE_ARCHIVE_EXTS, is_archive_path
from arc7.core.models import CompressOptions, ExtractOptions, FileItem
from arc7.core.sevenz_engine import (
    PasswordRequiredError,
    SevenZError,
    add_to_archive,
    compress,
    delete_from_archive,
    extract,
    list_archive,
    rename_in_archive,
    smart_extract,
)
from arc7.core.task_manager import TaskManager
from arc7.core.vfs import ArchiveTree
from arc7.ui.archive_view import ArchiveTabView
from arc7.ui.dialogs.compress_dialog import CompressDialog
from arc7.ui.dialogs.extract_dialog import ExtractDialog
from arc7.ui.dialogs.password_dialog import PasswordDialog
from arc7.ui.dialogs.properties_dialog import PropertiesDialog
from arc7.ui.dialogs.tools_dialog import BenchmarkDialog, HashDialog, TestResultDialog
from arc7.ui.sidebar import save_recent_archive
from arc7.ui.task_popover import TaskPopover
from arc7.ui.welcome_view import WelcomeView


class MainWindow(Adw.ApplicationWindow):
    """Cửa sổ chính kiểu Dedicated Archiver: Welcome Drop Zone + Multi-Tab Archive Workspace."""

    def __init__(self, app: Adw.Application, initial_paths: Optional[list[str]] = None) -> None:
        super().__init__(application=app, title=APP_NAME)
        self.set_default_size(1200, 740)
        self.add_css_class("arc7-window")

        self._style_manager = Adw.StyleManager.get_default()
        self._apply_color_scheme()
        self._style_manager.connect("notify::dark", lambda *_: self._apply_color_scheme())

        self._task_manager = TaskManager()
        self._task_manager.add_listener(self._on_tasks_changed)
        self._password_cache: dict[str, str] = {}
        self._preview_temp_dir = tempfile.mkdtemp(prefix="arc7_open_")
        self._sidebar_visible = True
        self._preview_visible = True
        self._tabs: list[ArchiveTabView] = []
        self._active_tab: Optional[ArchiveTabView] = None
        self._showing_welcome = True

        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        root_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._toast_overlay.set_child(root_vbox)

        # Row 1: Native Adw.HeaderBar (system MacTahoe-Dark yellow-green-red window controls!)
        self._build_headerbar(root_vbox)

        # Row 2: Archive Tab Strip (shown when >= 1 tab is open)
        self._build_tab_strip(root_vbox)

        # Main stack: Welcome Drop Zone vs open Archive Tabs
        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_hexpand(True)
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        root_vbox.append(self._stack)

        self.welcome_view = WelcomeView(
            on_open_archive_dialog=self._action_open_archive_dialog,
            on_compress_files_dialog=self._action_pick_files_to_compress,
            on_compress_folder_dialog=self._action_pick_folder_to_compress,
            on_open_archive=lambda p: self.open_archive(p),
            on_smart_extract_recent=lambda p: self._run_smart_extract(p),
            on_drop_paths=self._handle_welcome_drop,
            on_pick_hash=self._action_hash,
            on_open_benchmark=lambda: BenchmarkDialog().present(self),
        )
        self._stack.add_named(self.welcome_view, "welcome")

        self._setup_actions()
        self._setup_shortcuts()
        self.connect("close-request", self._on_close_request)
        self._update_chrome()

        if initial_paths:
            GLib.idle_add(lambda ps=list(initial_paths): (self.handle_cli_paths(ps), GLib.SOURCE_REMOVE)[1])

    # ── Theme Sync ───────────────────────────────────────────────────────────

    def _apply_color_scheme(self) -> None:
        if self._style_manager.get_dark():
            self.add_css_class("arc7-dark")
            self.remove_css_class("arc7-light")
        else:
            self.add_css_class("arc7-light")
            self.remove_css_class("arc7-dark")

    # ── UI Construction ──────────────────────────────────────────────────────

    def _build_headerbar(self, parent: Gtk.Box) -> None:
        header = Adw.HeaderBar()
        header.add_css_class("flat")
        header.add_css_class("luciole-titlebar")

        # Left: Open archive, Create new archive, Home/Welcome
        open_btn = Gtk.Button.new_from_icon_name("document-open-symbolic")
        open_btn.add_css_class("circular")
        open_btn.add_css_class("top-icon-pill")
        open_btn.set_tooltip_text("Mở tệp nén... (Ctrl+O)")
        open_btn.connect("clicked", lambda *_: self._action_open_archive_dialog())
        header.pack_start(open_btn)

        create_btn = Gtk.MenuButton()
        create_btn.add_css_class("circular")
        create_btn.add_css_class("top-icon-pill")
        create_btn.set_icon_name("list-add-symbolic")
        create_btn.set_tooltip_text("Tạo tệp nén mới... (Ctrl+N)")
        create_menu = Gio.Menu()
        create_menu.append("Chọn tệp để nén...", "win.compress_files")
        create_menu.append("Chọn thư mục để nén...", "win.compress_folder")
        create_btn.set_menu_model(create_menu)
        header.pack_start(create_btn)

        self._home_btn = Gtk.ToggleButton()
        self._home_btn.set_icon_name("go-home-symbolic")
        self._home_btn.add_css_class("circular")
        self._home_btn.add_css_class("top-icon-pill")
        self._home_btn.set_tooltip_text("Trang chủ / Vùng kéo-thả")
        self._home_btn.connect("clicked", lambda *_: self._show_welcome())
        self._home_btn.set_visible(False)
        header.pack_start(self._home_btn)

        # Center title widget
        self._title_widget = Adw.WindowTitle(title=APP_NAME, subtitle="Trình nén & giải nén 7-Zip")
        header.set_title_widget(self._title_widget)

        # Right actions (pack_end adds right-to-left before system yellow-green-red buttons)
        menu = Gio.Menu()
        s_new = Gio.Menu()
        s_new.append("Mở tệp nén... (Ctrl+O)", "win.open_archive")
        s_new.append("Nén tệp... (Ctrl+N)", "win.compress_files")
        s_new.append("Nén thư mục...", "win.compress_folder")
        menu.append_section(None, s_new)

        s_tools = Gio.Menu()
        s_tools.append("Tính mã kiểm tra Hash... (Ctrl+H)", "win.hash_tool")
        s_tools.append("Benchmark CPU 7-Zip", "win.benchmark")
        menu.append_section(None, s_tools)

        s_about = Gio.Menu()
        s_about.append("Phím tắt bàn phím", "win.shortcuts")
        s_about.append("Giới thiệu Arc7", "win.about")
        menu.append_section(None, s_about)

        menu_btn = Gtk.MenuButton()
        menu_btn.add_css_class("circular")
        menu_btn.add_css_class("top-icon-pill")
        menu_btn.set_icon_name("open-menu-symbolic")
        menu_btn.set_tooltip_text("Menu chính")
        menu_btn.set_menu_model(menu)
        header.pack_end(menu_btn)

        # Tasks popover button
        self._task_popover = TaskPopover(self._task_manager)
        self._task_btn = Gtk.MenuButton()
        self._task_btn.add_css_class("circular")
        self._task_btn.add_css_class("top-icon-pill")
        self._task_btn.set_popover(self._task_popover)
        self._task_btn.set_tooltip_text("Hàng đợi tác vụ nền")
        task_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        task_content.set_halign(Gtk.Align.CENTER)
        task_content.set_valign(Gtk.Align.CENTER)
        self._task_spinner = Gtk.Spinner()
        self._task_spinner.set_visible(False)
        self._task_icon = Gtk.Image.new_from_icon_name("view-list-symbolic")
        self._task_badge = Gtk.Label(label="0")
        self._task_badge.add_css_class("task-badge")
        self._task_badge.set_visible(False)
        task_content.append(self._task_spinner)
        task_content.append(self._task_icon)
        task_content.append(self._task_badge)
        self._task_btn.set_child(task_content)
        header.pack_end(self._task_btn)

        # Hash button
        self._hash_btn = Gtk.Button.new_from_icon_name("security-high-symbolic")
        self._hash_btn.add_css_class("circular")
        self._hash_btn.add_css_class("top-icon-pill")
        self._hash_btn.set_tooltip_text("Tính & so khớp mã kiểm tra Hash (Ctrl+H)")
        self._hash_btn.connect("clicked", lambda *_: self._action_hash())
        header.pack_end(self._hash_btn)

        # Test button (archive mode)
        self._test_btn = Gtk.Button.new_from_icon_name("emblem-ok-symbolic")
        self._test_btn.add_css_class("circular")
        self._test_btn.add_css_class("top-icon-pill")
        self._test_btn.set_tooltip_text("Kiểm tra toàn vẹn tệp nén (Ctrl+T)")
        self._test_btn.connect("clicked", lambda *_: self._action_test())
        header.pack_end(self._test_btn)

        # Add files button (writable archive mode)
        self._add_btn = Gtk.Button.new_from_icon_name("document-new-symbolic")
        self._add_btn.add_css_class("circular")
        self._add_btn.add_css_class("top-icon-pill")
        self._add_btn.set_tooltip_text("Thêm tệp vào gói nén")
        self._add_btn.connect("clicked", lambda *_: self._action_add_files())
        header.pack_end(self._add_btn)

        # Preview & Sidebar toggles (archive mode)
        self._preview_btn = Gtk.ToggleButton()
        self._preview_btn.set_icon_name("view-reveal-symbolic")
        self._preview_btn.add_css_class("circular")
        self._preview_btn.add_css_class("nav-circle-btn")
        self._preview_btn.set_active(True)
        self._preview_btn.set_tooltip_text("Ẩn/hiện Xem trước trực tiếp (F4 / Space)")
        self._preview_btn.connect("toggled", self._on_preview_toggled)
        header.pack_end(self._preview_btn)

        self._sidebar_btn = Gtk.ToggleButton()
        self._sidebar_btn.set_icon_name("sidebar-show-symbolic")
        self._sidebar_btn.add_css_class("circular")
        self._sidebar_btn.add_css_class("nav-circle-btn")
        self._sidebar_btn.set_active(True)
        self._sidebar_btn.set_tooltip_text("Ẩn/hiện Cấu trúc gói nén (F9)")
        self._sidebar_btn.connect("toggled", self._on_sidebar_toggled)
        header.pack_end(self._sidebar_btn)

        # Split Extract Button (primary Smart Extract + dropdown modes)
        self._extract_group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
        ext_btn = Gtk.Button()
        ext_btn.add_css_class("top-action-pill")
        ext_btn.add_css_class("primary-pill")
        e_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        e_img = Gtk.Image.new_from_icon_name("extract-archive-symbolic")
        e_img.set_pixel_size(14)
        e_box.append(e_img)
        e_box.append(Gtk.Label(label="Giải nén"))
        ext_btn.set_child(e_box)
        ext_btn.set_tooltip_text("Giải nén thông minh — Smart Extract (Ctrl+Shift+E)")
        ext_btn.connect("clicked", lambda *_: self._action_smart_extract_active())

        ext_menu = Gio.Menu()
        ext_menu.append("Giải nén thông minh (Smart Extract)", "win.smart_extract")
        ext_menu.append("Giải nén tại đây", "win.extract_here")
        ext_menu.append("Giải nén vào thư mục con", "win.extract_sub")
        ext_menu.append("Giải nén tới... (Ctrl+E)", "win.extract_dialog")

        ext_drop = Gtk.MenuButton()
        ext_drop.add_css_class("extract-drop-btn")
        ext_drop.set_icon_name("pan-down-symbolic")
        ext_drop.set_menu_model(ext_menu)
        ext_drop.set_tooltip_text("Tùy chọn giải nén khác")

        self._extract_group.append(ext_btn)
        self._extract_group.append(ext_drop)
        header.pack_end(self._extract_group)

        parent.append(header)

    def _build_tab_strip(self, parent: Gtk.Box) -> None:
        self._tab_strip_outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._tab_strip_outer.add_css_class("archive-tab-strip")
        self._tab_strip_outer.set_visible(False)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        scroll.set_hexpand(True)
        self._tab_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        scroll.set_child(self._tab_box)
        self._tab_strip_outer.append(scroll)

        add_tab_btn = Gtk.Button.new_from_icon_name("list-add-symbolic")
        add_tab_btn.add_css_class("circular")
        add_tab_btn.add_css_class("nav-circle-btn")
        add_tab_btn.set_tooltip_text("Mở thêm tệp nén ở tab mới (Ctrl+O)")
        add_tab_btn.connect("clicked", lambda *_: self._action_open_archive_dialog())
        self._tab_strip_outer.append(add_tab_btn)

        parent.append(self._tab_strip_outer)

    def _setup_actions(self) -> None:
        actions = {
            "open_archive": lambda *_: self._action_open_archive_dialog(),
            "compress_files": lambda *_: self._action_pick_files_to_compress(),
            "compress_folder": lambda *_: self._action_pick_folder_to_compress(),
            "smart_extract": lambda *_: self._action_smart_extract_active(),
            "extract_here": lambda *_: self._action_extract_active(mode="here"),
            "extract_sub": lambda *_: self._action_extract_active(mode="subfolder"),
            "extract_dialog": lambda *_: self._action_extract_active(mode="dialog"),
            "hash_tool": lambda *_: self._action_hash(),
            "benchmark": lambda *_: BenchmarkDialog().present(self),
            "shortcuts": lambda *_: self._show_shortcuts(),
            "about": lambda *_: self._show_about(),
        }
        for name, cb in actions.items():
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)

    def _setup_shortcuts(self) -> None:
        ctrl = Gtk.EventControllerKey()
        ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(ctrl)

    def _on_key_pressed(self, _ctrl: Gtk.EventControllerKey, keyval: int, _kc: int, state: Gdk.ModifierType) -> bool:
        ctrl_held = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift_held = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt_held = bool(state & Gdk.ModifierType.ALT_MASK)

        focus = self.get_focus()
        in_text_input = isinstance(focus, (Gtk.Editable, Gtk.TextView))

        if keyval == Gdk.KEY_F4 or (keyval == Gdk.KEY_space and not in_text_input and not self._showing_welcome):
            self._preview_btn.set_active(not self._preview_btn.get_active())
            return True
        if keyval == Gdk.KEY_F9 and not self._showing_welcome:
            self._sidebar_btn.set_active(not self._sidebar_btn.get_active())
            return True
        if keyval == Gdk.KEY_Delete and not in_text_input and self._active_tab and not self._showing_welcome:
            self._action_delete(self._active_tab, self._active_tab.get_selected_items())
            return True
        if (alt_held and keyval == Gdk.KEY_Up) or (keyval == Gdk.KEY_BackSpace and not in_text_input):
            if self._active_tab and not self._showing_welcome:
                self._active_tab.go_up()
                return True
        if ctrl_held:
            if keyval in (Gdk.KEY_o, Gdk.KEY_O):
                self._action_open_archive_dialog()
                return True
            if keyval in (Gdk.KEY_n, Gdk.KEY_N):
                self._action_pick_files_to_compress()
                return True
            if keyval in (Gdk.KEY_e, Gdk.KEY_E):
                if shift_held:
                    self._action_smart_extract_active()
                else:
                    self._action_extract_active(mode="dialog")
                return True
            if keyval in (Gdk.KEY_t, Gdk.KEY_T):
                self._action_test()
                return True
            if keyval in (Gdk.KEY_h, Gdk.KEY_H):
                self._action_hash()
                return True
            if keyval in (Gdk.KEY_f, Gdk.KEY_F) and self._active_tab and not self._showing_welcome:
                self._active_tab.focus_search()
                return True
            if keyval in (Gdk.KEY_w, Gdk.KEY_W) and self._active_tab and not self._showing_welcome:
                self.close_tab(self._active_tab)
                return True
        return False

    # ── Helpers & Tab Management ─────────────────────────────────────────────

    def show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(4)
        self._toast_overlay.add_toast(toast)

    def _on_sidebar_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._sidebar_visible = btn.get_active()
        for tab in self._tabs:
            tab.set_sidebar_visible(self._sidebar_visible)

    def _on_preview_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._preview_visible = btn.get_active()
        for tab in self._tabs:
            tab.set_preview_visible(self._preview_visible)

    def _rebuild_tabs(self) -> None:
        while (child := self._tab_box.get_first_child()) is not None:
            self._tab_box.remove(child)

        self._tab_strip_outer.set_visible(bool(self._tabs))
        for tab in self._tabs:
            pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            pill.add_css_class("archive-tab-pill")
            if tab is self._active_tab and not self._showing_welcome:
                pill.add_css_class("active-tab")

            sel_btn = Gtk.Button()
            sel_btn.add_css_class("archive-tab-select")
            sb_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            img = Gtk.Image.new_from_icon_name("package-x-generic-symbolic")
            img.set_pixel_size(14)
            lbl = Gtk.Label(label=os.path.basename(tab.root_archive_path))
            lbl.set_ellipsize(3)
            lbl.set_max_width_chars(24)
            sb_box.append(img)
            sb_box.append(lbl)
            sel_btn.set_child(sb_box)
            sel_btn.connect("clicked", lambda *_, t=tab: self._switch_to_tab(t))

            close_btn = Gtk.Button.new_from_icon_name("window-close-symbolic")
            close_btn.add_css_class("archive-tab-close")
            close_btn.set_tooltip_text("Đóng tab (Ctrl+W)")
            close_btn.connect("clicked", lambda *_, t=tab: self.close_tab(t))

            pill.append(sel_btn)
            pill.append(close_btn)
            self._tab_box.append(pill)

    def _update_chrome(self) -> None:
        has_tabs = bool(self._tabs)
        in_tab = (not self._showing_welcome) and (self._active_tab is not None)

        self._home_btn.set_visible(has_tabs)
        self._home_btn.set_active(self._showing_welcome and has_tabs)
        self._extract_group.set_visible(in_tab)
        self._test_btn.set_visible(in_tab)
        self._add_btn.set_visible(in_tab and bool(self._active_tab and self._active_tab.is_writable))
        self._sidebar_btn.set_visible(in_tab)
        self._preview_btn.set_visible(in_tab)

        if in_tab and self._active_tab is not None:
            tab = self._active_tab
            self._title_widget.set_title(tab.display_name)
            fmt = (tab.info.archive_type or "ARCHIVE").upper()
            sub = f"{fmt} • {tab.tree.total_files} tệp"
            if tab.is_nested:
                sub += " • Gói lồng nhau"
            self._title_widget.set_subtitle(sub)
        else:
            self._title_widget.set_title(APP_NAME)
            self._title_widget.set_subtitle("Trình nén & giải nén 7-Zip")

        self._rebuild_tabs()

    def _show_welcome(self) -> None:
        self._showing_welcome = True
        self.welcome_view.refresh_recent()
        self._stack.set_visible_child_name("welcome")
        self._update_chrome()

    def _switch_to_tab(self, tab: ArchiveTabView) -> None:
        self._active_tab = tab
        self._showing_welcome = False
        self._stack.set_visible_child(tab)
        self._update_chrome()

    def close_tab(self, tab: ArchiveTabView) -> None:
        if tab not in self._tabs:
            return
        idx = self._tabs.index(tab)
        self._tabs.remove(tab)
        self._stack.remove(tab)
        tab.cleanup()
        if not self._tabs:
            self._active_tab = None
            self._show_welcome()
        else:
            next_tab = self._tabs[min(idx, len(self._tabs) - 1)]
            self._switch_to_tab(next_tab)

    def handle_cli_paths(self, paths: list[str]) -> None:
        archives = [p for p in paths if os.path.isfile(p) and is_archive_path(p)]
        others = [p for p in paths if os.path.exists(p) and p not in archives]
        for arc in archives:
            self.open_archive(arc)
        if others:
            self._open_compress_dialog(others)

    def open_archive(
        self,
        archive_path: str,
        *,
        password: Optional[str] = None,
        retry_error: bool = False,
    ) -> None:
        abs_arc = os.path.abspath(archive_path)
        if not os.path.isfile(abs_arc):
            self.show_toast(f"Không tìm thấy tệp nén: {archive_path}")
            return

        # Reuse already-open tab if present
        for tab in self._tabs:
            if tab.root_archive_path == abs_arc:
                self._switch_to_tab(tab)
                return

        pw = password if password is not None else self._password_cache.get(abs_arc, "")
        try:
            info, entries = list_archive(abs_arc, password=pw or None)
        except PasswordRequiredError:
            err_msg = "Mật khẩu không đúng. Vui lòng thử lại." if retry_error else ""
            PasswordDialog(
                abs_arc,
                lambda entered: (
                    self._password_cache.__setitem__(abs_arc, entered),
                    self.open_archive(abs_arc, password=entered, retry_error=True),
                ),
                error_message=err_msg,
            ).present(self)
            return
        except SevenZError as exc:
            self.show_toast(f"Không thể mở tệp nén: {exc}")
            return

        tree = ArchiveTree(entries)
        tab = ArchiveTabView(
            archive_path=abs_arc,
            info=info,
            tree=tree,
            password=pw,
            on_state_changed=lambda t: self._update_chrome() if t is self._active_tab else None,
            on_request_password=lambda ap, em, cb: PasswordDialog(ap, cb, error_message=em).present(self),
            on_open_external_member=self._open_external_member,
            on_context_action=self._handle_tab_context_action,
            on_drop_paths=self._handle_tab_drop,
            show_toast=self.show_toast,
        )
        tab.set_sidebar_visible(self._sidebar_visible)
        tab.set_preview_visible(self._preview_visible)
        self._tabs.append(tab)
        self._stack.add_named(tab, f"tab_{id(tab)}")
        save_recent_archive(abs_arc)
        self.welcome_view.refresh_recent()
        self._switch_to_tab(tab)

    # ── Core Actions ─────────────────────────────────────────────────────────

    def _action_open_archive_dialog(self) -> None:
        dlg = Gtk.FileDialog(title="Mở tệp nén")
        flt = Gtk.FileFilter()
        flt.set_name("Tất cả tệp nén & image hỗ trợ bởi 7-Zip / Zstd")
        for ext in sorted(set(COMPOUND_ARCHIVE_EXTS) | set(SIMPLE_ARCHIVE_EXTS)):
            flt.add_pattern(f"*{ext}")
            flt.add_pattern(f"*{ext.upper()}")
        all_flt = Gtk.FileFilter()
        all_flt.set_name("Tất cả tệp")
        all_flt.add_pattern("*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        filters.append(all_flt)
        dlg.set_filters(filters)

        def on_done(d: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            for i in range(files.get_n_items()):
                path = files.get_item(i).get_path()
                if path:
                    self.open_archive(path)

        dlg.open_multiple(self, None, on_done)

    def _action_pick_files_to_compress(self) -> None:
        dlg = Gtk.FileDialog(title="Chọn tệp để nén")

        def on_done(d: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
            paths = [p for p in paths if p]
            if paths:
                self._open_compress_dialog(paths)

        dlg.open_multiple(self, None, on_done)

    def _action_pick_folder_to_compress(self) -> None:
        dlg = Gtk.FileDialog(title="Chọn thư mục để nén")

        def on_done(d: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                folder = d.select_folder_finish(res)
            except GLib.Error:
                return
            path = folder.get_path()
            if path:
                self._open_compress_dialog([path])

        dlg.select_folder(self, None, on_done)

    def _open_compress_dialog(self, sources: list[str]) -> None:
        default_dir = os.path.dirname(os.path.abspath(sources[0])) or str(Path.home())

        def start(opts: CompressOptions) -> None:
            name = os.path.basename(opts.output_path)
            self._task_manager.submit(
                f"Nén: {name}",
                lambda prog, log, cancel: compress(opts, progress_cb=prog, log_cb=log, cancel_event=cancel),
                on_done=lambda _r: (
                    self.show_toast(f"Đã nén xong: {name}"),
                    save_recent_archive(opts.output_path) if os.path.isfile(opts.output_path) else None,
                    self.welcome_view.refresh_recent(),
                ),
                on_error=lambda e: self.show_toast(f"Lỗi nén tệp: {e}"),
            )

        CompressDialog(sources, default_dir, start).present(self)

    def _action_smart_extract_active(self) -> None:
        if not self._active_tab:
            return
        tab = self._active_tab
        sel = tab.get_selected_items()
        members = [i.internal_path for i in sel] if sel else None
        dest_dir = os.path.dirname(tab.root_archive_path) or str(Path.home())
        self._run_smart_extract(
            tab.archive_path,
            dest_dir=dest_dir,
            tree=tab.tree,
            members=members,
            password=tab.password,
        )

    def _run_smart_extract(
        self,
        archive_path: str,
        *,
        dest_dir: Optional[str] = None,
        tree: Optional[ArchiveTree] = None,
        members: Optional[list[str]] = None,
        password: Optional[str] = None,
    ) -> None:
        target_dest = dest_dir or os.path.dirname(os.path.abspath(archive_path)) or str(Path.home())
        pw = password if password is not None else self._password_cache.get(os.path.abspath(archive_path), "")
        arc_name = os.path.basename(archive_path)

        def on_err(exc: Exception) -> None:
            if isinstance(exc, PasswordRequiredError):
                PasswordDialog(
                    archive_path,
                    lambda entered: (
                        self._password_cache.__setitem__(os.path.abspath(archive_path), entered),
                        self._run_smart_extract(
                            archive_path,
                            dest_dir=target_dest,
                            tree=tree,
                            members=members,
                            password=entered,
                        ),
                    ),
                    error_message="Mật khẩu không đúng hoặc còn thiếu.",
                ).present(self)
            else:
                self.show_toast(f"Lỗi giải nén: {exc}")

        self._task_manager.submit(
            f"Giải nén thông minh: {arc_name}",
            lambda prog, log, cancel: smart_extract(
                archive_path,
                target_dest,
                tree=tree,
                members=members,
                password=pw,
                progress_cb=prog,
                log_cb=log,
                cancel_event=cancel,
            ),
            on_done=lambda final_dir: self._notify_extracted(final_dir),
            on_error=on_err,
        )

    def _action_extract_active(self, *, mode: str = "dialog") -> None:
        if not self._active_tab:
            return
        tab = self._active_tab
        sel = tab.get_selected_items()
        members = [i.internal_path for i in sel] if sel else None
        default_dest = os.path.dirname(tab.root_archive_path) or str(Path.home())

        if mode in ("here", "subfolder"):
            opts = ExtractOptions(
                archive_path=tab.archive_path,
                dest_dir=default_dest,
                members=members,
                overwrite_mode="rename_extract",
                password=tab.password,
                create_subfolder=(mode == "subfolder"),
            )
            self._submit_extract(opts)
            return

        ExtractDialog(
            tab.archive_path,
            default_dest,
            self._submit_extract,
            members=members,
            initial_password=tab.password,
        ).present(self)

    def _submit_extract(self, opts: ExtractOptions) -> None:
        arc_name = os.path.basename(opts.archive_path)
        if opts.password:
            self._password_cache[os.path.abspath(opts.archive_path)] = opts.password

        def on_err(exc: Exception) -> None:
            if isinstance(exc, PasswordRequiredError):
                PasswordDialog(
                    opts.archive_path,
                    lambda pw: (
                        self._password_cache.__setitem__(os.path.abspath(opts.archive_path), pw),
                        self._submit_extract(
                            ExtractOptions(
                                archive_path=opts.archive_path,
                                dest_dir=opts.dest_dir,
                                members=opts.members,
                                overwrite_mode=opts.overwrite_mode,
                                password=pw,
                                create_subfolder=opts.create_subfolder,
                                full_paths=opts.full_paths,
                            )
                        ),
                    ),
                    error_message="Mật khẩu không đúng hoặc còn thiếu.",
                ).present(self)
            else:
                self.show_toast(f"Lỗi giải nén: {exc}")

        self._task_manager.submit(
            f"Giải nén: {arc_name}",
            lambda prog, log, cancel: extract(opts, progress_cb=prog, log_cb=log, cancel_event=cancel),
            on_done=lambda final_dir: self._notify_extracted(final_dir),
            on_error=on_err,
        )

    def _notify_extracted(self, final_dir: str) -> None:
        toast = Adw.Toast.new(f"Đã giải nén tới: {os.path.basename(final_dir)}")
        toast.set_button_label("Mở thư mục")
        toast.set_timeout(6)
        toast.connect(
            "button-clicked",
            lambda *_: Gio.AppInfo.launch_default_for_uri(Path(final_dir).as_uri(), None),
        )
        self._toast_overlay.add_toast(toast)

    def _action_add_files(self, tab: Optional[ArchiveTabView] = None) -> None:
        t = tab or self._active_tab
        if t is None:
            return
        if not t.is_writable:
            self.show_toast("Định dạng hoặc gói lồng nhau này chỉ hỗ trợ đọc.")
            return
        dlg = Gtk.FileDialog(title="Chọn tệp để thêm vào gói nén")

        def on_done(d: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
            paths = [p for p in paths if p]
            if paths:
                self._submit_add_to_tab(t, paths)

        dlg.open_multiple(self, None, on_done)

    def _submit_add_to_tab(self, tab: ArchiveTabView, sources: list[str]) -> None:
        if not tab.is_writable:
            self.show_toast("Gói nén này chỉ hỗ trợ đọc, không thể thêm tệp.")
            return
        arc_name = tab.display_name
        self._task_manager.submit(
            f"Thêm {len(sources)} mục vào {arc_name}",
            lambda prog, log, cancel: add_to_archive(
                tab.archive_path,
                sources,
                inner_prefix=tab.inner_dir,
                password=tab.password,
                progress_cb=prog,
                log_cb=log,
                cancel_event=cancel,
            ),
            on_done=lambda _r: (
                self.show_toast(f"Đã thêm {len(sources)} mục vào {arc_name}"),
                tab.reload_archive(),
            ),
            on_error=lambda e: self.show_toast(f"Lỗi thêm tệp: {e}"),
        )

    def _action_delete(self, tab: ArchiveTabView, items: list[FileItem]) -> None:
        if not items:
            return
        if not tab.is_writable:
            self.show_toast("Gói nén này chỉ đọc, không thể xóa mục.")
            return
        dlg = Adw.AlertDialog(
            heading="Xóa mục khỏi gói nén?",
            body=f"Bạn có chắc muốn xóa {len(items)} mục khỏi {tab.display_name}?",
        )
        dlg.add_response("cancel", "Hủy")
        dlg.add_response("delete", "Xóa")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "delete":
                return
            members = [i.internal_path for i in items]
            self._task_manager.submit(
                f"Xóa {len(members)} mục khỏi {tab.display_name}",
                lambda prog, log, cancel: delete_from_archive(
                    tab.archive_path, members, password=tab.password, progress_cb=prog, log_cb=log, cancel_event=cancel
                ),
                on_done=lambda _r: (
                    self.show_toast("Đã xóa mục khỏi gói nén."),
                    tab.reload_archive(),
                ),
                on_error=lambda e: self.show_toast(f"Lỗi xóa: {e}"),
            )

        dlg.connect("response", on_resp)
        dlg.present(self)

    def _action_rename(self, tab: ArchiveTabView, items: list[FileItem]) -> None:
        if len(items) != 1:
            return
        if not tab.is_writable:
            self.show_toast("Gói nén này chỉ đọc, không thể đổi tên.")
            return
        item = items[0]
        dlg = Adw.AlertDialog(heading="Đổi tên mục trong gói", body=f"Nhập tên mới cho \"{item.name}\":")
        entry = Gtk.Entry()
        entry.set_text(item.name)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Hủy")
        dlg.add_response("rename", "Đổi tên")
        dlg.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)

        def on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "rename":
                return
            new_name = entry.get_text().strip()
            if not new_name or new_name == item.name:
                return
            old_p = item.internal_path
            new_p = f"{old_p.rsplit('/', 1)[0]}/{new_name}" if "/" in old_p else new_name
            try:
                rename_in_archive(tab.archive_path, old_p, new_p, password=tab.password)
            except Exception as exc:
                self.show_toast(f"Lỗi đổi tên: {exc}")
                return
            self.show_toast(f"Đã đổi tên thành: {new_name}")
            tab.reload_archive()

        dlg.connect("response", on_resp)
        dlg.present(self)

    def _action_test(self) -> None:
        if not self._active_tab or self._showing_welcome:
            self.show_toast("Hãy mở một tệp nén để kiểm tra toàn vẹn.")
            return
        TestResultDialog(self._active_tab.archive_path, password=self._active_tab.password).present(self)

    def _action_hash(self) -> None:
        if self._active_tab and not self._showing_welcome:
            HashDialog([self._active_tab.archive_path]).present(self)
            return
        dlg = Gtk.FileDialog(title="Chọn tệp để tính mã kiểm tra Hash")

        def on_done(d: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
            paths = [p for p in paths if p]
            if paths:
                HashDialog(paths).present(self)

        dlg.open_multiple(self, None, on_done)

    def _open_external_member(self, archive_path: str, member_path: str, password: str) -> None:
        sub_temp = tempfile.mkdtemp(dir=self._preview_temp_dir)
        opts = ExtractOptions(
            archive_path=archive_path,
            dest_dir=sub_temp,
            members=[member_path],
            overwrite_mode="overwrite",
            password=password,
            create_subfolder=False,
            full_paths=True,
        )

        def on_done(final_dir: str) -> None:
            target = os.path.join(final_dir, member_path.replace("\\", "/").strip("/"))
            if not os.path.isfile(target):
                base = os.path.basename(member_path)
                for root, _, files in os.walk(final_dir):
                    if base in files:
                        target = os.path.join(root, base)
                        break
            if not os.path.isfile(target):
                self.show_toast("Không tìm thấy tệp tạm sau khi giải nén.")
                return
            try:
                Gio.AppInfo.launch_default_for_uri(Path(target).as_uri(), None)
            except GLib.Error as exc:
                self.show_toast(f"Không thể mở tệp: {exc.message}")

        self._task_manager.submit(
            f"Mở: {os.path.basename(member_path)}",
            lambda prog, log, cancel: extract(opts, progress_cb=prog, log_cb=log, cancel_event=cancel),
            on_done=on_done,
            on_error=lambda e: self.show_toast(f"Lỗi mở tệp tạm: {e}"),
        )

    def _handle_welcome_drop(self, paths: list[str]) -> None:
        archives = [p for p in paths if os.path.isfile(p) and is_archive_path(p)]
        others = [p for p in paths if p not in archives]
        for arc in archives:
            self.open_archive(arc)
        if others:
            self._open_compress_dialog(others)

    def _handle_tab_drop(self, tab: ArchiveTabView, paths: list[str]) -> None:
        archives = [p for p in paths if os.path.isfile(p) and is_archive_path(p)]
        others = [p for p in paths if p not in archives]
        for arc in archives:
            self.open_archive(arc)
        if others:
            self._submit_add_to_tab(tab, others)

    def _handle_tab_context_action(self, action: str, tab: ArchiveTabView, items: list[FileItem]) -> None:
        if action == "smart_extract":
            self._action_smart_extract_active()
        elif action == "extract_here":
            self._action_extract_active(mode="here")
        elif action == "extract_sub":
            self._action_extract_active(mode="subfolder")
        elif action == "extract_dialog":
            self._action_extract_active(mode="dialog")
        elif action == "add_files":
            self._action_add_files(tab)
        elif action == "rename":
            self._action_rename(tab, items)
        elif action == "delete":
            self._action_delete(tab, items)
        elif action == "test":
            self._action_test()
        elif action == "hash":
            self._action_hash()
        elif action == "properties":
            PropertiesDialog(archive_info=tab.info, item=(items[0] if items else None)).present(self)
        elif action == "toggle_preview":
            self._preview_btn.set_active(not self._preview_btn.get_active())

    def _on_tasks_changed(self) -> None:
        active = self._task_manager.active_count
        self._task_spinner.set_visible(active > 0)
        if active > 0:
            self._task_spinner.start()
            self._task_icon.set_visible(False)
            self._task_badge.set_text(str(active))
            self._task_badge.set_visible(True)
            self._task_btn.add_css_class("has-badge")
        else:
            self._task_spinner.stop()
            self._task_icon.set_visible(True)
            self._task_badge.set_visible(False)
            self._task_btn.remove_css_class("has-badge")
        self._task_popover.refresh()

    def _show_about(self) -> None:
        about = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon="arc7",
            version=__version__,
            comments=(
                "Trình nén & giải nén 7-Zip chuyên dụng (phong cách MacPacker, Keka, Bandizip & KDE Ark).\n"
                "Hỗ trợ 7z, zip, rar (giải nén), tar.zst, tar.xz, tar.gz, tar.bz2, Smart Extract, Nested Archive, Preview trực tiếp, AES-256, Hash & Benchmark."
            ),
            developer_name="Arc7",
            license_type=Gtk.License.MIT_X11,
        )
        about.present(self)

    def _show_shortcuts(self) -> None:
        dlg = Adw.Dialog()
        dlg.set_title("Phím tắt bàn phím")
        dlg.set_content_width(460)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        group = Adw.PreferencesGroup()
        group.set_margin_start(16)
        group.set_margin_end(16)
        group.set_margin_top(12)
        group.set_margin_bottom(16)
        for keys, desc in (
            ("Ctrl + O", "Mở tệp nén ở tab mới"),
            ("Ctrl + N", "Tạo tệp nén mới"),
            ("Ctrl + Shift + E", "Giải nén thông minh (Smart Extract)"),
            ("Ctrl + E", "Hộp thoại Giải nén tới..."),
            ("Ctrl + T", "Kiểm tra toàn vẹn gói nén (7z t)"),
            ("Ctrl + H", "Tính & so khớp mã kiểm tra Hash"),
            ("Ctrl + F", "Tìm kiếm xuyên toàn bộ gói nén"),
            ("Space / F4", "Ẩn / hiện bảng Xem trước trực tiếp"),
            ("F9", "Ẩn / hiện Cấu trúc gói nén"),
            ("Alt + ↑ / Backspace", "Lên thư mục cha / Quay lại gói cha"),
            ("Ctrl + W", "Đóng tab hiện tại"),
            ("Delete", "Xóa mục đang chọn trong gói nén"),
        ):
            r = Adw.ActionRow(title=desc)
            lbl = Gtk.Label(label=keys)
            lbl.add_css_class("badge-pill")
            lbl.add_css_class("cell-mono")
            r.add_suffix(lbl)
            group.add(r)
        toolbar.set_content(group)
        dlg.set_child(toolbar)
        dlg.present(self)

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        for tab in list(self._tabs):
            tab.cleanup()
        try:
            shutil.rmtree(self._preview_temp_dir, ignore_errors=True)
        except OSError:
            pass
        return False
