"""Quản lý hàng đợi tác vụ chạy nền an toàn với GTK (GLib.idle_add)."""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Callable, Optional

from gi.repository import GLib

from arc7.core.models import TaskRecord
from arc7.core.sevenz_engine import PasswordRequiredError, TaskCancelledError

TaskWorker = Callable[
    [Callable[[float, str, str], None], Callable[[str], None], threading.Event],
    Any,
]


class TaskManager:
    """Chạy tác vụ 7-Zip trên luồng nền và cập nhật giao diện qua GLib.idle_add."""

    def __init__(self) -> None:
        self._tasks: list[TaskRecord] = []
        self._cancel_events: dict[str, threading.Event] = {}
        self._listeners: list[Callable[[], None]] = []

    @property
    def tasks(self) -> list[TaskRecord]:
        return list(self._tasks)

    @property
    def active_count(self) -> int:
        return sum(1 for t in self._tasks if t.status in ("pending", "running"))

    def add_listener(self, cb: Callable[[], None]) -> None:
        if cb not in self._listeners:
            self._listeners.append(cb)

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    def _schedule_notify(self) -> None:
        GLib.idle_add(self._notify_idle)

    def _notify_idle(self) -> bool:
        self._notify()
        return GLib.SOURCE_REMOVE

    def submit(
        self,
        title: str,
        worker: TaskWorker,
        *,
        on_done: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ) -> TaskRecord:
        task_id = uuid.uuid4().hex[:8]
        record = TaskRecord(id=task_id, title=title, status="running")
        cancel_event = threading.Event()
        self._tasks.insert(0, record)
        self._cancel_events[task_id] = cancel_event
        self._schedule_notify()

        last_ui_update = [0.0]

        def progress_cb(pct: float, item: str, detail: str) -> None:
            record.progress = max(0.0, min(1.0, pct))
            if item:
                record.current_item = item
            record.detail = detail
            now = time.monotonic()
            if now - last_ui_update[0] >= 0.08 or pct >= 1.0:
                last_ui_update[0] = now
                self._schedule_notify()

        def log_cb(line: str) -> None:
            if len(record.log) < 500:
                record.log.append(line)

        def runner() -> None:
            try:
                result = worker(progress_cb, log_cb, cancel_event)
            except TaskCancelledError as exc:
                record.status = "cancelled"
                record.error = str(exc)
                record.detail = "Đã hủy"
                self._schedule_notify()
                if on_error:
                    GLib.idle_add(lambda e=exc: (on_error(e), GLib.SOURCE_REMOVE)[1])
            except (PasswordRequiredError, Exception) as exc:
                record.status = "failed"
                record.error = str(exc)
                record.detail = "Lỗi"
                self._schedule_notify()
                if on_error:
                    GLib.idle_add(lambda e=exc: (on_error(e), GLib.SOURCE_REMOVE)[1])
            else:
                record.status = "done"
                record.progress = 1.0
                record.detail = "Hoàn tất"
                self._schedule_notify()
                if on_done:
                    GLib.idle_add(lambda r=result: (on_done(r), GLib.SOURCE_REMOVE)[1])
            finally:
                self._cancel_events.pop(task_id, None)

        threading.Thread(target=runner, name=f"arc7-task-{task_id}", daemon=True).start()
        return record

    def cancel(self, task_id: str) -> None:
        ev = self._cancel_events.get(task_id)
        if ev:
            ev.set()

    def clear_finished(self) -> None:
        self._tasks = [t for t in self._tasks if t.status in ("pending", "running")]
        self._schedule_notify()
