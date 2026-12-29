"""Các hàm tiện ích định dạng kích thước, tỷ lệ nén, ngày giờ và nhận diện tệp."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from gi.repository import Gio, GLib

COMPOUND_ARCHIVE_EXTS = (
    ".tar.gz",
    ".tar.bz2",
    ".tar.xz",
    ".tar.zst",
    ".tar.lzma",
    ".tar.z",
)

SIMPLE_ARCHIVE_EXTS = frozenset(
    {
        # Core archive & compression formats
        ".7z",
        ".zip",
        ".zipx",
        ".z01",
        ".rar",
        ".r00",
        ".r01",
        ".tar",
        ".ova",
        ".gz",
        ".gzip",
        ".tgz",
        ".tpz",
        ".bz2",
        ".bzip2",
        ".tbz2",
        ".tbz",
        ".xz",
        ".txz",
        ".zst",
        ".tzst",
        ".lzma",
        ".lzma86",
        ".z",
        ".taz",
        ".pmd",
        ".b64",
        ".001",
        # Packages & installers
        ".cab",
        ".msi",
        ".msp",
        ".msm",
        ".mslz",
        ".nsis",
        ".deb",
        ".udeb",
        ".rpm",
        ".pkg",
        ".xip",
        ".xar",
        ".apk",
        ".appx",
        ".jar",
        ".xpi",
        ".ipa",
        ".epub",
        ".cpio",
        ".ar",
        ".a",
        ".lib",
        ".arj",
        ".lzh",
        ".lha",
        ".chm",
        ".chi",
        ".chq",
        ".chw",
        ".hxs",
        ".hxi",
        ".hxr",
        ".hxq",
        ".hxw",
        ".lit",
        ".doc",
        ".xls",
        ".ppt",
        ".aaf",
        ".docx",
        ".xlsx",
        ".odt",
        ".ods",
        # Disk, filesystem & VM images
        ".wim",
        ".swm",
        ".esd",
        ".ppkg",
        ".iso",
        ".udf",
        ".img",
        ".dmg",
        ".squashfs",
        ".cramfs",
        ".simg",
        ".lpimg",
        ".apfs",
        ".apm",
        ".ext",
        ".ext2",
        ".ext3",
        ".ext4",
        ".fat",
        ".gpt",
        ".mbr",
        ".hfs",
        ".hfsx",
        ".ntfs",
        ".qcow",
        ".qcow2",
        ".qcow2c",
        ".vdi",
        ".vhd",
        ".vhdx",
        ".avhdx",
        ".vmdk",
        # Binary / firmware / container formats supported by 7z
        ".elf",
        ".macho",
        ".mub",
        ".pe",
        ".exe",
        ".dll",
        ".sys",
        ".obj",
        ".te",
        ".scap",
        ".uefif",
        ".ihex",
        ".swf",
        ".flv",
    }
)

WRITABLE_ARCHIVE_EXTS = frozenset({".7z", ".zip", ".tar", ".wim"})

COMPOUND_TAR_EXTS = frozenset({".tar.zst", ".tzst", ".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2", ".tbz2"})

IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico", ".tiff", ".heic", ".avif"})
AUDIO_EXTS = frozenset({".mp3", ".flac", ".ogg", ".opus", ".wav", ".m4a", ".aac", ".wma"})
VIDEO_EXTS = frozenset({".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v", ".ts"})
DOC_EXTS = frozenset({".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".csv", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".odp"})
CODE_EXTS = frozenset(
    {
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".rs",
        ".go",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".java",
        ".kt",
        ".sh",
        ".bash",
        ".zsh",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".xml",
        ".html",
        ".css",
        ".sql",
        ".ini",
        ".cfg",
        ".conf",
    }
)

TEXT_PREVIEW_EXTS = CODE_EXTS | frozenset(
    {
        ".txt",
        ".md",
        ".csv",
        ".log",
        ".rst",
        ".tex",
        ".srt",
        ".vtt",
        ".env",
        ".gitignore",
        ".dockerfile",
    }
)


def is_image_previewable(name: str) -> bool:
    """Kiểm tra tệp có thể xem trước thumbnail ảnh trực tiếp không."""
    return Path(name).suffix.lower() in IMAGE_EXTS


def is_text_previewable(name: str) -> bool:
    """Kiểm tra tệp có thể xem trước văn bản/code trực tiếp không."""
    lower = name.lower()
    suffix = Path(lower).suffix
    return suffix in TEXT_PREVIEW_EXTS or lower in (".gitignore", "dockerfile", "makefile", "readme", "license")


def format_size(num_bytes: int | float | None) -> str:
    """Định dạng byte sang đơn vị dễ đọc (B, KB, MB, GB, TB)."""
    if num_bytes is None or num_bytes < 0:
        return "—"
    value = float(num_bytes)
    if value < 1024:
        return f"{int(value)} B"
    for unit in ("KiB", "MiB", "GiB", "TiB", "PiB"):
        value /= 1024.0
        if value < 1024.0 or unit == "PiB":
            if value >= 100:
                return f"{value:.0f} {unit}"
            if value >= 10:
                return f"{value:.1f} {unit}"
            return f"{value:.2f} {unit}"
    return f"{int(num_bytes)} B"


def format_ratio(size: int, packed: int) -> str:
    """Tính chuỗi tỷ lệ tiết kiệm dung lượng (%)."""
    if size <= 0 or packed < 0:
        return "—"
    pct = (1.0 - (packed / size)) * 100.0
    if abs(pct) < 0.05:
        return "0%"
    if pct > 0:
        return f"-{pct:.1f}%"
    return f"+{abs(pct):.1f}%"


def format_ratio_value(size: int, packed: int) -> float:
    """Trả về tỷ lệ nén dạng số thực (packed/size) để sắp xếp."""
    if size <= 0 or packed < 0:
        return 1.0
    return packed / size


def format_mtime(ts: str | float | None) -> str:
    """Định dạng thời gian sửa đổi về YYYY-MM-DD HH:MM."""
    if ts is None or ts == "":
        return "—"
    if isinstance(ts, (int, float)):
        try:
            return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
        except (ValueError, OSError, OverflowError):
            return "—"
    text = str(ts).strip()
    if len(text) >= 16:
        return text[:16]
    return text


def get_archive_stem(path: str) -> str:
    """Lấy tên gốc của tệp nén (bỏ cả phần mở rộng kép như .tar.zst, .tar.gz)."""
    name = Path(path).name
    lower = name.lower()
    for ext in COMPOUND_ARCHIVE_EXTS:
        if lower.endswith(ext):
            return name[: -len(ext)] or name
    if lower.endswith(".001"):
        base = name[:-4]
        return get_archive_stem(base) if is_archive_path(base) else (base or name)
    return Path(name).stem or name


def is_tar_zst_path(path: str) -> bool:
    """Kiểm tra tệp có phải định dạng .tar.zst hoặc .tzst không."""
    lower = path.lower()
    return lower.endswith(".tar.zst") or lower.endswith(".tzst")


def is_single_zst_path(path: str) -> bool:
    """Kiểm tra tệp có phải .zst đơn lẻ (không phải .tar.zst / .tzst)."""
    lower = path.lower()
    return lower.endswith(".zst") and not lower.endswith(".tar.zst")


def is_rar_path(path: str) -> bool:
    """Kiểm tra tệp có phải định dạng RAR (.rar, .r00, .r01)."""
    lower = path.lower()
    return lower.endswith(".rar") or lower.endswith(".r00") or lower.endswith(".r01")


def is_tar_compound_path(path: str) -> bool:
    """Kiểm tra tệp nén kép kiểu .tar.* (tar.gz, tar.xz, tar.bz2, tar.zst...)."""
    lower = path.lower()
    return any(lower.endswith(ext) for ext in COMPOUND_TAR_EXTS)


def is_archive_path(path: str) -> bool:
    """Kiểm tra phần mở rộng có phải tệp nén hỗ trợ bởi Arc7 không."""
    lower = path.lower()
    if any(lower.endswith(ext) for ext in COMPOUND_ARCHIVE_EXTS):
        return True
    suffix = Path(lower).suffix
    return suffix in SIMPLE_ARCHIVE_EXTS


def is_writable_archive(path: str) -> bool:
    """Kiểm tra định dạng tệp nén có hỗ trợ thêm/xóa/đổi tên trực tiếp qua 7z không."""
    lower = path.lower()
    if any(lower.endswith(ext) for ext in COMPOUND_ARCHIVE_EXTS):
        return False
    return Path(lower).suffix in WRITABLE_ARCHIVE_EXTS


def archive_type_label(name: str, is_dir: bool, is_archive: bool) -> str:
    """Nhãn loại tệp hiển thị bằng tiếng Việt."""
    if is_dir:
        return "Thư mục"
    lower = name.lower()
    for ext in COMPOUND_ARCHIVE_EXTS:
        if lower.endswith(ext):
            return f"Tệp nén {ext.upper().lstrip('.')}"
    suffix = Path(lower).suffix
    if is_archive and suffix:
        return f"Tệp nén {suffix.upper().lstrip('.')}"
    if suffix:
        return suffix.upper().lstrip(".")
    return "Tệp"


def gicon_for_entry(
    name: str,
    is_dir: bool,
    is_archive: bool = False,
    local_path: Optional[str] = None,
) -> Gio.Icon:
    """Trả về Gio.Icon màu đầy đủ theo icon theme hệ thống (McMojave-circle...)."""
    if local_path:
        try:
            gfile = Gio.File.new_for_path(local_path)
            info = gfile.query_info("standard::icon", Gio.FileQueryInfoFlags.NONE, None)
            icon = info.get_icon()
            if icon is not None:
                return icon
        except GLib.Error:
            pass
    if is_dir:
        return Gio.ThemedIcon.new("folder")
    try:
        ctype, _ = Gio.content_type_guess(name, None)
        if ctype:
            icon = Gio.content_type_get_icon(ctype)
            if icon is not None:
                return icon
    except GLib.Error:
        pass
    if is_archive or is_archive_path(name.lower()):
        return Gio.ThemedIcon.new("package-x-generic")
    return Gio.ThemedIcon.new("text-x-generic")


def icon_for_entry(name: str, is_dir: bool, is_archive: bool = False) -> str:
    """Trả về tên biểu tượng symbolic chuẩn GNOME phù hợp với tệp."""
    if is_dir:
        return "folder-symbolic"
    lower = name.lower()
    if is_archive or is_archive_path(lower):
        return "package-x-generic-symbolic"
    suffix = Path(lower).suffix
    if suffix == ".pdf":
        return "application-pdf-symbolic"
    if suffix in IMAGE_EXTS:
        return "image-x-generic-symbolic"
    if suffix in AUDIO_EXTS:
        return "audio-x-generic-symbolic"
    if suffix in VIDEO_EXTS:
        return "video-x-generic-symbolic"
    if suffix in CODE_EXTS:
        return "text-x-script-symbolic"
    if suffix in DOC_EXTS:
        return "text-x-generic-symbolic"
    return "text-x-generic-symbolic"
