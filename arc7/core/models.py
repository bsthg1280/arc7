"""Cấu trúc dữ liệu lõi và lớp GObject đại diện dòng tệp cho Gtk.ColumnView."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from gi.repository import Gio, GObject


@dataclass
class ArchiveEntry:
    """Một mục (tệp hoặc thư mục) bên trong tệp nén."""

    path: str
    name: str
    is_dir: bool
    size: int = 0
    packed_size: int = 0
    modified: str = ""
    attributes: str = ""
    crc: str = ""
    encrypted: bool = False
    method: str = ""
    synthetic: bool = False


@dataclass
class ArchiveInfo:
    """Thông tin siêu dữ liệu của tệp nén."""

    path: str
    archive_type: str = ""
    physical_size: int = 0
    headers_size: int = 0
    method: str = ""
    solid: bool = False
    blocks: int = 0
    encrypted_headers: bool = False
    volumes: int = 1
    raw_properties: dict[str, str] = field(default_factory=dict)


@dataclass
class CompressOptions:
    """Tùy chọn nén tệp."""

    sources: list[str]
    output_path: str
    fmt: str = "7z"  # 7z, zip, tar, wim, tar.zst, tar.xz, tar.gz, tar.bz2
    level: int = 5  # 0..9
    method: str = ""  # LZMA2, LZMA, PPMd, BZip2, Deflate, ...
    dict_size: str = ""  # e.g. 64m
    word_size: str = ""  # e.g. 64
    solid_size: str = ""  # e.g. 4g, on, off
    threads: int = 0  # 0 = auto
    split_volume: str = ""  # e.g. 100m, 1g
    sfx: bool = False
    password: str = ""
    encrypt_headers: bool = False
    working_dir: Optional[str] = None


@dataclass
class ExtractOptions:
    """Tùy chọn giải nén tệp."""

    archive_path: str
    dest_dir: str
    members: Optional[list[str]] = None
    overwrite_mode: str = "rename_extract"  # overwrite | skip | rename_extract | rename_existing
    password: str = ""
    create_subfolder: bool = False
    full_paths: bool = True


@dataclass
class HashResult:
    """Kết quả tính mã băm cho một tệp."""

    path: str
    size: int = 0
    hashes: dict[str, str] = field(default_factory=dict)


@dataclass
class TaskRecord:
    """Bản ghi trạng thái một tác vụ chạy nền."""

    id: str
    title: str
    status: str = "pending"  # pending | running | done | failed | cancelled
    progress: float = 0.0  # 0.0 .. 1.0
    current_item: str = ""
    detail: str = ""
    log: list[str] = field(default_factory=list)
    error: Optional[str] = None


class FileItem(GObject.Object):
    """Mục tệp dùng trong Gio.ListStore / Gtk.ColumnView."""

    __gtype_name__ = "Arc7FileItem"

    def __init__(
        self,
        *,
        name: str,
        full_path: str,
        internal_path: str = "",
        is_dir: bool = False,
        is_archive: bool = False,
        is_parent_link: bool = False,
        size: int = 0,
        packed_size: int = -1,
        modified: str = "",
        modified_sort: str = "",
        attributes: str = "",
        crc: str = "",
        encrypted: bool = False,
        method: str = "",
        icon_name: str = "text-x-generic-symbolic",
        gicon: Optional[Gio.Icon] = None,
        size_display: str = "",
        packed_display: str = "",
        ratio_display: str = "",
        ratio_sort: float = 1.0,
        type_display: str = "",
    ) -> None:
        super().__init__()
        self.name = name
        self.full_path = full_path
        self.internal_path = internal_path
        self.is_dir = is_dir
        self.is_archive = is_archive
        self.is_parent_link = is_parent_link
        self.size = size
        self.packed_size = packed_size
        self.modified = modified
        self.modified_sort = modified_sort or modified
        self.attributes = attributes
        self.crc = crc
        self.encrypted = encrypted
        self.method = method
        self.icon_name = icon_name
        self.gicon = gicon
        self.size_display = size_display
        self.packed_display = packed_display
        self.ratio_display = ratio_display
        self.ratio_sort = ratio_sort
        self.type_display = type_display
