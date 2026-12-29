"""Khung duyệt tệp hiện đại hỗ trợ cả thư mục cục bộ và bên trong tệp nén."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Optional

from gi.repository import Gdk, Gio, GLib, GObject, Gtk

from arc7.core.formatting import is_archive_path, is_writable_archive
from arc7.core.models import ArchiveInfo, FileItem
from arc7.core.sevenz_engine import PasswordRequiredError, SevenZError, list_archive
from arc7.core.vfs import ArchiveTree, PaneLocation, build_archive_items, get_breadcrumbs, list_local_dir


class FilePane(Gtk.Box):
    """Một khung duyệt tệp (dùng cho chế độ 1 khung hoặc 2 khung song song)."""

    def __init__(
        self,
        *,
        pane_id: str,
        initial_dir: str,
        on_focus: Callable[["FilePane"], None],
        on_state_changed: Callable[["FilePane"], None],
        on_open_archive_file: Callable[[str, str, str], None],
        on_request_password: Callable[[str, str, Callable[[str], None]], None],
        on_context_action: Callable[[str, "FilePane", list[FileItem]], None],
        on_files_dropped: Callable[["FilePane", list[str]], None],
        on_archive_opened: Callable[[str], None],
        get_cached_password: Callable[[str], str],
        set_cached_password: Callable[[str, str], None],
        show_error: Callable[[str], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("pane-container")
        self.set_hexpand(True)
        self.set_vexpand(True)

        self.pane_id = pane_id
        self._on_focus = on_focus
        self._on_state_changed = on_state_changed
        self._on_open_archive_file = on_open_archive_file
        self._on_request_password = on_request_password
        self._on_context_action = on_context_action
        self._on_files_dropped = on_files_dropped
        self._on_archive_opened = on_archive_opened
        self._get_cached_password = get_cached_password
        self._set_cached_password = set_cached_password
        self._show_error = show_error

        self.location = PaneLocation(kind="local", local_dir=os.path.abspath(initial_dir))
        self.archive_info: Optional[ArchiveInfo] = None
        self.archive_tree: Optional[ArchiveTree] = None
        self.show_hidden = False
        self._back_stack: list[PaneLocation] = []
        self._forward_stack: list[PaneLocation] = []
        self._search_text = ""

        # Focus detection
        click_ctrl = Gtk.GestureClick()
        click_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click_ctrl.connect("pressed", lambda *_: self._on_focus(self))
        self.add_controller(click_ctrl)

        self._build_toolbar()
        self._build_archive_banner()
        self._build_search_bar()
        self._build_column_view()
        self._setup_drop_target()
        self._setup_context_menu()

        self.reload()

    # ── UI Construction ──────────────────────────────────────────────────────

    def _build_toolbar(self) -> None:
        self._toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._toolbar.add_css_class("pane-toolbar")
        bar = self._toolbar

        self._back_btn = Gtk.Button.new_from_icon_name("go-previous-symbolic")
        self._back_btn.add_css_class("nav-circle-btn")
        self._back_btn.set_tooltip_text("Quay lại (Alt+Left)")
        self._back_btn.connect("clicked", lambda *_: self.go_back())

        self._fwd_btn = Gtk.Button.new_from_icon_name("go-next-symbolic")
        self._fwd_btn.add_css_class("nav-circle-btn")
        self._fwd_btn.set_tooltip_text("Tiến tới (Alt+Right)")
        self._fwd_btn.connect("clicked", lambda *_: self.go_forward())

        self._up_btn = Gtk.Button.new_from_icon_name("go-up-symbolic")
        self._up_btn.add_css_class("nav-circle-btn")
        self._up_btn.set_tooltip_text("Thư mục cha (Alt+Up)")
        self._up_btn.connect("clicked", lambda *_: self.go_up())

        bar.append(self._back_btn)
        bar.append(self._fwd_btn)
        bar.append(self._up_btn)

        self._path_stack = Gtk.Stack()
        self._path_stack.add_css_class("luciole-pill-bar")
        self._path_stack.set_hexpand(True)
        self._path_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        # Page 1: Scrollable breadcrumbs
        crumb_scroll = Gtk.ScrolledWindow()
        crumb_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        crumb_scroll.set_hexpand(True)
        self._crumb_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self._crumb_box.add_css_class("breadcrumb-box")
        crumb_scroll.set_child(self._crumb_box)
        self._path_stack.add_named(crumb_scroll, "crumbs")

        # Page 2: Editable path entry
        self._path_entry = Gtk.Entry()
        self._path_entry.add_css_class("luciole-path-entry")
        self._path_entry.set_placeholder_text("Nhập đường dẫn thư mục hoặc tệp nén...")
        self._path_entry.connect("activate", self._on_path_entry_activate)
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_path_entry_key)
        self._path_entry.add_controller(key_ctrl)
        self._path_stack.add_named(self._path_entry, "entry")

        bar.append(self._path_stack)

        edit_btn = Gtk.Button.new_from_icon_name("document-edit-symbolic")
        edit_btn.add_css_class("nav-circle-btn")
        edit_btn.set_tooltip_text("Nhập đường dẫn (Ctrl+L)")
        edit_btn.connect("clicked", lambda *_: self.toggle_path_entry())
        bar.append(edit_btn)

        self._search_toggle = Gtk.ToggleButton()
        self._search_toggle.set_icon_name("system-search-symbolic")
        self._search_toggle.add_css_class("nav-circle-btn")
        self._search_toggle.set_tooltip_text("Tìm kiếm lọc nhanh (Ctrl+F)")
        bar.append(self._search_toggle)

        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.add_css_class("nav-circle-btn")
        refresh_btn.set_tooltip_text("Làm mới (Ctrl+R)")
        refresh_btn.connect("clicked", lambda *_: self.reload(force_reread=True))
        bar.append(refresh_btn)

        self.append(bar)

    def _build_archive_banner(self) -> None:
        self._archive_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._archive_banner.add_css_class("archive-banner")
        self._archive_banner.set_visible(False)

        self._archive_icon = Gtk.Image.new_from_icon_name("package-x-generic-symbolic")
        self._archive_icon.add_css_class("accent")
        self._archive_banner_lbl = Gtk.Label(xalign=0.0)
        self._archive_banner_lbl.set_hexpand(True)
        self._archive_banner_lbl.set_ellipsize(3)

        self._archive_ro_lbl = Gtk.Label()
        self._archive_ro_lbl.add_css_class("badge-pill")

        close_arc_btn = Gtk.Button(label="Thoát tệp nén")
        close_arc_btn.add_css_class("flat")
        close_arc_btn.add_css_class("caption")
        close_arc_btn.connect("clicked", lambda *_: self.exit_archive())

        self._archive_banner.append(self._archive_icon)
        self._archive_banner.append(self._archive_banner_lbl)
        self._archive_banner.append(self._archive_ro_lbl)
        self._archive_banner.append(close_arc_btn)
        self.append(self._archive_banner)

    def _build_search_bar(self) -> None:
        self._search_bar = Gtk.SearchBar()
        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_hexpand(True)
        self._search_entry.set_placeholder_text("Lọc tên tệp hoặc thư mục...")
        self._search_entry.connect("search-changed", self._on_search_changed)
        self._search_bar.set_child(self._search_entry)
        self._search_bar.connect_entry(self._search_entry)
        self._search_toggle.bind_property(
            "active",
            self._search_bar,
            "search-mode-enabled",
            GObject.BindingFlags.BIDIRECTIONAL,
        )
        self.append(self._search_bar)

    def _build_column_view(self) -> None:
        self._store = Gio.ListStore.new(FileItem)

        self._filter = Gtk.CustomFilter.new(self._filter_func, None)
        self._filter_model = Gtk.FilterListModel.new(self._store, self._filter)

        self._column_view = Gtk.ColumnView()
        self._column_view.add_css_class("arc7-column-view")
        self._column_view.set_show_column_separators(False)
        self._column_view.set_show_row_separators(False)
        self._column_view.set_single_click_activate(False)
        self._column_view.connect("activate", self._on_item_activate)

        self._sort_model = Gtk.SortListModel.new(self._filter_model, self._column_view.get_sorter())
        self._selection = Gtk.MultiSelection.new(self._sort_model)
        self._selection.connect("selection-changed", lambda *_: self._on_state_changed(self))
        self._column_view.set_model(self._selection)

        # Columns (thứ tự đồng bộ với Luciole: Tên | Loại | Kích thước | Sau nén | Tỷ lệ | Ngày sửa)
        self._add_name_column()
        self._add_text_column(
            "Loại",
            lambda item: item.type_display,
            lambda a, b: (a.type_display.lower() > b.type_display.lower())
            - (a.type_display.lower() < b.type_display.lower()),
            align=0.0,
            css_class="cell-dim",
            fixed_width=130,
        )
        self._add_text_column(
            "Kích thước",
            lambda item: item.size_display,
            lambda a, b: (a.size > b.size) - (a.size < b.size),
            align=1.0,
            css_class="cell-mono",
            fixed_width=105,
        )
        self._packed_col = self._add_text_column(
            "Sau nén",
            lambda item: item.packed_display,
            lambda a, b: (a.packed_size > b.packed_size) - (a.packed_size < b.packed_size),
            align=1.0,
            css_class="cell-mono",
            fixed_width=100,
        )
        self._add_ratio_column()
        self._add_text_column(
            "Ngày sửa",
            lambda item: item.modified,
            lambda a, b: (a.modified_sort > b.modified_sort) - (a.modified_sort < b.modified_sort),
            align=0.0,
            css_class="cell-dim",
            fixed_width=142,
        )

        # Empty state stack
        self._view_stack = Gtk.Stack()
        self._view_stack.set_vexpand(True)
        self._view_stack.set_hexpand(True)

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        scroller.set_child(self._column_view)
        self._view_stack.add_named(scroller, "list")

        empty_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        empty_box.set_valign(Gtk.Align.CENTER)
        empty_box.set_halign(Gtk.Align.CENTER)
        empty_icon = Gtk.Image.new_from_icon_name("folder-open-symbolic")
        empty_icon.set_pixel_size(48)
        empty_icon.add_css_class("dim-label")
        self._empty_lbl = Gtk.Label(label="Thư mục trống")
        self._empty_lbl.add_css_class("title-4")
        self._empty_lbl.add_css_class("dim-label")
        empty_box.append(empty_icon)
        empty_box.append(self._empty_lbl)
        self._view_stack.add_named(empty_box, "empty")

        self.append(self._view_stack)

    def _add_name_column(self) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()

        def setup(_f: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            box.set_margin_start(6)
            box.set_margin_end(4)
            icon = Gtk.Image()
            icon.set_pixel_size(22)
            lbl = Gtk.Label(xalign=0.0)
            lbl.set_ellipsize(3)
            lbl.set_hexpand(True)
            lock_icon = Gtk.Image.new_from_icon_name("changes-prevent-symbolic")
            lock_icon.set_pixel_size(12)
            lock_icon.add_css_class("warning")
            lock_icon.set_tooltip_text("Mục được mã hóa")
            box.append(icon)
            box.append(lbl)
            box.append(lock_icon)
            list_item.set_child(box)

        def bind(_f: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            item: FileItem = list_item.get_item()
            box: Gtk.Box = list_item.get_child()
            icon = box.get_first_child()
            lbl = icon.get_next_sibling()
            lock_icon = lbl.get_next_sibling()

            if item.gicon is not None:
                icon.set_from_gicon(item.gicon)
            else:
                icon.set_from_icon_name(item.icon_name)
            lbl.set_text(item.name)
            lock_icon.set_visible(item.encrypted)

        factory.connect("setup", setup)
        factory.connect("bind", bind)

        col = Gtk.ColumnViewColumn(title="Tên", factory=factory)
        col.set_expand(True)
        col.set_resizable(True)
        sorter = Gtk.CustomSorter.new(self._sort_by_name, None)
        col.set_sorter(sorter)
        self._column_view.append_column(col)
        return col

    def _add_text_column(
        self,
        title: str,
        getter: Callable[[FileItem], str],
        cmp_fn: Callable[[FileItem, FileItem], int],
        *,
        align: float = 0.0,
        css_class: str = "",
        fixed_width: int = 100,
    ) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()

        def setup(_f: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            lbl = Gtk.Label(xalign=align)
            lbl.set_margin_start(6)
            lbl.set_margin_end(6)
            lbl.set_ellipsize(3)
            if css_class:
                lbl.add_css_class(css_class)
            list_item.set_child(lbl)

        def bind(_f: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            item: FileItem = list_item.get_item()
            lbl: Gtk.Label = list_item.get_child()
            lbl.set_text(getter(item))

        factory.connect("setup", setup)
        factory.connect("bind", bind)

        col = Gtk.ColumnViewColumn(title=title, factory=factory)
        col.set_fixed_width(fixed_width)
        col.set_resizable(True)

        def sorter_cb(a: FileItem, b: FileItem, _data: object) -> int:
            if a.is_dir != b.is_dir:
                return -1 if a.is_dir else 1
            return cmp_fn(a, b)

        col.set_sorter(Gtk.CustomSorter.new(sorter_cb, None))
        self._column_view.append_column(col)
        return col

    def _add_ratio_column(self) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()

        def setup(_f: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            box.set_halign(Gtk.Align.END)
            box.set_margin_start(4)
            box.set_margin_end(6)
            lbl = Gtk.Label()
            box.append(lbl)
            list_item.set_child(box)

        def bind(_f: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            item: FileItem = list_item.get_item()
            box: Gtk.Box = list_item.get_child()
            lbl: Gtk.Label = box.get_first_child()
            txt = item.ratio_display
            lbl.set_text(txt)
            lbl.remove_css_class("ratio-pill")
            lbl.remove_css_class("ratio-pill-warn")
            lbl.remove_css_class("cell-dim")
            if txt.startswith("-"):
                lbl.add_css_class("ratio-pill")
            elif txt.startswith("+"):
                lbl.add_css_class("ratio-pill")
                lbl.add_css_class("ratio-pill-warn")
            else:
                lbl.add_css_class("cell-dim")

        factory.connect("setup", setup)
        factory.connect("bind", bind)

        col = Gtk.ColumnViewColumn(title="Tỷ lệ", factory=factory)
        col.set_fixed_width(82)
        col.set_resizable(True)
        col.set_sorter(
            Gtk.CustomSorter.new(
                lambda a, b, _d: (a.ratio_sort > b.ratio_sort) - (a.ratio_sort < b.ratio_sort),
                None,
            )
        )
        self._ratio_col = col
        self._column_view.append_column(col)
        return col

    def _sort_by_name(self, a: FileItem, b: FileItem, _data: object) -> int:
        if a.is_dir != b.is_dir:
            return -1 if a.is_dir else 1
        na, nb = a.name.lower(), b.name.lower()
        return (na > nb) - (na < nb)

    def _filter_func(self, item: FileItem, _data: object) -> bool:
        if not self._search_text:
            return True
        return self._search_text in item.name.lower()

    def _setup_drop_target(self) -> None:
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

    def _on_drop(self, _target: Gtk.DropTarget, value: Gdk.FileList, _x: float, _y: float) -> bool:
        self._on_focus(self)
        files = value.get_files()
        paths = [f.get_path() for f in files if f.get_path()]
        if not paths:
            return False
        self._on_files_dropped(self, paths)
        return True

    def _setup_context_menu(self) -> None:
        self._ctx_popover = Gtk.PopoverMenu()
        self._ctx_popover.set_parent(self._column_view)
        self._ctx_popover.set_has_arrow(False)

        self._ctx_group = Gio.SimpleActionGroup()
        self._column_view.insert_action_group("pane", self._ctx_group)

        for action_name in (
            "open",
            "compress",
            "extract_here",
            "extract_sub",
            "extract_to",
            "add_files",
            "rename",
            "delete",
            "test",
            "hash",
            "properties",
        ):
            act = Gio.SimpleAction.new(action_name, None)
            act.connect(
                "activate",
                lambda _a, _p, name=action_name: self._on_context_action(
                    name, self, self.get_selected_items()
                ),
            )
            self._ctx_group.add_action(act)

        rclick = Gtk.GestureClick(button=3)
        rclick.connect("pressed", self._on_right_click)
        self._column_view.add_controller(rclick)

    def _on_right_click(self, _gesture: Gtk.GestureClick, _n: int, x: float, y: float) -> None:
        self._on_focus(self)
        menu = Gio.Menu()
        selected = self.get_selected_items()

        if self.location.is_archive:
            sec1 = Gio.Menu()
            if len(selected) == 1:
                sec1.append("Mở / Xem nhanh", "pane.open")
            sec1.append("Giải nén tại đây", "pane.extract_here")
            sec1.append("Giải nén vào thư mục con", "pane.extract_sub")
            sec1.append("Giải nén tới...", "pane.extract_to")
            menu.append_section(None, sec1)

            if self.location.archive_path and is_writable_archive(self.location.archive_path):
                sec2 = Gio.Menu()
                sec2.append("Thêm tệp vào archive...", "pane.add_files")
                if len(selected) == 1:
                    sec2.append("Đổi tên mục", "pane.rename")
                if selected:
                    sec2.append("Xóa mục đã chọn", "pane.delete")
                menu.append_section(None, sec2)

            sec3 = Gio.Menu()
            sec3.append("Kiểm tra toàn vẹn (Test)", "pane.test")
            sec3.append("Thuộc tính tệp nén", "pane.properties")
            menu.append_section(None, sec3)
        else:
            sec1 = Gio.Menu()
            if len(selected) == 1:
                sec1.append("Mở", "pane.open")
            if selected:
                sec1.append("Nén thành tệp nén...", "pane.compress")
                if any(i.is_archive for i in selected):
                    sec1.append("Giải nén tại đây", "pane.extract_here")
                    sec1.append("Giải nén vào thư mục con", "pane.extract_sub")
                    sec1.append("Giải nén tới...", "pane.extract_to")
                    sec1.append("Kiểm tra toàn vẹn (Test)", "pane.test")
                if any(not i.is_dir for i in selected):
                    sec1.append("Tính mã kiểm tra (Hash)", "pane.hash")
            menu.append_section(None, sec1)

            if selected:
                sec2 = Gio.Menu()
                if len(selected) == 1:
                    sec2.append("Đổi tên", "pane.rename")
                sec2.append("Xóa", "pane.delete")
                sec2.append("Thuộc tính", "pane.properties")
                menu.append_section(None, sec2)

        self._ctx_popover.set_menu_model(menu)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        self._ctx_popover.set_pointing_to(rect)
        self._ctx_popover.popup()

    # ── Navigation & State ───────────────────────────────────────────────────

    def set_active(self, active: bool, *, dual_mode: bool = False) -> None:
        self.remove_css_class("active-pane-dual")
        if active and dual_mode:
            self.add_css_class("active-pane-dual")

    def set_compact_header_visible(self, visible: bool) -> None:
        self._toolbar.set_visible(visible)

    @property
    def can_go_back(self) -> bool:
        return bool(self._back_stack)

    @property
    def can_go_forward(self) -> bool:
        return bool(self._forward_stack)

    @property
    def can_go_up(self) -> bool:
        return self.location.parent() is not None

    def get_search_query(self) -> str:
        return self._search_text

    def set_search_query(self, query: str) -> None:
        norm = query.strip().lower()
        if norm != self._search_text:
            self._search_text = norm
            self._filter.changed(Gtk.FilterChange.DIFFERENT)
            self._update_empty_state()
            self._on_state_changed(self)

    def navigate_location(self, loc: PaneLocation, *, push_history: bool = True) -> None:
        self._navigate_to(loc, push_history=push_history)

    def toggle_path_entry(self) -> None:
        cur = self._path_stack.get_visible_child_name()
        if cur == "crumbs":
            self._path_entry.set_text(self.location.display_path)
            self._path_stack.set_visible_child_name("entry")
            self._path_entry.grab_focus()
            self._path_entry.select_region(0, -1)
        else:
            self._path_stack.set_visible_child_name("crumbs")

    def focus_search(self) -> None:
        self._search_toggle.set_active(True)
        self._search_entry.grab_focus()

    def _on_path_entry_activate(self, entry: Gtk.Entry) -> None:
        raw = entry.get_text().strip()
        self._path_stack.set_visible_child_name("crumbs")
        if not raw:
            return
        expanded = os.path.expanduser(raw)
        if os.path.isdir(expanded):
            self.navigate_local(expanded)
        elif os.path.isfile(expanded) and is_archive_path(expanded):
            self.open_archive(expanded)
        else:
            self._show_error(f"Đường dẫn không tồn tại: {raw}")

    def _on_path_entry_key(self, _ctrl: Gtk.EventControllerKey, keyval: int, _kc: int, _state: Gdk.ModifierType) -> bool:
        if keyval == Gdk.KEY_Escape:
            self._path_stack.set_visible_child_name("crumbs")
            return True
        return False

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_text = entry.get_text().strip().lower()
        self._filter.changed(Gtk.FilterChange.DIFFERENT)
        self._update_empty_state()
        self._on_state_changed(self)

    def _update_nav_buttons(self) -> None:
        self._back_btn.set_sensitive(bool(self._back_stack))
        self._fwd_btn.set_sensitive(bool(self._forward_stack))
        self._up_btn.set_sensitive(self.location.parent() is not None)

    def _rebuild_breadcrumbs(self) -> None:
        while (child := self._crumb_box.get_first_child()) is not None:
            self._crumb_box.remove(child)

        crumbs = get_breadcrumbs(self.location)
        for idx, (label, loc, is_arc_root) in enumerate(crumbs):
            if idx > 0:
                sep = Gtk.Label(label="›")
                sep.add_css_class("crumb-sep")
                self._crumb_box.append(sep)
            btn = Gtk.Button(label=label)
            btn.add_css_class("flat")
            btn.add_css_class("crumb-button")
            if is_arc_root:
                btn.add_css_class("archive-crumb")
            target = loc
            btn.connect("clicked", lambda *_, l=target: self._navigate_to(l, push_history=True))
            self._crumb_box.append(btn)

    def _update_archive_banner(self) -> None:
        if self.location.is_archive and self.location.archive_path:
            arc_name = os.path.basename(self.location.archive_path)
            writable = is_writable_archive(self.location.archive_path)
            self._archive_banner_lbl.set_text(f"Đang duyệt bên trong: {arc_name}")
            if self.archive_info and self.archive_info.encrypted_headers:
                self._archive_icon.set_from_icon_name("changes-prevent-symbolic")
            else:
                self._archive_icon.set_from_icon_name("package-x-generic-symbolic")
            self._archive_ro_lbl.set_text("Có thể sửa" if writable else "Chỉ đọc")
            self._archive_ro_lbl.remove_css_class("badge-solid")
            self._archive_ro_lbl.remove_css_class("badge-locked")
            self._archive_ro_lbl.add_css_class("badge-solid" if writable else "badge-locked")
            self._archive_banner.set_visible(True)
            self._packed_col.set_visible(True)
            self._ratio_col.set_visible(True)
        else:
            self._archive_banner.set_visible(False)
            self._packed_col.set_visible(False)
            self._ratio_col.set_visible(False)

    def _update_empty_state(self) -> None:
        n = self._filter_model.get_n_items()
        if n == 0:
            self._empty_lbl.set_text("Không tìm thấy mục phù hợp" if self._search_text else "Thư mục trống")
            self._view_stack.set_visible_child_name("empty")
        else:
            self._view_stack.set_visible_child_name("list")

    def _push_history(self, prev: PaneLocation) -> None:
        if prev != self.location:
            self._back_stack.append(prev)
            if len(self._back_stack) > 50:
                self._back_stack.pop(0)
            self._forward_stack.clear()

    def navigate_local(self, path: str, *, push_history: bool = True) -> None:
        abs_path = os.path.abspath(path)
        if not os.path.isdir(abs_path):
            self._show_error(f"Không phải thư mục hợp lệ: {path}")
            return
        new_loc = PaneLocation(kind="local", local_dir=abs_path)
        self._navigate_to(new_loc, push_history=push_history)

    def open_archive(
        self,
        archive_path: str,
        *,
        inner_dir: str = "",
        password: Optional[str] = None,
        push_history: bool = True,
        retry_error: bool = False,
    ) -> None:
        abs_arc = os.path.abspath(archive_path)
        if not os.path.isfile(abs_arc):
            self._show_error(f"Không tìm thấy tệp nén: {archive_path}")
            return

        pw = password if password is not None else self._get_cached_password(abs_arc)
        try:
            info, entries = list_archive(abs_arc, password=pw or None)
        except PasswordRequiredError:
            err_msg = "Mật khẩu không đúng. Vui lòng thử lại." if retry_error else ""
            self._on_request_password(
                abs_arc,
                err_msg,
                lambda entered_pw: (
                    self._set_cached_password(abs_arc, entered_pw),
                    self.open_archive(
                        abs_arc,
                        inner_dir=inner_dir,
                        password=entered_pw,
                        push_history=push_history,
                        retry_error=True,
                    ),
                ),
            )
            return
        except SevenZError as exc:
            self._show_error(f"Không thể mở tệp nén: {exc}")
            return

        prev = self.location
        self.archive_info = info
        self.archive_tree = ArchiveTree(entries)
        self.location = PaneLocation(
            kind="archive",
            local_dir=os.path.dirname(abs_arc) or "/",
            archive_path=abs_arc,
            inner_dir=inner_dir,
        )
        if push_history:
            self._push_history(prev)
        self._on_archive_opened(abs_arc)
        self._populate_current()

    def _navigate_to(self, loc: PaneLocation, *, push_history: bool = True) -> None:
        if loc.is_archive and loc.archive_path:
            if (
                self.location.is_archive
                and self.location.archive_path == loc.archive_path
                and self.archive_tree is not None
            ):
                prev = self.location
                self.location = loc
                if push_history:
                    self._push_history(prev)
                self._populate_current()
            else:
                self.open_archive(loc.archive_path, inner_dir=loc.inner_dir, push_history=push_history)
            return

        prev = self.location
        self.location = loc
        self.archive_info = None
        self.archive_tree = None
        if push_history:
            self._push_history(prev)
        self._populate_current()

    def go_back(self) -> None:
        if not self._back_stack:
            return
        target = self._back_stack.pop()
        self._forward_stack.append(self.location)
        self._navigate_to(target, push_history=False)

    def go_forward(self) -> None:
        if not self._forward_stack:
            return
        target = self._forward_stack.pop()
        self._back_stack.append(self.location)
        self._navigate_to(target, push_history=False)

    def go_up(self) -> None:
        parent = self.location.parent()
        if parent is not None:
            self._navigate_to(parent, push_history=True)

    def exit_archive(self) -> None:
        if self.location.is_archive and self.location.archive_path:
            self.navigate_local(os.path.dirname(self.location.archive_path) or "/")

    def reload(self, *, force_reread: bool = False) -> None:
        if self.location.is_archive and self.location.archive_path:
            if force_reread or self.archive_tree is None:
                self.open_archive(
                    self.location.archive_path,
                    inner_dir=self.location.inner_dir,
                    push_history=False,
                )
                return
        self._populate_current()

    def _populate_current(self) -> None:
        items: list[FileItem] = []
        try:
            if self.location.is_archive and self.location.archive_path and self.archive_tree is not None:
                items = build_archive_items(
                    self.location.archive_path,
                    self.archive_tree,
                    self.location.inner_dir,
                )
            else:
                items = list_local_dir(self.location.local_dir, show_hidden=self.show_hidden)
        except OSError as exc:
            self._show_error(f"Không thể đọc thư mục: {exc}")

        self._store.remove_all()
        if items:
            self._store.splice(0, 0, items)

        self._update_nav_buttons()
        self._rebuild_breadcrumbs()
        self._update_archive_banner()
        self._update_empty_state()
        self._on_state_changed(self)

    def _on_item_activate(self, _view: Gtk.ColumnView, position: int) -> None:
        item: Optional[FileItem] = self._selection.get_item(position)
        if item is None:
            return
        self.activate_item(item)

    def activate_item(self, item: FileItem) -> None:
        if self.location.is_archive and self.location.archive_path:
            if item.is_dir:
                self._navigate_to(
                    PaneLocation(
                        kind="archive",
                        local_dir=self.location.local_dir,
                        archive_path=self.location.archive_path,
                        inner_dir=item.internal_path,
                    ),
                    push_history=True,
                )
            else:
                pw = self._get_cached_password(self.location.archive_path)
                self._on_open_archive_file(self.location.archive_path, item.internal_path, pw)
            return

        if item.is_dir:
            self.navigate_local(item.full_path)
        elif item.is_archive:
            self.open_archive(item.full_path)
        else:
            uri = Path(item.full_path).as_uri()
            try:
                Gio.AppInfo.launch_default_for_uri(uri, None)
            except GLib.Error as exc:
                self._show_error(f"Không thể mở tệp: {exc.message}")

    def get_selected_items(self) -> list[FileItem]:
        bitset = self._selection.get_selection()
        selected: list[FileItem] = []
        size = bitset.get_size()
        for i in range(size):
            pos = bitset.get_nth(i)
            item = self._selection.get_item(pos)
            if item is not None:
                selected.append(item)
        return selected

    def get_item_count(self) -> int:
        return self._filter_model.get_n_items()

    def set_show_hidden(self, show: bool) -> None:
        if self.show_hidden != show:
            self.show_hidden = show
            if not self.location.is_archive:
                self._populate_current()
