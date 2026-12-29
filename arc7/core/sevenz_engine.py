"""Bộ máy gọi tiến trình nền bọc /usr/bin/7z, /usr/bin/tar và /usr/bin/zstd."""

from __future__ import annotations

import os
import re
import select
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from arc7.core.formatting import get_archive_stem, is_rar_path, is_single_zst_path, is_tar_zst_path
from arc7.core.models import (
    ArchiveEntry,
    ArchiveInfo,
    CompressOptions,
    ExtractOptions,
    HashResult,
)

SEVENZ_BIN = shutil.which("7z") or "/usr/bin/7z"
TAR_BIN = shutil.which("tar") or "/usr/bin/tar"
ZSTD_BIN = shutil.which("zstd") or "/usr/bin/zstd"
RAR_BIN = shutil.which("rar") or "/usr/bin/rar"
UNRAR_BIN = shutil.which("unrar") or "/usr/bin/unrar"
SFX_MODULE = "/usr/lib/7zip/7zCon.sfx"


def has_rar_cli() -> bool:
    """Kiểm tra máy đã cài công cụ nén `rar` CLI chưa."""
    return bool(shutil.which("rar") or os.path.isfile("/usr/bin/rar"))


def has_unrar_cli() -> bool:
    """Kiểm tra máy đã cài `unrar` CLI chưa."""
    return bool(shutil.which("unrar") or os.path.isfile("/usr/bin/unrar"))

ProgressCallback = Callable[[float, str, str], None]
LogCallback = Callable[[str], None]

_PROGRESS_RE = re.compile(
    r"^\s*(\d+)%(?:\s+(\d+))?(?:\s+([+\-U.=T])\s+(.*))?$"
)
_HASH_SUMMARY_RE = re.compile(
    r"^([A-Za-z0-9\-]+)\s+for\s+data:\s+([0-9A-Fa-f]+)\s*$"
)
_HASH_SIZE_RE = re.compile(r"^Size:\s+(\d+)\s*$")

_PASSWORD_ERROR_MARKERS = (
    "wrong password",
    "cannot open encrypted archive",
    "can not open encrypted archive",
    "enter password",
    "encrypted archive",
    "data error in encrypted file",
    "crc failed in encrypted file",
)

DEFAULT_HASH_ALGORITHMS = (
    "CRC32",
    "CRC64",
    "MD5",
    "SHA1",
    "SHA256",
    "SHA384",
    "SHA512",
    "SHA3-256",
    "BLAKE2sp",
    "XXH64",
)


class SevenZError(Exception):
    """Lỗi chung khi thực thi 7z / tar / zstd."""


class PasswordRequiredError(SevenZError):
    """Lỗi thiếu hoặc sai mật khẩu cho tệp nén mã hóa."""


class TaskCancelledError(SevenZError):
    """Tác vụ đã bị người dùng hủy."""


def _make_env() -> dict[str, str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C.UTF-8"
    env["LANG"] = "C.UTF-8"
    return env


def _has_password_error(text: str) -> bool:
    low = text.lower()
    return any(marker in low for marker in _PASSWORD_ERROR_MARKERS)


def _split_lines_with_cr(buf: bytes, *, keep_empty: bool = False) -> tuple[list[str], bytes]:
    """Tách dữ liệu nhị phân theo cả \\r và \\n để bắt tiến trình thời gian thực."""
    normalized = buf.replace(b"\r\n", b"\n")
    parts = re.split(rb"[\r\n]", normalized)
    remainder = parts.pop() if parts else b""
    if keep_empty:
        lines = [p.decode("utf-8", errors="replace") for p in parts]
    else:
        lines = [p.decode("utf-8", errors="replace") for p in parts if p]
    return lines, remainder


def _terminate_proc(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=1.5)
    except OSError:
        pass


def run_command_streaming(
    cmd: list[str],
    *,
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
    cwd: Optional[str] = None,
    parse_7z_progress: bool = True,
) -> tuple[int, str, str]:
    """Chạy lệnh con không chặn, đọc stdout/stderr theo chunk và tách \\r/\\n."""
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=_make_env(),
    )
    assert proc.stdout is not None and proc.stderr is not None

    out_chunks: list[str] = []
    err_chunks: list[str] = []
    out_buf = b""
    err_buf = b""

    fds = {proc.stdout.fileno(): "out", proc.stderr.fileno(): "err"}
    open_fds = set(fds.keys())

    try:
        while open_fds:
            if cancel_event is not None and cancel_event.is_set():
                _terminate_proc(proc)
                raise TaskCancelledError("Đã hủy tác vụ.")

            ready, _, _ = select.select(list(open_fds), [], [], 0.1)
            for fd in ready:
                try:
                    data = os.read(fd, 4096)
                except OSError:
                    data = b""
                if not data:
                    open_fds.discard(fd)
                    continue

                if fds[fd] == "out":
                    out_buf += data
                    lines, out_buf = _split_lines_with_cr(
                        out_buf, keep_empty=not parse_7z_progress
                    )
                    for line in lines:
                        if parse_7z_progress:
                            m = _PROGRESS_RE.match(line)
                            if m:
                                pct = min(100, max(0, int(m.group(1)))) / 100.0
                                count = m.group(2) or ""
                                action = m.group(3) or ""
                                item = (m.group(4) or "").strip()
                                detail = f"{int(pct * 100)}%"
                                if count:
                                    detail = f"{int(pct * 100)}% • Mục {count}"
                                if action and item:
                                    if progress_cb:
                                        progress_cb(pct, item, detail)
                                else:
                                    if progress_cb:
                                        progress_cb(pct, "", detail)
                                continue
                        out_chunks.append(line)
                        if log_cb:
                            log_cb(line)
                else:
                    err_buf += data
                    lines, err_buf = _split_lines_with_cr(err_buf)
                    for line in lines:
                        err_chunks.append(line)
                        if log_cb:
                            log_cb(line)

        if out_buf:
            tail = out_buf.decode("utf-8", errors="replace").strip()
            if tail:
                out_chunks.append(tail)
                if log_cb:
                    log_cb(tail)
        if err_buf:
            tail = err_buf.decode("utf-8", errors="replace").strip()
            if tail:
                err_chunks.append(tail)
                if log_cb:
                    log_cb(tail)

        rc = proc.wait()
        return rc, "\n".join(out_chunks), "\n".join(err_chunks)
    finally:
        for pipe in (proc.stdout, proc.stderr):
            try:
                pipe.close()
            except OSError:
                pass


def _parse_int(value: str, default: int = 0) -> int:
    value = value.strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def parse_slt_output(archive_path: str, stdout: str) -> tuple[ArchiveInfo, list[ArchiveEntry]]:
    """Phân tích output của `7z l -slt` thành ArchiveInfo và danh sách ArchiveEntry."""
    info = ArchiveInfo(path=archive_path)
    entries: list[ArchiveEntry] = []

    text = stdout.replace("\r\n", "\n").replace("\r", "\n")
    marker = "\n----------\n"
    if marker in text:
        header_part, body_part = text.split(marker, 1)
    elif text.startswith("----------\n"):
        header_part = ""
        body_part = text[len("----------\n") :]
    else:
        header_part = text
        body_part = ""

    # Parse archive properties across all `--` sections (handles Split + inner archive)
    split_volumes = 1
    total_physical_size = 0
    if "\n--\n" in header_part:
        sections = header_part.split("\n--\n")[1:]
    else:
        sections = [header_part]
    for sec in sections:
        for raw_line in sec.splitlines():
            if raw_line.strip() == "----":
                break
            if " = " in raw_line:
                key, val = raw_line.split(" = ", 1)
                key = key.strip()
                val = val.strip()
                if key == "Volumes":
                    split_volumes = max(split_volumes, _parse_int(val, 1))
                if key == "Total Physical Size":
                    total_physical_size = max(total_physical_size, _parse_int(val, 0))
                if key:
                    info.raw_properties[key] = val

    info.archive_type = info.raw_properties.get("Type", "")
    info.physical_size = total_physical_size or _parse_int(info.raw_properties.get("Physical Size", "0"))
    info.headers_size = _parse_int(info.raw_properties.get("Headers Size", "0"))
    info.method = info.raw_properties.get("Method", "")
    info.solid = info.raw_properties.get("Solid", "") == "+"
    info.blocks = _parse_int(info.raw_properties.get("Blocks", "0"))
    info.volumes = max(split_volumes, _parse_int(info.raw_properties.get("Volumes", "1"), 1))
    info.raw_properties["Volumes"] = str(info.volumes)
    info.encrypted_headers = (
        info.raw_properties.get("Encrypted", "") == "+"
        or "7zAES" in info.method
        or "AES" in info.method
    )

    if body_part.strip():
        stanzas = re.split(r"\n\s*\n", body_part.strip())
        for stanza in stanzas:
            kv: dict[str, str] = {}
            for line in stanza.splitlines():
                if " = " in line:
                    k, v = line.split(" = ", 1)
                    kv[k.strip()] = v.strip()
                elif line.endswith(" ="):
                    kv[line[:-2].strip()] = ""
            raw_path = kv.get("Path", "")
            if not raw_path:
                continue
            norm_path = raw_path.replace("\\", "/").strip("/")
            if not norm_path:
                continue

            attrs = kv.get("Attributes", "")
            mode = kv.get("Mode", "")
            folder_flag = kv.get("Folder", "")
            is_dir = (
                folder_flag == "+"
                or attrs.startswith("D")
                or mode.startswith("d")
                or raw_path.endswith("/")
                or raw_path.endswith("\\")
            )
            name = norm_path.rsplit("/", 1)[-1]
            size = _parse_int(kv.get("Size", "0"))
            packed = _parse_int(kv.get("Packed Size", "0"))
            modified = kv.get("Modified", "")
            crc = kv.get("CRC", "")
            encrypted = kv.get("Encrypted", "") == "+"
            method = kv.get("Method", "")

            entries.append(
                ArchiveEntry(
                    path=norm_path,
                    name=name,
                    is_dir=is_dir,
                    size=size,
                    packed_size=packed,
                    modified=modified,
                    attributes=attrs or mode,
                    crc=crc,
                    encrypted=encrypted,
                    method=method,
                )
            )

    if not info.physical_size:
        try:
            info.physical_size = os.path.getsize(archive_path)
        except OSError:
            pass

    return info, entries


def _list_tar_zst(archive_path: str, cancel_event: Optional[threading.Event] = None) -> tuple[ArchiveInfo, list[ArchiveEntry]]:
    """Liệt kê tệp bên trong .tar.zst / .tzst bằng zstd -dc | 7z l -slt -si -ttar."""
    zstd_proc = subprocess.Popen(
        [ZSTD_BIN, "-dc", "--", archive_path],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_make_env(),
    )
    assert zstd_proc.stdout is not None
    sevenz_proc = subprocess.Popen(
        [SEVENZ_BIN, "l", "-slt", "-sccUTF-8", "-si", "-ttar"],
        stdin=zstd_proc.stdout,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_make_env(),
    )
    # Allow zstd_proc to receive SIGPIPE if 7z exits early
    zstd_proc.stdout.close()

    try:
        while sevenz_proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                _terminate_proc(sevenz_proc)
                _terminate_proc(zstd_proc)
                raise TaskCancelledError("Đã hủy đọc tệp nén.")
            time.sleep(0.05)

        out_bytes, err_bytes = sevenz_proc.communicate()
        z_err_bytes = zstd_proc.stderr.read() if zstd_proc.stderr else b""
        z_rc = zstd_proc.wait()
        s_rc = sevenz_proc.returncode

        stdout = out_bytes.decode("utf-8", errors="replace")
        stderr = err_bytes.decode("utf-8", errors="replace")
        z_err = z_err_bytes.decode("utf-8", errors="replace")

        if s_rc == 0 and z_rc == 0:
            info, entries = parse_slt_output(archive_path, stdout)
            info.archive_type = "tar.zst"
            info.raw_properties["Type"] = "tar.zst (Zstandard)"
            try:
                info.physical_size = os.path.getsize(archive_path)
            except OSError:
                pass
            return info, entries

        raise SevenZError(f"Không thể đọc tệp .tar.zst: {z_err or stderr or stdout}")
    finally:
        if zstd_proc.stderr:
            zstd_proc.stderr.close()


def _list_single_zst(archive_path: str) -> tuple[ArchiveInfo, list[ArchiveEntry]]:
    """Liệt kê tệp đơn lẻ bên trong .zst."""
    inner_name = os.path.basename(archive_path)
    if inner_name.lower().endswith(".zst"):
        inner_name = inner_name[:-4] or "data"
    phys_size = 0
    mtime = ""
    try:
        st = os.stat(archive_path)
        phys_size = st.st_size
        mtime = time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))
    except OSError:
        pass
    uncompressed_size = 0
    try:
        res = subprocess.run(
            [ZSTD_BIN, "-l", "--", archive_path],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=_make_env(),
            timeout=5,
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 5:
                    # Parse e.g. "1  12.3 KiB  45.6 KiB  3.71  ..."
                    val_str, unit = parts[3], parts[4]
                    mult = {"B": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}.get(unit, 1)
                    try:
                        uncompressed_size = int(float(val_str) * mult)
                    except ValueError:
                        pass
                    break
    except (OSError, subprocess.TimeoutExpired):
        pass
    info = ArchiveInfo(
        path=archive_path,
        archive_type="zst",
        physical_size=phys_size,
        method="Zstandard",
        raw_properties={"Type": "zst (Zstandard)", "Physical Size": str(phys_size)},
    )
    entry = ArchiveEntry(
        path=inner_name,
        name=inner_name,
        is_dir=False,
        size=uncompressed_size or phys_size,
        packed_size=phys_size,
        modified=mtime,
        method="Zstandard",
    )
    return info, [entry]


def list_archive(
    archive_path: str,
    password: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[ArchiveInfo, list[ArchiveEntry]]:
    """Đọc danh sách mục và thông tin kỹ thuật của tệp nén."""
    if not os.path.isfile(archive_path):
        raise SevenZError(f"Không tìm thấy tệp nén: {archive_path}")

    if is_tar_zst_path(archive_path):
        return _list_tar_zst(archive_path, cancel_event=cancel_event)

    if is_single_zst_path(archive_path):
        return _list_single_zst(archive_path)

    pw_arg = f"-p{password}" if password else "-p"
    cmd = [SEVENZ_BIN, "l", "-slt", "-sccUTF-8", pw_arg, "--", archive_path]
    rc, stdout, stderr = run_command_streaming(
        cmd, cancel_event=cancel_event, parse_7z_progress=False
    )
    combined = f"{stdout}\n{stderr}"
    if rc != 0:
        if _has_password_error(combined):
            raise PasswordRequiredError("Tệp nén được mã hóa. Vui lòng nhập đúng mật khẩu.")
        raise SevenZError(combined.strip() or f"7z trả về mã lỗi {rc}")

    return parse_slt_output(archive_path, stdout)


def _compute_total_size(sources: list[str]) -> int:
    total = 0
    for src in sources:
        p = Path(src)
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
        elif p.is_dir():
            for root, _, files in os.walk(p):
                for fn in files:
                    fp = os.path.join(root, fn)
                    try:
                        total += os.path.getsize(fp)
                    except OSError:
                        pass
    return total


def _compress_tar_pipeline(
    options: CompressOptions,
    *,
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Nén thành .tar.zst / .tar.gz / .tar.xz / .tar.bz2 bằng pipeline tar."""
    if not options.sources:
        raise SevenZError("Chưa chọn tệp hoặc thư mục nào để nén.")

    base_dir = options.working_dir or os.path.dirname(os.path.abspath(options.sources[0])) or "."
    rel_sources = []
    for src in options.sources:
        abs_src = os.path.abspath(src)
        try:
            rel_sources.append(os.path.relpath(abs_src, base_dir))
        except ValueError:
            rel_sources.append(abs_src)

    out_path = os.path.abspath(options.output_path)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    total_bytes = max(1, _compute_total_size(options.sources))

    threads = options.threads if options.threads > 0 else (os.cpu_count() or 0)
    fmt = options.fmt.lower()

    if fmt == "tar.zst":
        # Map 0..9 -> zstd level 1..19
        zstd_level = 1 if options.level <= 0 else min(19, max(1, options.level * 2 + 1))
        compressor_cmd = [
            ZSTD_BIN,
            f"-T{threads}",
            f"-{zstd_level}",
            "-f",
            "-o",
            out_path,
        ]
    elif fmt == "tar.gz":
        compressor_cmd = [
            SEVENZ_BIN,
            "a",
            "-y",
            "-si",
            "-tgzip",
            f"-mx={options.level}",
            f"-mmt={threads}" if threads > 0 else "-mmt=on",
            out_path,
        ]
    elif fmt == "tar.xz":
        compressor_cmd = [
            SEVENZ_BIN,
            "a",
            "-y",
            "-si",
            "-txz",
            f"-mx={options.level}",
            f"-mmt={threads}" if threads > 0 else "-mmt=on",
            out_path,
        ]
    elif fmt == "tar.bz2":
        compressor_cmd = [
            SEVENZ_BIN,
            "a",
            "-y",
            "-si",
            "-tbzip2",
            f"-mx={options.level}",
            f"-mmt={threads}" if threads > 0 else "-mmt=on",
            out_path,
        ]
    else:
        raise SevenZError(f"Định dạng pipeline chưa hỗ trợ: {options.fmt}")

    # Remove existing output if present so 7z -si doesn't complain
    if fmt != "tar.zst" and os.path.exists(out_path):
        try:
            os.remove(out_path)
        except OSError as exc:
            raise SevenZError(f"Không thể ghi đè tệp đích: {exc}") from exc

    if log_cb:
        log_cb(f"Đang nén {len(rel_sources)} mục sang {Path(out_path).name} ({fmt})...")

    tar_proc = subprocess.Popen(
        [TAR_BIN, "-cf", "-", "-C", base_dir, "--", *rel_sources],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_make_env(),
    )
    assert tar_proc.stdout is not None

    comp_proc = subprocess.Popen(
        compressor_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_make_env(),
    )
    assert comp_proc.stdin is not None

    bytes_sent = 0
    last_report = 0.0
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                _terminate_proc(tar_proc)
                _terminate_proc(comp_proc)
                try:
                    if os.path.exists(out_path):
                        os.remove(out_path)
                except OSError:
                    pass
                raise TaskCancelledError("Đã hủy nén tệp.")

            chunk = tar_proc.stdout.read(256 * 1024)
            if not chunk:
                break
            comp_proc.stdin.write(chunk)
            bytes_sent += len(chunk)
            now = time.monotonic()
            if progress_cb and (now - last_report >= 0.08):
                pct = min(0.99, bytes_sent / total_bytes)
                progress_cb(pct, Path(out_path).name, f"{int(pct * 100)}%")
                last_report = now

        comp_proc.stdin.close()
        tar_err = tar_proc.stderr.read().decode("utf-8", errors="replace") if tar_proc.stderr else ""
        comp_out = comp_proc.stdout.read().decode("utf-8", errors="replace") if comp_proc.stdout else ""
        comp_err = comp_proc.stderr.read().decode("utf-8", errors="replace") if comp_proc.stderr else ""

        tar_rc = tar_proc.wait()
        comp_rc = comp_proc.wait()

        if log_cb:
            for msg in (tar_err.strip(), comp_out.strip(), comp_err.strip()):
                if msg:
                    log_cb(msg)

        if tar_rc != 0 or comp_rc != 0:
            raise SevenZError((comp_err or tar_err or comp_out).strip() or "Lỗi khi nén tệp.")

        if progress_cb:
            progress_cb(1.0, Path(out_path).name, "100%")
    finally:
        for p in (tar_proc.stdout, tar_proc.stderr, comp_proc.stdout, comp_proc.stderr):
            if p:
                try:
                    p.close()
                except OSError:
                    pass
        if comp_proc.stdin and not comp_proc.stdin.closed:
            try:
                comp_proc.stdin.close()
            except OSError:
                pass


def _compress_single_zst(
    options: CompressOptions,
    *,
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Nén 1 tệp đơn lẻ thành .zst bằng /usr/bin/zstd."""
    if len(options.sources) != 1 or not os.path.isfile(options.sources[0]):
        raise SevenZError("Định dạng .zst đơn lẻ chỉ nén 1 tệp. Hãy chọn .tar.zst để nén nhiều tệp hoặc thư mục.")
    src = os.path.abspath(options.sources[0])
    out_path = os.path.abspath(options.output_path)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    threads = options.threads if options.threads > 0 else (os.cpu_count() or 0)
    zstd_level = 1 if options.level <= 0 else min(19, max(1, options.level * 2 + 1))
    cmd = [ZSTD_BIN, f"-T{threads}", f"-{zstd_level}", "-f", "-o", out_path, "--", src]
    if progress_cb:
        progress_cb(0.2, Path(src).name, "Đang nén .zst...")
    rc, stdout, stderr = run_command_streaming(
        cmd, log_cb=log_cb, cancel_event=cancel_event, parse_7z_progress=False
    )
    if rc != 0:
        raise SevenZError((stderr or stdout).strip() or f"zstd trả về mã lỗi {rc}")
    if progress_cb:
        progress_cb(1.0, Path(out_path).name, "100%")


def _compress_rar(
    options: CompressOptions,
    *,
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Nén thành .rar bằng công cụ `rar` CLI (nếu đã cài trên máy)."""
    if not has_rar_cli():
        raise SevenZError(
            "Chưa cài công cụ nén `rar` CLI trên máy.\n"
            "Mở terminal chạy: paru -S rar\n"
            "(Giải nén RAR1–5 vẫn hoạt động sẵn bằng 7z/unrar)."
        )
    base_dir = options.working_dir or os.path.dirname(os.path.abspath(options.sources[0])) or "."
    rel_sources = [os.path.relpath(os.path.abspath(s), base_dir) for s in options.sources]
    out_path = os.path.abspath(options.output_path)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    rar_level = min(5, max(0, round(options.level * 5 / 9)))
    cmd = [RAR_BIN, "a", "-r", "-y", f"-m{rar_level}"]
    if options.threads > 0:
        cmd.append(f"-mt{options.threads}")
    if options.split_volume and options.split_volume.strip():
        cmd.append(f"-v{options.split_volume.strip()}")
    if options.password:
        flag = "-hp" if options.encrypt_headers else "-p"
        cmd.append(f"{flag}{options.password}")
    cmd.extend(["--", out_path, *rel_sources])
    if progress_cb:
        progress_cb(0.15, Path(out_path).name, "Đang nén RAR...")
    rc, stdout, stderr = run_command_streaming(
        cmd, log_cb=log_cb, cancel_event=cancel_event, cwd=base_dir, parse_7z_progress=False
    )
    if rc != 0:
        raise SevenZError((stderr or stdout).strip() or f"rar trả về mã lỗi {rc}")
    if progress_cb:
        progress_cb(1.0, Path(out_path).name, "100%")


def compress(
    options: CompressOptions,
    *,
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Nén danh sách tệp/thư mục theo tùy chọn CompressOptions."""
    if not options.sources:
        raise SevenZError("Chưa chọn tệp hoặc thư mục nào để nén.")

    fmt = options.fmt.lower()
    if fmt == "zst":
        _compress_single_zst(options, progress_cb=progress_cb, log_cb=log_cb, cancel_event=cancel_event)
        return
    if fmt == "rar":
        _compress_rar(options, progress_cb=progress_cb, log_cb=log_cb, cancel_event=cancel_event)
        return
    if fmt in ("tar.zst", "tar.gz", "tar.xz", "tar.bz2"):
        _compress_tar_pipeline(
            options,
            progress_cb=progress_cb,
            log_cb=log_cb,
            cancel_event=cancel_event,
        )
        return

    base_dir = options.working_dir or os.path.dirname(os.path.abspath(options.sources[0])) or "."
    rel_sources: list[str] = []
    for src in options.sources:
        abs_src = os.path.abspath(src)
        try:
            rel_sources.append(os.path.relpath(abs_src, base_dir))
        except ValueError:
            rel_sources.append(abs_src)

    out_path = os.path.abspath(options.output_path)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)

    cmd = [
        SEVENZ_BIN,
        "a",
        "-bsp1",
        "-y",
        f"-t{fmt}",
        f"-mx={max(0, min(9, options.level))}",
    ]

    if options.threads > 0:
        cmd.append(f"-mmt={options.threads}")
    else:
        cmd.append("-mmt=on")

    if options.method and options.method.lower() != "auto":
        if fmt == "7z":
            cmd.append(f"-m0={options.method}")
        elif fmt == "zip":
            cmd.append(f"-mm={options.method}")

    if fmt == "7z":
        if options.dict_size and options.dict_size.lower() != "auto":
            cmd.append(f"-md={options.dict_size}")
        if options.word_size and options.word_size.lower() != "auto":
            cmd.append(f"-mfb={options.word_size}")
        if options.solid_size and options.solid_size.lower() != "auto":
            solid_val = options.solid_size.lower()
            if solid_val in ("non-solid", "off", "e"):
                cmd.append("-ms=off")
            elif solid_val in ("solid", "on"):
                cmd.append("-ms=on")
            else:
                cmd.append(f"-ms={options.solid_size}")
        if options.sfx and os.path.isfile(SFX_MODULE):
            cmd.append(f"-sfx{SFX_MODULE}")

    if options.split_volume and options.split_volume.strip():
        cmd.append(f"-v{options.split_volume.strip()}")

    if options.password:
        cmd.append(f"-p{options.password}")
        if fmt == "7z" and options.encrypt_headers:
            cmd.append("-mhe=on")

    cmd.extend(["--", out_path, *rel_sources])

    rc, stdout, stderr = run_command_streaming(
        cmd,
        progress_cb=progress_cb,
        log_cb=log_cb,
        cancel_event=cancel_event,
        cwd=base_dir,
    )
    if rc != 0:
        raise SevenZError((stderr or stdout).strip() or f"7z trả về mã lỗi {rc}")
    if progress_cb:
        progress_cb(1.0, Path(out_path).name, "100%")


def _extract_tar_zst(
    options: ExtractOptions,
    target_dir: str,
    *,
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    cmd = [TAR_BIN, "--zstd", "-xf", options.archive_path, "-C", target_dir]
    if options.overwrite_mode == "skip":
        cmd.append("--skip-old-files")
    if options.members:
        cmd.append("--")
        cmd.extend(options.members)

    if progress_cb:
        progress_cb(0.1, Path(options.archive_path).name, "Đang giải nén .tar.zst...")
    rc, stdout, stderr = run_command_streaming(
        cmd,
        progress_cb=None,
        log_cb=log_cb,
        cancel_event=cancel_event,
        parse_7z_progress=False,
    )
    if rc != 0:
        raise SevenZError((stderr or stdout).strip() or f"tar trả về mã lỗi {rc}")
    if progress_cb:
        progress_cb(1.0, Path(target_dir).name, "100%")
    return target_dir


def _extract_single_zst(
    options: ExtractOptions,
    target_dir: str,
    *,
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    inner_name = os.path.basename(options.archive_path)
    if inner_name.lower().endswith(".zst"):
        inner_name = inner_name[:-4] or "data"
    out_file = os.path.join(target_dir, inner_name)
    if options.overwrite_mode == "skip" and os.path.exists(out_file):
        if progress_cb:
            progress_cb(1.0, inner_name, "100%")
        return target_dir
    cmd = [ZSTD_BIN, "-d", "-f", "-o", out_file, "--", options.archive_path]
    if progress_cb:
        progress_cb(0.2, inner_name, "Đang giải nén .zst...")
    rc, stdout, stderr = run_command_streaming(
        cmd, log_cb=log_cb, cancel_event=cancel_event, parse_7z_progress=False
    )
    if rc != 0:
        raise SevenZError((stderr or stdout).strip() or f"zstd trả về mã lỗi {rc}")
    if progress_cb:
        progress_cb(1.0, inner_name, "100%")
    return target_dir


def extract(
    options: ExtractOptions,
    *,
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """Giải nén toàn bộ hoặc một số mục từ tệp nén. Trả về thư mục đích cuối cùng."""
    target_dir = options.dest_dir
    if options.create_subfolder:
        target_dir = os.path.join(target_dir, get_archive_stem(options.archive_path))
    os.makedirs(target_dir, exist_ok=True)

    if is_tar_zst_path(options.archive_path):
        return _extract_tar_zst(
            options,
            target_dir,
            progress_cb=progress_cb,
            log_cb=log_cb,
            cancel_event=cancel_event,
        )

    if is_single_zst_path(options.archive_path):
        return _extract_single_zst(
            options,
            target_dir,
            progress_cb=progress_cb,
            log_cb=log_cb,
            cancel_event=cancel_event,
        )

    overwrite_map = {
        "overwrite": "-aoa",
        "skip": "-aos",
        "rename_extract": "-aou",
        "rename_existing": "-aot",
    }
    ao_flag = overwrite_map.get(options.overwrite_mode, "-aou")
    subcmd = "x" if options.full_paths else "e"
    pw_arg = f"-p{options.password}" if options.password else "-p"

    cmd = [
        SEVENZ_BIN,
        subcmd,
        "-bsp1",
        "-y",
        ao_flag,
        pw_arg,
        f"-o{target_dir}",
        "--",
        options.archive_path,
    ]
    if options.members:
        cmd.extend(options.members)

    rc, stdout, stderr = run_command_streaming(
        cmd,
        progress_cb=progress_cb,
        log_cb=log_cb,
        cancel_event=cancel_event,
    )
    combined = f"{stdout}\n{stderr}"
    if rc != 0:
        if _has_password_error(combined):
            raise PasswordRequiredError("Sai mật khẩu hoặc tệp nén được mã hóa.")
        # Fallback to unrar CLI for tricky RAR archives if installed
        if is_rar_path(options.archive_path) and has_unrar_cli():
            ur_sub = "x" if options.full_paths else "e"
            ur_ov = "-o+" if options.overwrite_mode == "overwrite" else "-o-"
            ur_pw = f"-p{options.password}" if options.password else "-p-"
            ur_cmd = [UNRAR_BIN, ur_sub, ur_ov, ur_pw, "-y", options.archive_path]
            if options.members:
                ur_cmd.extend(options.members)
            ur_cmd.append(target_dir + os.sep)
            ur_rc, ur_out, ur_err = run_command_streaming(
                ur_cmd, log_cb=log_cb, cancel_event=cancel_event, parse_7z_progress=False
            )
            if ur_rc == 0:
                if progress_cb:
                    progress_cb(1.0, Path(target_dir).name, "100%")
                return target_dir
            ur_combined = f"{ur_out}\n{ur_err}"
            if _has_password_error(ur_combined):
                raise PasswordRequiredError("Sai mật khẩu hoặc tệp RAR được mã hóa.")
        raise SevenZError(combined.strip() or f"7z trả về mã lỗi {rc}")
    if progress_cb:
        progress_cb(1.0, Path(target_dir).name, "100%")
    return target_dir


def extract_single_member(
    archive_path: str,
    member_path: str,
    dest_dir: str,
    *,
    password: str = "",
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """Giải nén đúng 1 mục trong gói nén vào dest_dir và trả về đường dẫn tệp thực tế."""
    norm_member = member_path.replace("\\", "/").strip("/")
    os.makedirs(dest_dir, exist_ok=True)
    extract(
        ExtractOptions(
            archive_path=archive_path,
            dest_dir=dest_dir,
            members=[norm_member],
            overwrite_mode="overwrite",
            password=password,
            create_subfolder=False,
            full_paths=True,
        ),
        cancel_event=cancel_event,
    )
    expected = os.path.join(dest_dir, norm_member)
    if os.path.isfile(expected):
        return expected
    # Fallback search by basename if archive stored leading ./ or different separators
    target_name = os.path.basename(norm_member)
    for root, _, files in os.walk(dest_dir):
        if target_name in files:
            return os.path.join(root, target_name)
    raise SevenZError(f"Không tìm thấy tệp sau khi giải nén: {norm_member}")


def smart_extract(
    archive_path: str,
    dest_dir: str,
    *,
    tree: Optional[object] = None,
    members: Optional[list[str]] = None,
    overwrite_mode: str = "rename_extract",
    password: str = "",
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """Giải nén thông minh (kiểu Bandizip/NanaZip): tránh tạo thư mục lồng 2 lớp."""
    if members:
        return extract(
            ExtractOptions(
                archive_path=archive_path,
                dest_dir=dest_dir,
                members=members,
                overwrite_mode=overwrite_mode,
                password=password,
                create_subfolder=False,
                full_paths=True,
            ),
            progress_cb=progress_cb,
            log_cb=log_cb,
            cancel_event=cancel_event,
        )

    from arc7.core.vfs import ArchiveTree  # local import avoids cycle

    arc_tree: ArchiveTree
    if isinstance(tree, ArchiveTree):
        arc_tree = tree
    else:
        _, entries = list_archive(archive_path, password=password or None, cancel_event=cancel_event)
        arc_tree = ArchiveTree(entries)

    create_subfolder = arc_tree.should_create_subfolder_for_smart_extract()
    return extract(
        ExtractOptions(
            archive_path=archive_path,
            dest_dir=dest_dir,
            members=None,
            overwrite_mode=overwrite_mode,
            password=password,
            create_subfolder=create_subfolder,
            full_paths=True,
        ),
        progress_cb=progress_cb,
        log_cb=log_cb,
        cancel_event=cancel_event,
    )


def add_to_archive(
    archive_path: str,
    sources: list[str],
    *,
    inner_prefix: str = "",
    password: str = "",
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Thêm tệp/thư mục vào tệp nén hỗ trợ ghi (7z, zip, tar, wim)."""
    if not sources:
        return

    pw_args = [f"-p{password}"] if password else []
    prefix = inner_prefix.strip("/").replace("\\", "/")

    if prefix:
        with tempfile.TemporaryDirectory(prefix="arc7_stage_") as stage_dir:
            nested = os.path.join(stage_dir, prefix)
            os.makedirs(nested, exist_ok=True)
            for src in sources:
                abs_src = os.path.abspath(src)
                dst = os.path.join(nested, os.path.basename(abs_src))
                os.symlink(abs_src, dst)
            top_name = prefix.split("/", 1)[0]
            cmd = [SEVENZ_BIN, "a", "-bsp1", "-y", *pw_args, "--", os.path.abspath(archive_path), top_name]
            rc, stdout, stderr = run_command_streaming(
                cmd,
                progress_cb=progress_cb,
                log_cb=log_cb,
                cancel_event=cancel_event,
                cwd=stage_dir,
            )
    else:
        base_dir = os.path.dirname(os.path.abspath(sources[0])) or "."
        rel_sources = [os.path.relpath(os.path.abspath(s), base_dir) for s in sources]
        cmd = [SEVENZ_BIN, "a", "-bsp1", "-y", *pw_args, "--", os.path.abspath(archive_path), *rel_sources]
        rc, stdout, stderr = run_command_streaming(
            cmd,
            progress_cb=progress_cb,
            log_cb=log_cb,
            cancel_event=cancel_event,
            cwd=base_dir,
        )

    combined = f"{stdout}\n{stderr}"
    if rc != 0:
        if _has_password_error(combined):
            raise PasswordRequiredError("Sai mật khẩu hoặc không thể sửa tệp nén mã hóa.")
        raise SevenZError(combined.strip() or f"7z trả về mã lỗi {rc}")
    if progress_cb:
        progress_cb(1.0, Path(archive_path).name, "100%")


def delete_from_archive(
    archive_path: str,
    members: list[str],
    *,
    password: str = "",
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Xóa một hoặc nhiều mục bên trong tệp nén hỗ trợ ghi."""
    if not members:
        return
    pw_args = [f"-p{password}"] if password else []
    cmd = [SEVENZ_BIN, "d", "-bsp1", "-y", *pw_args, "--", archive_path, *members]
    rc, stdout, stderr = run_command_streaming(
        cmd,
        progress_cb=progress_cb,
        log_cb=log_cb,
        cancel_event=cancel_event,
    )
    combined = f"{stdout}\n{stderr}"
    if rc != 0:
        if _has_password_error(combined):
            raise PasswordRequiredError("Sai mật khẩu hoặc không thể xóa trong tệp nén mã hóa.")
        raise SevenZError(combined.strip() or f"7z trả về mã lỗi {rc}")
    if progress_cb:
        progress_cb(1.0, Path(archive_path).name, "100%")


def rename_in_archive(
    archive_path: str,
    old_path: str,
    new_path: str,
    *,
    password: str = "",
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Đổi tên một mục bên trong tệp nén hỗ trợ ghi."""
    pw_args = [f"-p{password}"] if password else []
    cmd = [SEVENZ_BIN, "rn", "-y", *pw_args, "--", archive_path, old_path, new_path]
    rc, stdout, stderr = run_command_streaming(
        cmd,
        cancel_event=cancel_event,
        parse_7z_progress=False,
    )
    combined = f"{stdout}\n{stderr}"
    if rc != 0:
        if _has_password_error(combined):
            raise PasswordRequiredError("Sai mật khẩu hoặc không thể đổi tên trong tệp nén mã hóa.")
        raise SevenZError(combined.strip() or f"7z trả về mã lỗi {rc}")


def test_archive(
    archive_path: str,
    *,
    password: str = "",
    progress_cb: Optional[ProgressCallback] = None,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[bool, str]:
    """Kiểm tra tính toàn vẹn của tệp nén (`7z t` / `zstd -t`)."""
    if is_tar_zst_path(archive_path) or is_single_zst_path(archive_path):
        cmd = [ZSTD_BIN, "-t", "-v", "--", archive_path]
        rc, stdout, stderr = run_command_streaming(
            cmd,
            progress_cb=None,
            log_cb=log_cb,
            cancel_event=cancel_event,
            parse_7z_progress=False,
        )
        combined = f"{stdout}\n{stderr}".strip()
        if progress_cb:
            progress_cb(1.0, Path(archive_path).name, "100%")
        return rc == 0, combined

    pw_arg = f"-p{password}" if password else "-p"
    cmd = [SEVENZ_BIN, "t", "-bsp1", "-y", pw_arg, "--", archive_path]
    rc, stdout, stderr = run_command_streaming(
        cmd,
        progress_cb=progress_cb,
        log_cb=log_cb,
        cancel_event=cancel_event,
    )
    combined = f"{stdout}\n{stderr}".strip()
    if rc != 0 and _has_password_error(combined):
        raise PasswordRequiredError("Tệp nén được mã hóa. Vui lòng nhập đúng mật khẩu.")
    return rc == 0, combined


def compute_hashes(
    paths: list[str],
    algorithms: Optional[list[str]] = None,
    *,
    progress_cb: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> list[HashResult]:
    """Tính mã băm cho danh sách tệp bằng `7z h -scrc*`."""
    results: list[HashResult] = []
    wanted = {a.upper(): a for a in (algorithms or DEFAULT_HASH_ALGORITHMS)}
    total = max(1, len(paths))

    for idx, path in enumerate(paths):
        if cancel_event is not None and cancel_event.is_set():
            raise TaskCancelledError("Đã hủy tính mã băm.")
        if progress_cb:
            progress_cb(idx / total, os.path.basename(path), f"{idx + 1}/{total}")

        cmd = [SEVENZ_BIN, "h", "-scrc*", "--", path]
        rc, stdout, stderr = run_command_streaming(
            cmd,
            cancel_event=cancel_event,
            parse_7z_progress=False,
        )
        if rc != 0:
            raise SevenZError((stderr or stdout).strip() or f"Không thể tính hash cho {path}")

        file_size = 0
        hashes: dict[str, str] = {}
        for line in stdout.splitlines():
            sm = _HASH_SIZE_RE.match(line.strip())
            if sm:
                file_size = int(sm.group(1))
                continue
            hm = _HASH_SUMMARY_RE.match(line.strip())
            if hm:
                algo_raw = hm.group(1)
                digest = hm.group(2)
                if algo_raw.upper() in wanted:
                    hashes[wanted[algo_raw.upper()]] = digest.lower() if algo_raw.upper() not in ("CRC32", "CRC64", "XXH64") else digest.upper()

        results.append(HashResult(path=path, size=file_size, hashes=hashes))

    if progress_cb:
        progress_cb(1.0, "", "100%")
    return results


def run_benchmark(
    threads: Optional[int] = None,
    iterations: int = 1,
    *,
    log_cb: Optional[LogCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """Chạy benchmark tốc độ CPU với `7z b`."""
    cmd = [SEVENZ_BIN, "b", str(max(1, iterations))]
    if threads and threads > 0:
        cmd.append(f"-mmt{threads}")
    rc, stdout, stderr = run_command_streaming(
        cmd,
        log_cb=log_cb,
        cancel_event=cancel_event,
        parse_7z_progress=False,
    )
    combined = f"{stdout}\n{stderr}".strip()
    if rc != 0:
        raise SevenZError(combined or f"Benchmark trả về mã lỗi {rc}")
    return combined
