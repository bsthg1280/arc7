"""Lớp ứng dụng Adw.Application cho Arc7."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, Gtk

from arc7 import APP_ID
from arc7.ui.window import MainWindow

CSS_PATH = Path(__file__).resolve().parent / "ui" / "style.css"
ICONS_DIR = Path(__file__).resolve().parent.parent / "assets" / "icons"


class Arc7Application(Adw.Application):
    """Ứng dụng GTK4 + Libadwaita hỗ trợ mở trực tiếp một hoặc nhiều tệp nén từ CLI / Open With."""

    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_OPEN | Gio.ApplicationFlags.NON_UNIQUE,
        )
        self._css_loaded = False

    def _load_css(self) -> None:
        if self._css_loaded or not CSS_PATH.is_file():
            return
        display = Gdk.Display.get_default()
        if display is None:
            return
        if ICONS_DIR.is_dir():
            Gtk.IconTheme.get_for_display(display).add_search_path(str(ICONS_DIR))
        provider = Gtk.CssProvider()
        provider.load_from_path(str(CSS_PATH))
        Gtk.StyleContext.add_provider_for_display(
            display,
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )
        self._css_loaded = True

    def _open_window(self, initial_paths: Optional[list[str]] = None) -> MainWindow:
        self._load_css()
        win = MainWindow(self, initial_paths=initial_paths)
        win.present()
        return win

    def do_activate(self) -> None:
        win = self.props.active_window
        if win is None:
            self._open_window()
        else:
            win.present()

    def do_open(self, files: list[Gio.File], _n_files: int, _hint: str) -> None:
        paths = [f.get_path() for f in files if f.get_path()]
        self._open_window(initial_paths=paths or None)
