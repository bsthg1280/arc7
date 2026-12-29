"""Các hộp thoại công cụ 7-Zip: Kiểm tra Hash, Test Archive và Benchmark CPU."""

from __future__ import annotations

import os
import threading

from gi.repository import Adw, Gdk, GLib, Gtk

from arc7.core.formatting import format_size
from arc7.core.models import HashResult
from arc7.core.sevenz_engine import (
    DEFAULT_HASH_ALGORITHMS,
    PasswordRequiredError,
    compute_hashes,
    run_benchmark,
    test_archive,
)


class HashDialog(Adw.Dialog):
    """Hộp thoại tính và so khớp mã băm (CRC32, MD5, SHA1, SHA256, SHA512, BLAKE2sp, XXH64...)."""

    def __init__(self, paths: list[str]) -> None:
        super().__init__()
        self.set_title("Mã kiểm tra (Hash)")
        self.set_content_width(600)
        self.set_content_height(560)

        self._paths = paths
        self._results: list[HashResult] = []
        self._cancel = threading.Event()
        self.connect("closed", lambda *_: self._cancel.set())

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(580)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)
        clamp.set_margin_top(12)
        clamp.set_margin_bottom(20)

        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        clamp.set_child(self._body)
        scroller.set_child(clamp)
        toolbar.set_content(scroller)
        self.set_child(toolbar)

        # Verify / compare group
        cmp_group = Adw.PreferencesGroup(title="So khớp nhanh mã kiểm tra")
        self._cmp_entry = Adw.EntryRow(title="Dán mã hash cần đối chiếu")
        self._cmp_entry.connect("changed", lambda *_: self._update_compare())
        cmp_group.add(self._cmp_entry)
        self._cmp_status = Gtk.Label(xalign=0.0, wrap=True)
        self._cmp_status.set_margin_top(4)
        cmp_group.add(self._cmp_status)
        self._body.append(cmp_group)

        # Loading indicator
        self._spinner_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._spinner_box.set_halign(Gtk.Align.CENTER)
        self._spinner_box.set_margin_top(24)
        sp = Gtk.Spinner()
        sp.start()
        self._spinner_box.append(sp)
        self._spinner_box.append(Gtk.Label(label="Đang tính mã băm bằng 7z h..."))
        self._body.append(self._spinner_box)

        self._results_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._body.append(self._results_box)

        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self) -> None:
        try:
            res = compute_hashes(self._paths, list(DEFAULT_HASH_ALGORITHMS), cancel_event=self._cancel)
        except Exception as exc:
            GLib.idle_add(self._on_error, str(exc))
            return
        GLib.idle_add(self._on_done, res)

    def _on_error(self, msg: str) -> bool:
        self._spinner_box.set_visible(False)
        err = Gtk.Label(label=f"Lỗi tính mã băm: {msg}", wrap=True, xalign=0.0)
        err.add_css_class("error")
        self._results_box.append(err)
        return GLib.SOURCE_REMOVE

    def _on_done(self, results: list[HashResult]) -> bool:
        self._spinner_box.set_visible(False)
        self._results = results
        for item in results:
            group = Adw.PreferencesGroup(
                title=os.path.basename(item.path),
                description=f"{item.path}  •  {format_size(item.size)}",
            )
            for algo in DEFAULT_HASH_ALGORITHMS:
                val = item.hashes.get(algo)
                if not val:
                    continue
                row = Adw.ActionRow(title=algo, subtitle=val)
                row.set_subtitle_selectable(True)
                row.add_css_class("cell-mono")
                copy_btn = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
                copy_btn.add_css_class("flat")
                copy_btn.set_valign(Gtk.Align.CENTER)
                copy_btn.set_tooltip_text(f"Sao chép {algo}")
                copy_btn.connect("clicked", lambda *_, v=val: self._copy_text(v))
                row.add_suffix(copy_btn)
                group.add(row)
            self._results_box.append(group)
        self._update_compare()
        return GLib.SOURCE_REMOVE

    def _copy_text(self, value: str) -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(value)

    def _update_compare(self) -> None:
        target = self._cmp_entry.get_text().strip().lower()
        self._cmp_status.remove_css_class("hash-match-ok")
        self._cmp_status.remove_css_class("hash-match-fail")
        if not target or not self._results:
            self._cmp_status.set_text("")
            return
        matches: list[str] = []
        for item in self._results:
            for algo, val in item.hashes.items():
                if val.lower() == target:
                    matches.append(f"{algo} ({os.path.basename(item.path)})")
        if matches:
            self._cmp_status.set_text(f"Khớp hoàn toàn với: {', '.join(matches)}")
            self._cmp_status.add_css_class("hash-match-ok")
        else:
            self._cmp_status.set_text("Không khớp với bất kỳ thuật toán nào.")
            self._cmp_status.add_css_class("hash-match-fail")


class TestResultDialog(Adw.Dialog):
    """Hộp thoại kiểm tra toàn vẹn tệp nén (`7z t`)."""

    def __init__(self, archive_path: str, password: str = "") -> None:
        super().__init__()
        self.set_title("Kiểm tra toàn vẹn tệp nén")
        self.set_content_width(560)
        self.set_content_height(460)

        self._archive_path = archive_path
        self._password = password
        self._cancel = threading.Event()
        self.connect("closed", lambda *_: self._cancel.set())

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_start(16)
        box.set_margin_end(16)
        box.set_margin_top(12)
        box.set_margin_bottom(16)

        self._status = Adw.StatusPage()
        self._status.set_title(f"Đang kiểm tra {os.path.basename(archive_path)}...")
        self._status.set_icon_name("system-run-symbolic")
        box.append(self._status)

        expander = Gtk.Expander(label="Nhật ký chi tiết từ 7-Zip")
        expander.set_expanded(False)
        self._log_tv = Gtk.TextView()
        self._log_tv.set_editable(False)
        self._log_tv.set_cursor_visible(False)
        self._log_tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self._log_tv.add_css_class("log-view")
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(140)
        scroll.set_child(self._log_tv)
        expander.set_child(scroll)
        self._expander = expander
        box.append(expander)

        toolbar.set_content(box)
        self.set_child(toolbar)

        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self) -> None:
        try:
            ok, output = test_archive(
                self._archive_path,
                password=self._password,
                cancel_event=self._cancel,
            )
            GLib.idle_add(self._on_done, ok, output)
        except PasswordRequiredError as exc:
            GLib.idle_add(self._on_done, False, str(exc))
        except Exception as exc:
            GLib.idle_add(self._on_done, False, str(exc))

    def _on_done(self, ok: bool, output: str) -> bool:
        self._log_tv.get_buffer().set_text(output)
        if ok:
            self._status.set_icon_name("emblem-ok-symbolic")
            self._status.set_title("Tệp nén hoàn toàn nguyên vẹn")
            self._status.set_description("Không phát hiện lỗi CRC hay dữ liệu hỏng.")
        else:
            self._status.set_icon_name("dialog-error-symbolic")
            self._status.set_title("Phát hiện lỗi hoặc sai mật khẩu")
            self._status.set_description("Mở phần nhật ký bên dưới để xem chi tiết.")
            self._expander.set_expanded(True)
        return GLib.SOURCE_REMOVE


class BenchmarkDialog(Adw.Dialog):
    """Hộp thoại chạy Benchmark CPU với `7z b`."""

    def __init__(self) -> None:
        super().__init__()
        self.set_title("Benchmark hiệu năng 7-Zip")
        self.set_content_width(640)
        self.set_content_height(500)

        self._cancel = threading.Event()
        self._running = False
        self.connect("closed", lambda *_: self._cancel.set())

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self._run_btn = Gtk.Button(label="Bắt đầu đo")
        self._run_btn.add_css_class("suggested-action")
        self._run_btn.connect("clicked", lambda *_: self._start())
        header.pack_end(self._run_btn)
        toolbar.add_top_bar(header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_start(16)
        box.set_margin_end(16)
        box.set_margin_top(12)
        box.set_margin_bottom(16)

        cpus = os.cpu_count() or 4
        group = Adw.PreferencesGroup()
        adj = Gtk.Adjustment(value=cpus, lower=1, upper=max(1, cpus), step_increment=1, page_increment=2)
        self._threads_row = Adw.SpinRow(title="Số luồng CPU kiểm tra", adjustment=adj)
        group.add(self._threads_row)
        box.append(group)

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        self._tv = Gtk.TextView()
        self._tv.set_editable(False)
        self._tv.set_cursor_visible(False)
        self._tv.add_css_class("log-view")
        self._tv.get_buffer().set_text("Nhấn 'Bắt đầu đo' để chạy benchmark LZMA 7-Zip...")
        scroll.set_child(self._tv)
        box.append(scroll)

        toolbar.set_content(box)
        self.set_child(toolbar)

    def _start(self) -> None:
        if self._running:
            return
        self._running = True
        self._cancel = threading.Event()
        self._run_btn.set_sensitive(False)
        self._tv.get_buffer().set_text("Đang chạy benchmark 7-Zip...\n")
        threads = int(self._threads_row.get_value())

        def append_line(line: str) -> bool:
            buf = self._tv.get_buffer()
            buf.insert(buf.get_end_iter(), line + "\n")
            return GLib.SOURCE_REMOVE

        def finish(err: str = "") -> bool:
            self._running = False
            self._run_btn.set_sensitive(True)
            if err:
                buf = self._tv.get_buffer()
                buf.insert(buf.get_end_iter(), f"\nLỗi: {err}\n")
            return GLib.SOURCE_REMOVE

        def worker() -> None:
            try:
                run_benchmark(
                    threads=threads,
                    iterations=1,
                    log_cb=lambda line: GLib.idle_add(append_line, line),
                    cancel_event=self._cancel,
                )
            except Exception as exc:
                GLib.idle_add(finish, str(exc))
            else:
                GLib.idle_add(finish, "")

        threading.Thread(target=worker, daemon=True).start()
