"""Kiểm thử thực tế core engine 7z, tar, zstd và mã hóa AES-256."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from arc7.core.models import CompressOptions, ExtractOptions
from arc7.core.sevenz_engine import (
    PasswordRequiredError,
    add_to_archive,
    compute_hashes,
    delete_from_archive,
    extract,
    extract_single_member,
    list_archive,
    rename_in_archive,
    smart_extract,
    test_archive,
    compress,
)


class TestSevenZEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="arc7_test_")
        self.root = Path(self.tmp.name)
        self.src_dir = self.root / "dữ liệu mẫu"
        self.src_dir.mkdir(parents=True)
        (self.src_dir / "tài liệu tiếng việt.txt").write_text(
            "Xin chào Arc7! " * 200, encoding="utf-8"
        )
        sub = self.src_dir / "thư mục con"
        sub.mkdir()
        (sub / "ghi_chú.md").write_text("# Ghi chú\nNội dung kiểm thử.\n" * 50, encoding="utf-8")
        (self.src_dir / "data.bin").write_bytes(bytes(range(256)) * 64)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_7z_compress_list_test_extract_vietnamese(self) -> None:
        arc_path = str(self.root / "backup_việt.7z")
        progress_events: list[float] = []

        compress(
            CompressOptions(
                sources=[str(self.src_dir)],
                output_path=arc_path,
                fmt="7z",
                level=5,
                method="LZMA2",
                threads=2,
                working_dir=str(self.root),
            ),
            progress_cb=lambda pct, item, detail: progress_events.append(pct),
        )
        self.assertTrue(os.path.isfile(arc_path))
        self.assertTrue(progress_events and progress_events[-1] == 1.0)

        info, entries = list_archive(arc_path)
        self.assertEqual(info.archive_type, "7z")
        paths = {e.path for e in entries}
        self.assertIn("dữ liệu mẫu/tài liệu tiếng việt.txt", paths)
        self.assertIn("dữ liệu mẫu/thư mục con/ghi_chú.md", paths)

        ok, log = test_archive(arc_path)
        self.assertTrue(ok, msg=log)

        out_dir = self.root / "extracted_7z"
        final_dir = extract(
            ExtractOptions(
                archive_path=arc_path,
                dest_dir=str(out_dir),
                create_subfolder=True,
                overwrite_mode="overwrite",
            )
        )
        extracted_file = Path(final_dir) / "dữ liệu mẫu" / "tài liệu tiếng việt.txt"
        self.assertTrue(extracted_file.is_file())
        self.assertEqual(extracted_file.read_text(encoding="utf-8"), "Xin chào Arc7! " * 200)

    def test_encrypted_7z_header_password_flow(self) -> None:
        arc_path = str(self.root / "secret.7z")
        compress(
            CompressOptions(
                sources=[str(self.src_dir / "tài liệu tiếng việt.txt")],
                output_path=arc_path,
                fmt="7z",
                level=5,
                password="MậtKhẩu@123",
                encrypt_headers=True,
                working_dir=str(self.src_dir),
            )
        )
        with self.assertRaises(PasswordRequiredError):
            list_archive(arc_path, password=None)

        with self.assertRaises(PasswordRequiredError):
            list_archive(arc_path, password="wrong")

        info, entries = list_archive(arc_path, password="MậtKhẩu@123")
        self.assertTrue(info.encrypted_headers or any(e.encrypted for e in entries))
        self.assertEqual(entries[0].name, "tài liệu tiếng việt.txt")

        ok, _ = test_archive(arc_path, password="MậtKhẩu@123")
        self.assertTrue(ok)

        out_dir = self.root / "extracted_enc"
        extract(
            ExtractOptions(
                archive_path=arc_path,
                dest_dir=str(out_dir),
                password="MậtKhẩu@123",
            )
        )
        self.assertTrue((out_dir / "tài liệu tiếng việt.txt").is_file())

    def test_zip_add_rename_delete(self) -> None:
        arc_path = str(self.root / "sample.zip")
        compress(
            CompressOptions(
                sources=[str(self.src_dir / "data.bin")],
                output_path=arc_path,
                fmt="zip",
                level=5,
                working_dir=str(self.src_dir),
            )
        )
        extra = self.root / "extra.txt"
        extra.write_text("Thêm mới vào zip", encoding="utf-8")

        add_to_archive(arc_path, [str(extra)], inner_prefix="nested/dir")
        _, entries = list_archive(arc_path)
        paths = {e.path for e in entries}
        self.assertIn("nested/dir/extra.txt", paths)

        rename_in_archive(arc_path, "nested/dir/extra.txt", "nested/dir/renamed.txt")
        _, entries = list_archive(arc_path)
        paths = {e.path for e in entries}
        self.assertIn("nested/dir/renamed.txt", paths)
        self.assertNotIn("nested/dir/extra.txt", paths)

        delete_from_archive(arc_path, ["nested/dir/renamed.txt"])
        _, entries = list_archive(arc_path)
        paths = {e.path for e in entries}
        self.assertNotIn("nested/dir/renamed.txt", paths)

    def test_tar_zst_and_tar_xz_roundtrip(self) -> None:
        for fmt, ext in (("tar.zst", ".tar.zst"), ("tar.xz", ".tar.xz")):
            arc_path = str(self.root / f"bundle{ext}")
            compress(
                CompressOptions(
                    sources=[str(self.src_dir)],
                    output_path=arc_path,
                    fmt=fmt,
                    level=3,
                    threads=2,
                    working_dir=str(self.root),
                )
            )
            self.assertTrue(os.path.isfile(arc_path))
            info, entries = list_archive(arc_path)
            if fmt == "tar.zst":
                self.assertEqual(info.archive_type, "tar.zst")
                self.assertTrue(any("ghi_chú.md" in e.path for e in entries))
                ok, _ = test_archive(arc_path)
                self.assertTrue(ok)
                out_dir = self.root / "out_zst"
                extract(ExtractOptions(archive_path=arc_path, dest_dir=str(out_dir)))
                self.assertTrue((out_dir / "dữ liệu mẫu" / "thư mục con" / "ghi_chú.md").is_file())
            else:
                self.assertEqual(info.archive_type, "xz")
                ok, _ = test_archive(arc_path)
                self.assertTrue(ok)

    def test_split_volume_7z(self) -> None:
        big = self.root / "big.bin"
        big.write_bytes(os.urandom(300 * 1024))
        arc_base = str(self.root / "split.7z")
        compress(
            CompressOptions(
                sources=[str(big)],
                output_path=arc_base,
                fmt="7z",
                level=0,
                split_volume="120k",
                working_dir=str(self.root),
            )
        )
        part1 = self.root / "split.7z.001"
        part2 = self.root / "split.7z.002"
        self.assertTrue(part1.is_file())
        self.assertTrue(part2.is_file())

        info, entries = list_archive(str(part1))
        self.assertEqual(entries[0].name, "big.bin")
        self.assertGreaterEqual(info.volumes, 2)

    def test_compute_hashes(self) -> None:
        target = self.src_dir / "tài liệu tiếng việt.txt"
        expected_sha256 = hashlib.sha256(target.read_bytes()).hexdigest()
        expected_md5 = hashlib.md5(target.read_bytes()).hexdigest()

        results = compute_hashes([str(target)])
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual(res.size, target.stat().st_size)
        self.assertEqual(res.hashes.get("SHA256"), expected_sha256)
        self.assertEqual(res.hashes.get("MD5"), expected_md5)
        self.assertIn("CRC32", res.hashes)
        self.assertIn("BLAKE2sp", res.hashes)
        self.assertIn("XXH64", res.hashes)

    def test_smart_extract_single_root_vs_multiple_root(self) -> None:
        # Case 1: Single root folder -> no extra subfolder created
        single_arc = str(self.root / "single_root.7z")
        compress(
            CompressOptions(
                sources=[str(self.src_dir)],
                output_path=single_arc,
                fmt="7z",
                level=3,
                working_dir=str(self.root),
            )
        )
        out1 = self.root / "smart1"
        final1 = smart_extract(single_arc, str(out1))
        self.assertEqual(Path(final1), out1)
        self.assertTrue((out1 / "dữ liệu mẫu" / "tài liệu tiếng việt.txt").is_file())
        self.assertFalse((out1 / "single_root").exists())

        # Case 2: Multiple top-level files -> wrapped inside <stem>/
        multi_arc = str(self.root / "multi_root.zip")
        f1 = self.root / "one.txt"
        f2 = self.root / "two.txt"
        f1.write_text("1", encoding="utf-8")
        f2.write_text("2", encoding="utf-8")
        compress(
            CompressOptions(
                sources=[str(f1), str(f2)],
                output_path=multi_arc,
                fmt="zip",
                level=3,
                working_dir=str(self.root),
            )
        )
        out2 = self.root / "smart2"
        final2 = smart_extract(multi_arc, str(out2))
        self.assertEqual(Path(final2), out2 / "multi_root")
        self.assertTrue((out2 / "multi_root" / "one.txt").is_file())
        self.assertTrue((out2 / "multi_root" / "two.txt").is_file())

    def test_extract_single_member_7z_and_tar_zst(self) -> None:
        arc_7z = str(self.root / "preview.7z")
        arc_zst = str(self.root / "preview.tar.zst")
        compress(CompressOptions(sources=[str(self.src_dir)], output_path=arc_7z, fmt="7z", level=3, working_dir=str(self.root)))
        compress(CompressOptions(sources=[str(self.src_dir)], output_path=arc_zst, fmt="tar.zst", level=3, working_dir=str(self.root)))

        p_7z = extract_single_member(arc_7z, "dữ liệu mẫu/thư mục con/ghi_chú.md", str(self.root / "pv7z"))
        self.assertTrue(os.path.isfile(p_7z))
        self.assertIn("Ghi chú", Path(p_7z).read_text(encoding="utf-8"))

        p_zst = extract_single_member(arc_zst, "dữ liệu mẫu/thư mục con/ghi_chú.md", str(self.root / "pvzst"))
        self.assertTrue(os.path.isfile(p_zst))
        self.assertIn("Ghi chú", Path(p_zst).read_text(encoding="utf-8"))

    def test_single_zst_roundtrip(self) -> None:
        src = self.src_dir / "tài liệu tiếng việt.txt"
        arc_zst = str(self.root / "tài liệu tiếng việt.txt.zst")
        compress(
            CompressOptions(
                sources=[str(src)],
                output_path=arc_zst,
                fmt="zst",
                level=3,
                threads=2,
            )
        )
        self.assertTrue(os.path.isfile(arc_zst))
        info, entries = list_archive(arc_zst)
        self.assertEqual(info.archive_type, "zst")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].name, "tài liệu tiếng việt.txt")

        ok, log = test_archive(arc_zst)
        self.assertTrue(ok, msg=log)

        out_dir = self.root / "out_single_zst"
        extract(ExtractOptions(archive_path=arc_zst, dest_dir=str(out_dir)))
        out_file = out_dir / "tài liệu tiếng việt.txt"
        self.assertTrue(out_file.is_file())
        self.assertEqual(out_file.read_text(encoding="utf-8"), src.read_text(encoding="utf-8"))

    def test_rar_compress_reports_missing_cli_gracefully(self) -> None:
        from arc7.core.sevenz_engine import SevenZError, has_rar_cli
        if has_rar_cli():
            return
        src = self.src_dir / "tài liệu tiếng việt.txt"
        with self.assertRaises(SevenZError) as ctx:
            compress(
                CompressOptions(
                    sources=[str(src)],
                    output_path=str(self.root / "out.rar"),
                    fmt="rar",
                )
            )
        self.assertIn("paru -S rar", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
