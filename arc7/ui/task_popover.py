"""Popover hàng đợi tác vụ nền với thanh tiến trình trực tiếp và xem log."""

from __future__ import annotations

from gi.repository import Gtk

from arc7.core.models import TaskRecord
from arc7.core.task_manager import TaskManager


class TaskPopover(Gtk.Popover):
    """Bảng thả xuống theo dõi các tác vụ nén/giải nén/kiểm tra đang chạy."""

    def __init__(self, task_manager: TaskManager) -> None:
        super().__init__()
        self._tm = task_manager
        self.set_size_request(360, -1)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        root.set_margin_start(12)
        root.set_margin_end(12)
        root.set_margin_top(12)
        root.set_margin_bottom(12)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = Gtk.Label(label="Tác vụ nền", xalign=0.0)
        title.add_css_class("heading")
        title.set_hexpand(True)
        clear_btn = Gtk.Button(label="Xóa đã xong")
        clear_btn.add_css_class("flat")
        clear_btn.add_css_class("caption")
        clear_btn.connect("clicked", lambda *_: self._tm.clear_finished())
        header.append(title)
        header.append(clear_btn)
        root.append(header)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_max_content_height(380)
        scroller.set_propagate_natural_height(True)
        root.append(scroller)

        self._list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        scroller.set_child(self._list_box)

        self.set_child(root)
        self.refresh()

    def refresh(self) -> None:
        while (child := self._list_box.get_first_child()) is not None:
            self._list_box.remove(child)

        tasks = self._tm.tasks
        if not tasks:
            empty = Gtk.Label(label="Không có tác vụ nào đang chạy.")
            empty.add_css_class("dim-label")
            empty.set_margin_top(16)
            empty.set_margin_bottom(16)
            self._list_box.append(empty)
            return

        for task in tasks[:20]:
            self._list_box.append(self._build_task_card(task))

    def _build_task_card(self, task: TaskRecord) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("task-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_lbl = Gtk.Label(label=task.title, xalign=0.0)
        title_lbl.set_hexpand(True)
        title_lbl.set_ellipsize(3)
        title_lbl.add_css_class("heading")
        top.append(title_lbl)

        if task.status in ("pending", "running"):
            cancel_btn = Gtk.Button.new_from_icon_name("process-stop-symbolic")
            cancel_btn.add_css_class("flat")
            cancel_btn.add_css_class("circular")
            cancel_btn.set_tooltip_text("Hủy tác vụ")
            tid = task.id
            cancel_btn.connect("clicked", lambda *_, i=tid: self._tm.cancel(i))
            top.append(cancel_btn)
        else:
            status_icon = {
                "done": "emblem-ok-symbolic",
                "failed": "dialog-error-symbolic",
                "cancelled": "action-unavailable-symbolic",
            }.get(task.status, "dialog-information-symbolic")
            icon = Gtk.Image.new_from_icon_name(status_icon)
            if task.status == "done":
                icon.add_css_class("success")
            elif task.status == "failed":
                icon.add_css_class("error")
            top.append(icon)

        card.append(top)

        if task.status in ("pending", "running"):
            pb = Gtk.ProgressBar()
            pb.set_fraction(task.progress)
            pb.set_show_text(True)
            pb.set_text(task.detail or f"{int(task.progress * 100)}%")
            card.append(pb)

            if task.current_item:
                cur_lbl = Gtk.Label(label=task.current_item, xalign=0.0)
                cur_lbl.add_css_class("dim-label")
                cur_lbl.add_css_class("caption")
                cur_lbl.set_ellipsize(2)  # MIDDLE
                card.append(cur_lbl)
        else:
            msg = task.error if task.status == "failed" and task.error else task.detail
            if msg:
                msg_lbl = Gtk.Label(label=msg, xalign=0.0, wrap=True)
                msg_lbl.add_css_class("caption")
                if task.status == "failed":
                    msg_lbl.add_css_class("error")
                else:
                    msg_lbl.add_css_class("dim-label")
                card.append(msg_lbl)

            if task.log:
                expander = Gtk.Expander(label="Xem nhật ký chi tiết")
                tv = Gtk.TextView()
                tv.set_editable(False)
                tv.set_cursor_visible(False)
                tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
                tv.add_css_class("log-view")
                tv.get_buffer().set_text("\n".join(task.log[-80:]))
                scroll = Gtk.ScrolledWindow()
                scroll.set_max_content_height(150)
                scroll.set_propagate_natural_height(True)
                scroll.set_child(tv)
                expander.set_child(scroll)
                card.append(expander)

        return card
