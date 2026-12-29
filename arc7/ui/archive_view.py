"""Chế độ làm việc bên trong 1 tab tệp nén (hỗ trợ Nested Archive, tìm kiếm toàn cục & Preview trực tiếp)."""

from __future__ import annotations

import os
import shutil
import tempfile
from typing import Callable, Optional

from gi.repository import Gdk, Gio, Gtk

from arc7.core.formatting import format_size, is_archive_path, is_writable_archive
from arc7.core.models import ArchiveInfo, FileItem
from arc7.core.sevenz_engine import PasswordRequiredError, SevenZError, extract_single_member, list_archive
from arc7.core.vfs import (
    ArchiveTree,
    build_archive_items,
    build_archive_search_items,
    get_archive_only_breadcrumbs,
)
from arc7.ui.archive_sidebar import ArchiveSidebar
from arc7.ui.preview_panel import PreviewPanel


class ArchiveTabView(Gtk.Box):
    """Một tab chuyên dụng để duyệt, tìm kiếm, xem trước và chỉnh sửa tệp nén."""

    def __init__(
        self,
        *,
        archive_path: str,
        info: ArchiveInfo,
        tree: ArchiveTree,
        password: str,
        on_state_changed: Callable[["ArchiveTabView"], None],
        on_request_password: Callable[[str, str, Callable[[str], None]], None],
        on_open_external_member: Callable[[str, str, str], None],
        on_context_action: Callable[[str, "ArchiveTabView", list[FileItem]], None],
        on_drop_paths: Callable[["ArchiveTabView", list[str]], None],
        show_toast: Callable[[str], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.set_vexpand(True)
        self.set_hexpand(True)

        self.root_archive_path = os.path.abspath(archive_path)
        self.archive_path = os.path.abspath(archive_path)
        self.display_name = os.path.basename(archive_path)
        self.info = info
        self.tree = tree
        self.password = password
        self.inner_dir = ""
        self._search_query = ""
        self._temp_dir = tempfile.mkdtemp(prefix="arc7_tab_")

        # Stack of parent archives when browsing nested archives:
        # (archive_path, display_name, info, tree, password, inner_dir)
        self.nested_stack: list[tuple[str, str, ArchiveInfo, ArchiveTree, str, str]] = []

        self._on_state_changed = on_state_changed
        self._on_request_password = on_request_password
        self._on_open_external_member = on_open_external_member
        self._on_context_action = on_context_action
        self._on_drop_paths = on_drop_paths
        self._show_toast = show_toast

        # 1. Left Archive Tree + Stats Sidebar
        self.sidebar = ArchiveSidebar(on_select_dir=self.navigate_to)
        self.append(self.sidebar)

        # 2. Center column (archive nav strip + ColumnView + minimal status bar)
        center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        center.set_hexpand(True)
        center.set_vexpand(True)
        self.append(center)

        self._build_nav_strip(center)
        self._build_column_view(center)
        self._build_status_bar(center)

        # 3. Right direct Preview Panel
        self.preview_panel = PreviewPanel(
            on_close=lambda: self._on_context_action("toggle_preview", self, []),
            on_primary_action=self._preview_primary,
            on_secondary_action=lambda: self._on_context_action("extract_dialog", self, self.get_selected_items()),
            on_show_properties=lambda: self._on_context_action("properties", self, self.get_selected_items()),
        )
        self.append(self.preview_panel)

        self._setup_context_menu()
        self._setup_drop_target()

        self._refresh_all()

    @property
    def is_nested(self) -> bool:
        return bool(self.nested_stack)

    @property
    def is_writable(self) -> bool:
        return (not self.is_nested) and is_writable_archive(self.archive_path)

    def cleanup(self) -> None:
        try:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
        except OSError:
            pass

    # ── UI Build ─────────────────────────────────────────────────────────────

    def _build_nav_strip(self, parent: Gtk.Box) -> None:
        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        strip.add_css_class("archive-nav-strip")

        self._up_btn = Gtk.Button.new_from_icon_name("go-up-symbolic")
        self._up_btn.add_css_class("circular")
        self._up_btn.add_css_class("nav-circle-btn")
        self._up_btn.set_tooltip_text("Lên thư mục cha / Gói cha (Alt+Up)")
        self._up_btn.connect("clicked", lambda *_: self.go_up())
        strip.append(self._up_btn)

        # Archive-only breadcrumb pill
        pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        pill.add_css_class("luciole-pill-bar")
        pill.set_hexpand(True)
        crumb_scroll = Gtk.ScrolledWindow()
        crumb_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        crumb_scroll.set_hexpand(True)
        self._crumb_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self._crumb_box.add_css_class("breadcrumb-box")
        crumb_scroll.set_child(self._crumb_box)
        pill.append(crumb_scroll)
        strip.append(pill)

        # Global recursive archive search pill
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.add_css_class("luciole-pill-search")
        self.search_entry.set_placeholder_text("Tìm trong toàn bộ gói nén...")
        self.search_entry.set_size_request(220, -1)
        self.search_entry.set_search_delay(80)
        self.search_entry.connect("search-changed", self._on_search_changed)
        strip.append(self.search_entry)

        parent.append(strip)

    def _build_column_view(self, parent: Gtk.Box) -> None:
        self._store = Gio.ListStore.new(FileItem)
        self._column_view = Gtk.ColumnView()
        self._column_view.add_css_class("arc7-column-view")
        self._column_view.set_show_column_separators(False)
        self._column_view.set_show_row_separators(False)
        self._column_view.connect("activate", self._on_item_activate)

        self._sort_model = Gtk.SortListModel.new(self._store, self._column_view.get_sorter())
        self._selection = Gtk.MultiSelection.new(self._sort_model)
        self._selection.connect("selection-changed", lambda *_: self._update_selection_views())
        self._column_view.set_model(self._selection)

        self._add_name_column()
        self._add_text_column(
            "Kích thước",
            lambda i: i.size_display,
            lambda a, b: (a.size > b.size) - (a.size < b.size),
            align=1.0,
            css_class="cell-mono",
            fixed_width=102,
        )
        self._add_text_column(
            "Sau nén",
            lambda i: i.packed_display,
            lambda a, b: (a.packed_size > b.packed_size) - (a.packed_size < b.packed_size),
            align=1.0,
            css_class="cell-mono",
            fixed_width=96,
        )
        self._add_ratio_column()
        self._add_text_column(
            "Ngày sửa",
            lambda i: i.modified,
            lambda a, b: (a.modified_sort > b.modified_sort) - (a.modified_sort < b.modified_sort),
            align=0.0,
            css_class="cell-dim",
            fixed_width=136,
        )
        self._type_col = self._add_text_column(
            "Loại",
            lambda i: i.type_display,
            lambda a, b: (a.type_display.lower() > b.type_display.lower()) - (a.type_display.lower() < b.type_display.lower()),
            align=0.0,
            css_class="cell-dim",
            fixed_width=135,
        )

        self._view_stack = Gtk.Stack()
        self._view_stack.set_vexpand(True)
        self._view_stack.set_hexpand(True)

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        scroller.set_child(self._column_view)
        self._view_stack.add_named(scroller, "list")

        empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        empty.set_halign(Gtk.Align.CENTER)
        empty.set_valign(Gtk.Align.CENTER)
        e_icon = Gtk.Image.new_from_icon_name("folder-open-symbolic")
        e_icon.set_pixel_size(48)
        e_icon.add_css_class("dim-label")
        self._empty_lbl = Gtk.Label(label="Thư mục trong gói nén trống")
        self._empty_lbl.add_css_class("title-4")
        self._empty_lbl.add_css_class("dim-label")
        empty.append(e_icon)
        empty.append(self._empty_lbl)
        self._view_stack.add_named(empty, "empty")

        parent.append(self._view_stack)

    def _build_status_bar(self, parent: Gtk.Box) -> None:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.add_css_class("inspector-bar")
        self._status_lbl = Gtk.Label(label="0 mục", xalign=0.0)
        self._status_lbl.set_hexpand(True)
        bar.append(self._status_lbl)

        self._mode_hint = Gtk.Label(label="", xalign=1.0)
        self._mode_hint.add_css_class("dim-label")
        bar.append(self._mode_hint)
        parent.append(bar)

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
            lock = Gtk.Image.new_from_icon_name("changes-prevent-symbolic")
            lock.set_pixel_size(12)
            lock.add_css_class("warning")
            lock.set_tooltip_text("Mục được mã hóa")
            box.append(icon)
            box.append(lbl)
            box.append(lock)
            list_item.set_child(box)

        def bind(_f: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            item: FileItem = list_item.get_item()
            box: Gtk.Box = list_item.get_child()
            icon = box.get_first_child()
            lbl = icon.get_next_sibling()
            lock = lbl.get_next_sibling()
            if item.gicon is not None:
                icon.set_from_gicon(item.gicon)
            else:
                icon.set_from_icon_name(item.icon_name)
            lbl.set_text(item.name)
            lock.set_visible(item.encrypted)

        factory.connect("setup", setup)
        factory.connect("bind", bind)

        col = Gtk.ColumnViewColumn(title="Tên", factory=factory)
        col.set_expand(True)
        col.set_resizable(True)

        def cmp_name(a: FileItem, b: FileItem, _d: object) -> int:
            if a.is_dir != b.is_dir:
                return -1 if a.is_dir else 1
            na, nb = a.name.lower(), b.name.lower()
            return (na > nb) - (na < nb)

        col.set_sorter(Gtk.CustomSorter.new(cmp_name, None))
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
            list_item.get_child().set_text(getter(item))

        factory.connect("setup", setup)
        factory.connect("bind", bind)
        col = Gtk.ColumnViewColumn(title=title, factory=factory)
        col.set_fixed_width(fixed_width)
        col.set_resizable(True)
        col.set_sorter(
            Gtk.CustomSorter.new(
                lambda a, b, _d: (-1 if a.is_dir else 1) if a.is_dir != b.is_dir else cmp_fn(a, b),
                None,
            )
        )
        self._column_view.append_column(col)
        return col

    def _add_ratio_column(self) -> None:
        factory = Gtk.SignalListItemFactory()

        def setup(_f: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            box.set_halign(Gtk.Align.END)
            box.set_margin_start(4)
            box.set_margin_end(6)
            box.append(Gtk.Label())
            list_item.set_child(box)

        def bind(_f: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            item: FileItem = list_item.get_item()
            lbl: Gtk.Label = list_item.get_child().get_first_child()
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
        self._column_view.append_column(col)

    def _setup_context_menu(self) -> None:
        self._ctx_popover = Gtk.PopoverMenu()
        self._ctx_popover.set_parent(self._column_view)
        self._ctx_popover.set_has_arrow(False)

        group = Gio.SimpleActionGroup()
        self._column_view.insert_action_group("arc", group)
        for name in (
            "open",
            "smart_extract",
            "extract_here",
            "extract_sub",
            "extract_dialog",
            "add_files",
            "rename",
            "delete",
            "test",
            "hash",
            "properties",
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect(
                "activate",
                lambda _a, _p, n=name: self._dispatch_ctx(n),
            )
            group.add_action(act)

        rclick = Gtk.GestureClick(button=3)
        rclick.connect("pressed", self._on_right_click)
        self._column_view.add_controller(rclick)

    def _dispatch_ctx(self, name: str) -> None:
        sel = self.get_selected_items()
        if name == "open" and len(sel) == 1:
            self.activate_item(sel[0])
            return
        self._on_context_action(name, self, sel)

    def _on_right_click(self, _g: Gtk.GestureClick, _n: int, x: float, y: float) -> None:
        sel = self.get_selected_items()
        menu = Gio.Menu()
        s1 = Gio.Menu()
        if len(sel) == 1:
            lbl = "Mở thư mục" if sel[0].is_dir else ("Mở gói lồng" if sel[0].is_archive else "Mở bằng ứng dụng ngoài")
            s1.append(lbl, "arc.open")
        s1.append("Giải nén thông minh (Smart Extract)", "arc.smart_extract")
        s1.append("Giải nén tại đây", "arc.extract_here")
        s1.append("Giải nén vào thư mục con", "arc.extract_sub")
        s1.append("Giải nén tới...", "arc.extract_dialog")
        menu.append_section(None, s1)

        if self.is_writable:
            s2 = Gio.Menu()
            s2.append("Thêm tệp vào vị trí này...", "arc.add_files")
            if len(sel) == 1:
                s2.append("Đổi tên mục", "arc.rename")
            if sel:
                s2.append("Xóa mục đã chọn", "arc.delete")
            menu.append_section(None, s2)

        s3 = Gio.Menu()
        s3.append("Kiểm tra toàn vẹn (7z t)", "arc.test")
        s3.append("Tính mã Hash gói nén", "arc.hash")
        s3.append("Thuộc tính gói nén", "arc.properties")
        menu.append_section(None, s3)

        self._ctx_popover.set_menu_model(menu)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self._ctx_popover.set_pointing_to(rect)
        self._ctx_popover.popup()

    def _setup_drop_target(self) -> None:
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

    def _on_drop(self, _target: Gtk.DropTarget, value: Gdk.FileList, _x: float, _y: float) -> bool:
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if not paths:
            return False
        self._on_drop_paths(self, paths)
        return True

    # ── Navigation, Nested Archives & Search ─────────────────────────────────

    def _refresh_all(self) -> None:
        self.preview_panel.set_archive_context(self.archive_path, self.password, self._temp_dir)
        self.sidebar.update(
            archive_path=self.archive_path,
            info=self.info,
            tree=self.tree,
            active_dir=self.inner_dir,
            is_nested=self.is_nested,
        )
        self._populate_items()
        self._rebuild_breadcrumbs()
        self._up_btn.set_sensitive(bool(self.inner_dir) or self.is_nested)
        self._on_state_changed(self)

    def reload_archive(self, *, password: Optional[str] = None) -> None:
        pw = self.password if password is None else password
        try:
            info, entries = list_archive(self.archive_path, password=pw or None)
        except SevenZError as exc:
            self._show_toast(f"Không thể làm mới gói nén: {exc}")
            return
        self.info = info
        self.tree = ArchiveTree(entries)
        self.password = pw
        self._refresh_all()

    def navigate_to(self, inner_dir: str) -> None:
        norm = inner_dir.strip("/")
        self.inner_dir = norm
        if self._search_query:
            self._search_query = ""
            self.search_entry.set_text("")
        self.sidebar.set_active_dir(norm)
        self._populate_items()
        self._rebuild_breadcrumbs()
        self._up_btn.set_sensitive(bool(self.inner_dir) or self.is_nested)
        self._on_state_changed(self)

    def go_up(self) -> None:
        if self._search_query:
            self.search_entry.set_text("")
            self._search_query = ""
            self._populate_items()
            self._rebuild_breadcrumbs()
            return
        if self.inner_dir:
            parent = self.inner_dir.rsplit("/", 1)[0] if "/" in self.inner_dir else ""
            self.navigate_to(parent)
            return
        if self.nested_stack:
            prev_path, prev_name, prev_info, prev_tree, prev_pw, prev_dir = self.nested_stack.pop()
            self.archive_path = prev_path
            self.display_name = prev_name
            self.info = prev_info
            self.tree = prev_tree
            self.password = prev_pw
            self.inner_dir = prev_dir
            self._refresh_all()

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_query = entry.get_text().strip()
        self._type_col.set_title("Vị trí" if self._search_query else "Loại")
        self._populate_items()

    def _populate_items(self) -> None:
        if self._search_query:
            items = build_archive_search_items(self.archive_path, self.tree, self._search_query)
            self._empty_lbl.set_text("Không tìm thấy mục nào trong toàn bộ gói nén")
        else:
            items = build_archive_items(self.archive_path, self.tree, self.inner_dir)
            self._empty_lbl.set_text("Thư mục trong gói nén trống")

        self._store.remove_all()
        if items:
            self._store.splice(0, 0, items)
            self._view_stack.set_visible_child_name("list")
        else:
            self._view_stack.set_visible_child_name("empty")
        self._update_selection_views()

    def _rebuild_breadcrumbs(self) -> None:
        while (child := self._crumb_box.get_first_child()) is not None:
            self._crumb_box.remove(child)

        # Render parent nested archive chain first
        for depth_idx, (_p, pname, _inf, _tr, _pw, _dir) in enumerate(self.nested_stack):
            if depth_idx > 0:
                sep = Gtk.Label(label="›")
                sep.add_css_class("crumb-sep")
                self._crumb_box.append(sep)
            btn = Gtk.Button(label=pname)
            btn.add_css_class("flat")
            btn.add_css_class("crumb-button")
            btn.add_css_class("archive-crumb")
            target_depth = depth_idx
            btn.connect("clicked", lambda *_, d=target_depth: self._pop_to_depth(d))
            self._crumb_box.append(btn)

        if self.nested_stack:
            sep = Gtk.Label(label="›")
            sep.add_css_class("crumb-sep")
            self._crumb_box.append(sep)

        crumbs = get_archive_only_breadcrumbs(self.display_name, self.inner_dir)
        for idx, (label, target_dir) in enumerate(crumbs):
            if idx > 0:
                sep = Gtk.Label(label="›")
                sep.add_css_class("crumb-sep")
                self._crumb_box.append(sep)
            btn = Gtk.Button(label=label)
            btn.add_css_class("flat")
            btn.add_css_class("crumb-button")
            if idx == 0:
                btn.add_css_class("archive-crumb")
            btn.connect("clicked", lambda *_, d=target_dir: self.navigate_to(d))
            self._crumb_box.append(btn)

    def _pop_to_depth(self, target_depth: int) -> None:
        while len(self.nested_stack) > target_depth:
            prev_path, prev_name, prev_info, prev_tree, prev_pw, prev_dir = self.nested_stack.pop()
            self.archive_path = prev_path
            self.display_name = prev_name
            self.info = prev_info
            self.tree = prev_tree
            self.password = prev_pw
            self.inner_dir = prev_dir
        self._refresh_all()

    def _update_selection_views(self) -> None:
        sel = self.get_selected_items()
        total = self._store.get_n_items()
        if sel:
            sel_size = sum(i.size for i in sel if i.size > 0)
            if sel_size > 0:
                self._status_lbl.set_text(f"{total} mục  •  Đã chọn {len(sel)} mục ({format_size(sel_size)})")
            else:
                self._status_lbl.set_text(f"{total} mục  •  Đã chọn {len(sel)} mục")
        else:
            prefix = "Kết quả tìm kiếm: " if self._search_query else ""
            self._status_lbl.set_text(f"{prefix}{total} mục")

        if self.is_nested:
            self._mode_hint.set_text("Gói nén lồng nhau (Chỉ đọc)")
        elif self.is_writable:
            self._mode_hint.set_text("Có thể thêm / xóa / đổi tên trực tiếp")
        else:
            self._mode_hint.set_text("Định dạng chỉ đọc")

        self.preview_panel.update(
            selected_items=sel,
            archive_info=self.info,
            in_archive=True,
        )
        self._on_state_changed(self)

    def _on_item_activate(self, _view: Gtk.ColumnView, position: int) -> None:
        item: Optional[FileItem] = self._selection.get_item(position)
        if item is not None:
            self.activate_item(item)

    def activate_item(self, item: FileItem) -> None:
        if item.is_dir:
            self.navigate_to(item.internal_path)
            return
        if item.is_archive:
            self.open_nested_archive(item.internal_path)
            return
        self._on_open_external_member(self.archive_path, item.internal_path, self.password)

    def open_nested_archive(self, member_path: str, *, password: Optional[str] = None, retry_err: bool = False) -> None:
        nested_dir = os.path.join(self._temp_dir, f"nested_{len(self.nested_stack)}")
        try:
            extracted = extract_single_member(
                self.archive_path,
                member_path,
                nested_dir,
                password=self.password,
            )
        except SevenZError as exc:
            self._show_toast(f"Không thể mở gói lồng nhau: {exc}")
            return

        try:
            n_info, n_entries = list_archive(extracted, password=password or None)
        except PasswordRequiredError:
            err_msg = "Mật khẩu không đúng. Vui lòng thử lại." if retry_err else ""
            self._on_request_password(
                extracted,
                err_msg,
                lambda pw: self.open_nested_archive(member_path, password=pw, retry_err=True),
            )
            return
        except SevenZError as exc:
            self._show_toast(f"Không thể đọc gói lồng nhau: {exc}")
            return

        self.nested_stack.append(
            (self.archive_path, self.display_name, self.info, self.tree, self.password, self.inner_dir)
        )
        self.archive_path = extracted
        self.display_name = os.path.basename(member_path)
        self.info = n_info
        self.tree = ArchiveTree(n_entries)
        self.password = password or ""
        self.inner_dir = ""
        self._search_query = ""
        self.search_entry.set_text("")
        self._refresh_all()

    def _preview_primary(self) -> None:
        sel = self.get_selected_items()
        if not sel:
            self._on_context_action("test", self, [])
        elif len(sel) == 1:
            self.activate_item(sel[0])

    def get_selected_items(self) -> list[FileItem]:
        bitset = self._selection.get_selection()
        selected: list[FileItem] = []
        for i in range(bitset.get_size()):
            item = self._selection.get_item(bitset.get_nth(i))
            if item is not None:
                selected.append(item)
        return selected

    def set_sidebar_visible(self, visible: bool) -> None:
        self.sidebar.set_visible(visible)

    def set_preview_visible(self, visible: bool) -> None:
        self.preview_panel.set_visible(visible)

    def focus_search(self) -> None:
        self.search_entry.grab_focus()
        self.search_entry.select_region(0, -1)
