"""Hệ thống tệp ảo (VFS) kết hợp thư mục máy cục bộ và cây thư mục bên trong tệp nén."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal, Optional

from arc7.core.formatting import (
    archive_type_label,
    format_mtime,
    format_ratio,
    format_ratio_value,
    format_size,
    gicon_for_entry,
    icon_for_entry,
    is_archive_path,
)
from arc7.core.models import ArchiveEntry, FileItem


@dataclass(frozen=True)
class PaneLocation:
    """Vị trí điều hướng của một khung duyệt tệp."""

    kind: Literal["local", "archive"]
    local_dir: str
    archive_path: Optional[str] = None
    inner_dir: str = ""

    @property
    def is_archive(self) -> bool:
        return self.kind == "archive" and self.archive_path is not None

    @property
    def display_path(self) -> str:
        if self.is_archive and self.archive_path:
            if self.inner_dir:
                return f"{self.archive_path}/{self.inner_dir}"
            return self.archive_path
        return self.local_dir

    def parent(self) -> Optional["PaneLocation"]:
        if self.is_archive and self.archive_path:
            if self.inner_dir:
                if "/" in self.inner_dir:
                    parent_inner = self.inner_dir.rsplit("/", 1)[0]
                else:
                    parent_inner = ""
                return PaneLocation(
                    kind="archive",
                    local_dir=os.path.dirname(self.archive_path) or "/",
                    archive_path=self.archive_path,
                    inner_dir=parent_inner,
                )
            return PaneLocation(
                kind="local",
                local_dir=os.path.dirname(self.archive_path) or "/",
            )
        parent_dir = os.path.dirname(self.local_dir.rstrip("/"))
        if not parent_dir:
            if self.local_dir == "/":
                return None
            parent_dir = "/"
        if parent_dir == self.local_dir:
            return None
        return PaneLocation(kind="local", local_dir=parent_dir)


class ArchiveTree:
    """Xây dựng cây thư mục ảo từ danh sách phẳng ArchiveEntry (tự tổng hợp thư mục cha bị thiếu)."""

    def __init__(self, entries: list[ArchiveEntry]) -> None:
        self._children: dict[str, dict[str, ArchiveEntry]] = {"": {}}
        self._all_entries: list[ArchiveEntry] = []

        # Insert real entries first
        by_path: dict[str, ArchiveEntry] = {}
        for entry in entries:
            norm = entry.path.replace("\\", "/").strip("/")
            if not norm:
                continue
            name = norm.rsplit("/", 1)[-1]
            cleaned = ArchiveEntry(
                path=norm,
                name=name,
                is_dir=entry.is_dir,
                size=entry.size,
                packed_size=entry.packed_size,
                modified=entry.modified,
                attributes=entry.attributes,
                crc=entry.crc,
                encrypted=entry.encrypted,
                method=entry.method,
                synthetic=entry.synthetic,
            )
            by_path[norm] = cleaned

        # Synthesize missing intermediate directories
        synthesized: dict[str, ArchiveEntry] = {}
        for norm, entry in by_path.items():
            parts = norm.split("/")
            for i in range(1, len(parts)):
                parent_path = "/".join(parts[:i])
                if parent_path not in by_path and parent_path not in synthesized:
                    synthesized[parent_path] = ArchiveEntry(
                        path=parent_path,
                        name=parts[i - 1],
                        is_dir=True,
                        size=0,
                        packed_size=0,
                        modified="",
                        attributes="D",
                        synthetic=True,
                    )

        merged = {**synthesized, **by_path}
        for norm, entry in merged.items():
            if "/" in norm:
                parent_dir, name = norm.rsplit("/", 1)
            else:
                parent_dir, name = "", norm
            self._children.setdefault(parent_dir, {})[name] = entry
            if entry.is_dir:
                self._children.setdefault(norm, {})
            self._all_entries.append(entry)

        # Aggregate sizes for directory entries (bottom-up by depth)
        for entry in sorted(
            (e for e in merged.values() if e.is_dir),
            key=lambda e: e.path.count("/"),
            reverse=True,
        ):
            children = self._children.get(entry.path, {}).values()
            total_size = sum(c.size for c in children)
            total_packed = sum(c.packed_size for c in children)
            if total_size > 0 or entry.size == 0:
                entry.size = total_size
            if total_packed > 0 or entry.packed_size == 0:
                entry.packed_size = total_packed

    def list_dir(self, inner_dir: str = "") -> list[ArchiveEntry]:
        key = inner_dir.replace("\\", "/").strip("/")
        items = list(self._children.get(key, {}).values())
        items.sort(key=lambda e: (not e.is_dir, e.name.lower()))
        return items

    def search(self, query: str) -> list[ArchiveEntry]:
        q = query.strip().lower()
        if not q:
            return self.list_dir("")
        matches = [e for e in self._all_entries if q in e.name.lower() or q in e.path.lower()]
        matches.sort(key=lambda e: (not e.is_dir, e.path.lower()))
        return matches

    @property
    def total_files(self) -> int:
        return sum(1 for e in self._all_entries if not e.is_dir)

    @property
    def total_dirs(self) -> int:
        return sum(1 for e in self._all_entries if e.is_dir)

    @property
    def total_uncompressed_size(self) -> int:
        return sum(e.size for e in self._all_entries if not e.is_dir and e.size > 0)

    @property
    def total_packed_size(self) -> int:
        return sum(e.packed_size for e in self._all_entries if not e.is_dir and e.packed_size > 0)

    def top_level_entries(self) -> list[ArchiveEntry]:
        return self.list_dir("")

    def should_create_subfolder_for_smart_extract(self) -> bool:
        """Trả về False nếu gốc gói nén chỉ có đúng 1 thư mục duy nhất (tránh lồng 2 lớp)."""
        top = self.top_level_entries()
        if len(top) == 1 and top[0].is_dir:
            return False
        return True

    def all_directories(self) -> list[ArchiveEntry]:
        """Trả về danh sách mọi thư mục trong gói nén theo thứ tự cây."""
        result: list[ArchiveEntry] = []

        def walk(parent_key: str) -> None:
            dirs = [e for e in self._children.get(parent_key, {}).values() if e.is_dir]
            dirs.sort(key=lambda e: e.name.lower())
            for d in dirs:
                result.append(d)
                walk(d.path)

        walk("")
        return result

    def dir_file_counts(self) -> dict[str, int]:
        """Số mục con trực tiếp trong từng thư mục (khóa '' là gốc gói nén)."""
        return {k: len(v) for k, v in self._children.items()}


def list_local_dir(path: str, show_hidden: bool = False) -> list[FileItem]:
    """Đọc thư mục cục bộ và chuyển thành danh sách FileItem."""
    items: list[FileItem] = []
    try:
        with os.scandir(path) as it:
            for de in it:
                name = de.name
                if not show_hidden and name.startswith("."):
                    continue
                try:
                    is_dir = de.is_dir(follow_symlinks=True)
                    st = de.stat(follow_symlinks=True)
                    size = 0 if is_dir else st.st_size
                    mtime = st.st_mtime
                    mode_bits = oct(st.st_mode & 0o777)[2:]
                except OSError:
                    is_dir = False
                    size = 0
                    mtime = None
                    mode_bits = ""
                is_arc = (not is_dir) and is_archive_path(name)
                mtime_str = format_mtime(mtime)
                items.append(
                    FileItem(
                        name=name,
                        full_path=de.path,
                        internal_path="",
                        is_dir=is_dir,
                        is_archive=is_arc,
                        size=size,
                        packed_size=-1,
                        modified=mtime_str,
                        modified_sort=mtime_str,
                        attributes=mode_bits,
                        icon_name=icon_for_entry(name, is_dir, is_arc),
                        gicon=gicon_for_entry(name, is_dir, is_arc, local_path=de.path),
                        size_display="" if is_dir else format_size(size),
                        packed_display="—",
                        ratio_display="—",
                        ratio_sort=1.0,
                        type_display=archive_type_label(name, is_dir, is_arc),
                    )
                )
    except OSError as exc:
        raise exc

    items.sort(key=lambda item: (not item.is_dir, item.name.lower()))
    return items


def build_archive_items(archive_path: str, tree: ArchiveTree, inner_dir: str = "") -> list[FileItem]:
    """Chuyển nội dung một thư mục trong ArchiveTree sang danh sách FileItem."""
    items: list[FileItem] = []
    for entry in tree.list_dir(inner_dir):
        is_arc = (not entry.is_dir) and is_archive_path(entry.name)
        mtime_str = format_mtime(entry.modified)
        size_disp = format_size(entry.size) if (entry.size > 0 or not entry.is_dir) else ""
        packed_disp = format_size(entry.packed_size) if (entry.packed_size > 0 or not entry.is_dir) else "—"
        ratio_disp = format_ratio(entry.size, entry.packed_size) if entry.size > 0 and entry.packed_size >= 0 else "—"
        items.append(
            FileItem(
                name=entry.name,
                full_path=archive_path,
                internal_path=entry.path,
                is_dir=entry.is_dir,
                is_archive=is_arc,
                size=entry.size,
                packed_size=entry.packed_size,
                modified=mtime_str,
                modified_sort=mtime_str,
                attributes=entry.attributes,
                crc=entry.crc,
                encrypted=entry.encrypted,
                method=entry.method,
                icon_name=icon_for_entry(entry.name, entry.is_dir, is_arc),
                gicon=gicon_for_entry(entry.name, entry.is_dir, is_arc),
                size_display=size_disp,
                packed_display=packed_disp,
                ratio_display=ratio_disp,
                ratio_sort=format_ratio_value(entry.size, entry.packed_size),
                type_display=archive_type_label(entry.name, entry.is_dir, is_arc),
            )
        )
    return items


def build_archive_search_items(archive_path: str, tree: ArchiveTree, query: str) -> list[FileItem]:
    """Tìm kiếm đệ quy xuyên toàn bộ gói nén và hiển thị đường dẫn thư mục chứa."""
    items: list[FileItem] = []
    for entry in tree.search(query):
        is_arc = (not entry.is_dir) and is_archive_path(entry.name)
        mtime_str = format_mtime(entry.modified)
        size_disp = format_size(entry.size) if (entry.size > 0 or not entry.is_dir) else ""
        packed_disp = format_size(entry.packed_size) if (entry.packed_size > 0 or not entry.is_dir) else "—"
        ratio_disp = format_ratio(entry.size, entry.packed_size) if entry.size > 0 and entry.packed_size >= 0 else "—"
        parent_loc = entry.path.rsplit("/", 1)[0] if "/" in entry.path else "Gốc"
        items.append(
            FileItem(
                name=entry.name,
                full_path=archive_path,
                internal_path=entry.path,
                is_dir=entry.is_dir,
                is_archive=is_arc,
                size=entry.size,
                packed_size=entry.packed_size,
                modified=mtime_str,
                modified_sort=mtime_str,
                attributes=entry.attributes,
                crc=entry.crc,
                encrypted=entry.encrypted,
                method=entry.method,
                icon_name=icon_for_entry(entry.name, entry.is_dir, is_arc),
                gicon=gicon_for_entry(entry.name, entry.is_dir, is_arc),
                size_display=size_disp,
                packed_display=packed_disp,
                ratio_display=ratio_disp,
                ratio_sort=format_ratio_value(entry.size, entry.packed_size),
                type_display=parent_loc,
            )
        )
    return items


def get_archive_only_breadcrumbs(archive_label: str, inner_dir: str = "") -> list[tuple[str, str]]:
    """Trả về breadcrumb chỉ tính từ gốc gói nén: [(label, inner_dir), ...]."""
    crumbs: list[tuple[str, str]] = [(archive_label, "")]
    if inner_dir:
        acc = ""
        for part in inner_dir.strip("/").split("/"):
            if not part:
                continue
            acc = f"{acc}/{part}" if acc else part
            crumbs.append((part, acc))
    return crumbs


def get_breadcrumbs(location: PaneLocation) -> list[tuple[str, PaneLocation, bool]]:
    """Trả về danh sách (label, location, is_archive_root) cho thanh breadcrumb."""
    crumbs: list[tuple[str, PaneLocation, bool]] = []

    if location.is_archive and location.archive_path:
        archive_path = os.path.abspath(location.archive_path)
        parent_dir = os.path.dirname(archive_path) or "/"
        fs_parts = [p for p in parent_dir.split("/") if p]
        crumbs.append(("/", PaneLocation(kind="local", local_dir="/"), False))
        acc = ""
        for part in fs_parts:
            acc = f"{acc}/{part}"
            crumbs.append((part, PaneLocation(kind="local", local_dir=acc), False))
        archive_name = os.path.basename(archive_path)
        crumbs.append(
            (
                archive_name,
                PaneLocation(kind="archive", local_dir=parent_dir, archive_path=archive_path, inner_dir=""),
                True,
            )
        )
        if location.inner_dir:
            inner_acc = ""
            for part in location.inner_dir.strip("/").split("/"):
                if not part:
                    continue
                inner_acc = f"{inner_acc}/{part}" if inner_acc else part
                crumbs.append(
                    (
                        part,
                        PaneLocation(
                            kind="archive",
                            local_dir=parent_dir,
                            archive_path=archive_path,
                            inner_dir=inner_acc,
                        ),
                        False,
                    )
                )
        return crumbs

    local_dir = os.path.abspath(location.local_dir)
    crumbs.append(("/", PaneLocation(kind="local", local_dir="/"), False))
    acc = ""
    for part in [p for p in local_dir.split("/") if p]:
        acc = f"{acc}/{part}"
        crumbs.append((part, PaneLocation(kind="local", local_dir=acc), False))
    return crumbs
