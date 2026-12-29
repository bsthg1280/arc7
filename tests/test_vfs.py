"""Kiểm thử hệ thống tệp ảo ArchiveTree, breadcrumb và định dạng."""

from __future__ import annotations

import unittest

from arc7.core.formatting import (
    format_ratio,
    format_size,
    get_archive_stem,
    is_archive_path,
    is_image_previewable,
    is_text_previewable,
    is_writable_archive,
)
from arc7.core.models import ArchiveEntry
from arc7.core.vfs import (
    ArchiveTree,
    PaneLocation,
    build_archive_search_items,
    get_archive_only_breadcrumbs,
    get_breadcrumbs,
)


class TestVFSAndFormatting(unittest.TestCase):
    def test_archive_tree_synthesizes_missing_dirs(self) -> None:
        # Simulate a zip/tar archive containing only leaf file paths
        entries = [
            ArchiveEntry(path="a/b/c/file1.txt", name="file1.txt", is_dir=False, size=100, packed_size=40),
            ArchiveEntry(path="a/b/file2.txt", name="file2.txt", is_dir=False, size=200, packed_size=100),
            ArchiveEntry(path="root.md", name="root.md", is_dir=False, size=50, packed_size=25),
        ]
        tree = ArchiveTree(entries)
        root_items = tree.list_dir("")
        self.assertEqual([e.name for e in root_items], ["a", "root.md"])
        self.assertTrue(root_items[0].is_dir)
        self.assertEqual(root_items[0].size, 300)
        self.assertEqual(root_items[0].packed_size, 140)

        b_items = tree.list_dir("a/b")
        self.assertEqual([e.name for e in b_items], ["c", "file2.txt"])
        self.assertEqual(b_items[0].size, 100)

        search_res = tree.search("file1")
        self.assertEqual(len(search_res), 1)
        self.assertEqual(search_res[0].path, "a/b/c/file1.txt")

    def test_breadcrumbs_for_archive(self) -> None:
        loc = PaneLocation(
            kind="archive",
            local_dir="/home/thang/Downloads",
            archive_path="/home/thang/Downloads/project.tar.zst",
            inner_dir="src/ui",
        )
        crumbs = get_breadcrumbs(loc)
        labels = [c[0] for c in crumbs]
        self.assertEqual(labels, ["/", "home", "thang", "Downloads", "project.tar.zst", "src", "ui"])
        archive_flags = [c[2] for c in crumbs]
        self.assertEqual(archive_flags.count(True), 1)
        self.assertTrue(crumbs[4][2])

        p1 = loc.parent()
        assert p1 is not None
        self.assertEqual(p1.inner_dir, "src")
        p2 = p1.parent()
        assert p2 is not None
        self.assertEqual(p2.inner_dir, "")
        p3 = p2.parent()
        assert p3 is not None
        self.assertFalse(p3.is_archive)
        self.assertEqual(p3.local_dir, "/home/thang/Downloads")

    def test_formatting_helpers(self) -> None:
        self.assertEqual(format_size(512), "512 B")
        self.assertEqual(format_size(2048), "2.00 KiB")
        self.assertEqual(format_ratio(1000, 250), "-75.0%")
        self.assertEqual(get_archive_stem("/tmp/backup.tar.zst"), "backup")
        self.assertEqual(get_archive_stem("/tmp/data.7z.001"), "data")
        self.assertTrue(is_archive_path("foo.tar.zst"))
        self.assertTrue(is_archive_path("bar.rar"))
        self.assertTrue(is_writable_archive("a.7z"))
        self.assertFalse(is_writable_archive("a.rar"))
        self.assertFalse(is_writable_archive("a.tar.zst"))
        self.assertTrue(is_image_previewable("photo.PNG"))
        self.assertFalse(is_image_previewable("doc.pdf"))
        self.assertTrue(is_text_previewable("notes.md"))
        self.assertTrue(is_text_previewable("main.py"))
        self.assertFalse(is_text_previewable("binary.bin"))
        # Extended 7z formats
        for fn in (
            "setup.msi", "help.chm", "disk.qcow2", "vm.vmdk", "drive.vdi",
            "win.vhdx", "root.ext4", "part.ntfs", "mac.apfs", "pkg.xip",
            "installer.pkg", "old.taz", "app.exe", "firmware.scap",
        ):
            self.assertTrue(is_archive_path(fn), msg=f"Should recognize {fn}")

    def test_archive_tree_stats_and_archive_only_breadcrumbs(self) -> None:
        entries = [
            ArchiveEntry(path="proj/src/app.py", name="app.py", is_dir=False, size=400, packed_size=120),
            ArchiveEntry(path="proj/README.md", name="README.md", is_dir=False, size=100, packed_size=50),
        ]
        tree = ArchiveTree(entries)
        self.assertEqual(tree.total_files, 2)
        self.assertEqual(tree.total_uncompressed_size, 500)
        self.assertEqual(tree.total_packed_size, 170)
        self.assertFalse(tree.should_create_subfolder_for_smart_extract())
        dirs = [d.path for d in tree.all_directories()]
        self.assertEqual(dirs, ["proj", "proj/src"])
        counts = tree.dir_file_counts()
        self.assertEqual(counts[""], 1)
        self.assertEqual(counts["proj"], 2)
        self.assertEqual(counts["proj/src"], 1)

        search_items = build_archive_search_items("/tmp/x.7z", tree, "app")
        self.assertEqual(len(search_items), 1)
        self.assertEqual(search_items[0].name, "app.py")
        self.assertEqual(search_items[0].type_display, "proj/src")

        crumbs = get_archive_only_breadcrumbs("x.7z", "proj/src")
        self.assertEqual(crumbs, [("x.7z", ""), ("proj", "proj"), ("src", "proj/src")])


if __name__ == "__main__":
    unittest.main()
