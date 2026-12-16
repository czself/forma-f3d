"""所有文件均在临时目录合成，桌面启动器只核对参数，不会实际运行。"""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
from file_actions import copy_name, copy_original, launch_folder, launch_window


class FileActionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "夹具 2 [甲] & 乙.SLDASM"
        self.data = b"\x00model\xff" * 170000
        self.source.write_bytes(self.data)

    def tearDown(self):
        self.assertEqual(self.source.read_bytes(), self.data)

    def test_same_format_and_suggestion(self):
        first = self.root / copy_name(self.source)
        self.assertEqual(first.name, "夹具 2 [甲] & 乙-副本.SLDASM")
        self.assertEqual(copy_original(self.source, first), first)
        self.assertEqual(first.read_bytes(), self.data)
        self.assertFalse(first.samefile(self.source))
        self.assertEqual(first.stat().st_mode & 0o077, 0)
        second = self.root / copy_name(self.source)
        self.assertEqual(second.name, "夹具 2 [甲] & 乙-副本2.SLDASM")
        lower = second.with_suffix(".sldasm")
        copy_original(self.source, lower)
        self.assertEqual(lower.read_bytes(), self.data)
        self.assertCountEqual(self.root.iterdir(), [self.source, first, lower])

    def test_never_overwrite_including_links(self):
        other = self.root / "已有.sldasm"
        other.write_bytes(b"keep")
        hard = self.root / "硬链接.sldasm"
        hard.hardlink_to(self.source)
        link = self.root / "软链接.sldasm"
        link.symlink_to(other)
        broken = self.root / "失效链接.sldasm"
        missing = self.root / "不存在.sldasm"
        broken.symlink_to(missing)
        for path in [self.source, other, hard, link, broken]:
            with self.subTest(path=path), self.assertRaises(FileExistsError):
                copy_original(self.source, path)
        self.assertEqual(other.read_bytes(), b"keep")
        self.assertTrue(hard.samefile(self.source))
        self.assertTrue(link.is_symlink() and broken.is_symlink())
        self.assertFalse(missing.exists())

    def test_reject_format_change_and_locks(self):
        for target in ["伪转换.step", "无扩展名", "~$锁文件.SLDASM"]:
            with self.subTest(target=target), self.assertRaises(ValueError):
                copy_original(self.source, self.root / target)
            self.assertFalse((self.root / target).exists())

    def test_reject_special_source(self):
        fifo = self.root / "管道.sldasm"
        os.mkfifo(fifo)
        target = self.root / "副本.SLDASM"
        with self.assertRaises(ValueError):
            copy_original(fifo, target)
        self.assertFalse(target.exists())
        linked = self.root / "链接.sldasm"
        linked.symlink_to(self.source)
        with self.assertRaises(OSError):
            copy_original(linked, target)
        self.assertFalse(target.exists())

    def test_failed_write_cleans_own_partial_only(self):
        target = self.root / "副本.SLDASM"

        def fail(reader, writer, length):
            writer.write(reader.read(2))
            raise OSError("模拟写入失败")

        with patch("file_actions.shutil.copyfileobj", side_effect=fail), self.assertRaises(OSError):
            copy_original(self.source, target)
        self.assertFalse(target.exists())

        def replaced(*args, **kwargs):
            target.unlink()
            target.write_bytes(b"new")
            raise OSError("模拟路径被占用")

        with patch("file_actions.shutil.copyfileobj", side_effect=replaced), self.assertRaises(OSError):
            copy_original(self.source, target)
        self.assertEqual(target.read_bytes(), b"new")

    def test_changed_source_is_reported(self):
        target = self.root / "副本.SLDASM"

        def truncate(reader, writer, length):
            writer.write(reader.read(2))

        with patch("file_actions.shutil.copyfileobj", side_effect=truncate), self.assertRaises(ValueError):
            copy_original(self.source, target)
        self.assertFalse(target.exists())

    def test_replaced_paths_cannot_be_reported_as_success(self):
        source = self.root / "正在编辑.sldprt"
        target = self.root / "副本.sldprt"

        def replace_during_copy(reader, writer, length):
            writer.write(reader.read())
            path.unlink()
            path.write_bytes(b"new")

        for path in (source, target):
            source.write_bytes(b"old")
            with self.subTest(path=path), patch("file_actions.shutil.copyfileobj", side_effect=replace_during_copy):
                with self.assertRaises(ValueError):
                    copy_original(source, target)
            self.assertEqual(path.read_bytes(), b"new")
            if path == source:
                self.assertFalse(target.exists())

    @patch("file_actions.subprocess.Popen")
    def test_independent_window_and_folder_without_shell(self, start):
        launch_window(self.source)
        command = start.call_args.args[0]
        self.assertEqual(len(command), 3)
        self.assertEqual(command[0], sys.executable)
        self.assertEqual(Path(command[1]).name, "forma-f3d-studio.py")
        self.assertEqual(command[2], str(self.source))
        self.assertNotIn("shell", start.call_args.kwargs)
        launch_folder(self.source)
        self.assertEqual(start.call_args.args[0], ["xdg-open", str(self.root)])
        self.assertNotIn("shell", start.call_args.kwargs)
