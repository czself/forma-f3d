"""文件分组、自然排序和批量拖入。"""
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
from file_browser import FileBrowser, filter_files, folder_files, nearby


class BrowserTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for name in ("支架100.SLDPRT", "支架10.step", "支架2.STP", "装配.SLDASM",
                     "支架02.stl","1.JPG","08.PDF","1.dxf","零件.ff3d",".隐藏.step","script.py"):
            (self.root/name).touch()
        (self.root/"目录.stp").mkdir()
        (self.root/"链接.step").symlink_to(self.root/"支架10.step")

    def test_only_same_kind_natural_order(self):
        names=[p.name for p in nearby(self.root/"支架2.STP")]
        self.assertEqual(names,["支架2.STP","支架02.stl","支架10.step","支架100.SLDPRT","装配.SLDASM"])
        self.assertEqual(nearby(self.root/"1.JPG"), [self.root/"1.JPG"])
        self.assertEqual(nearby(self.root/"1.dxf"), [self.root/"1.dxf",self.root/"08.PDF"])

    def test_batch_is_ordered_and_navigates_from_original_sw_file(self):
        original=self.root/"支架100.SLDPRT"
        preview=self.root/"cache"/"model.step"
        opened=[]
        app=SimpleNamespace(file=preview,sw_files={preview:(original,{})},mode="view",
                            linked_view=None,assembly=None,measurement=None,comparison=None,
                            task=None,load=opened.append)
        browser=FileBrowser(app)
        paths=[self.root/"08.PDF",original,self.root/"1.JPG"]
        self.assertEqual(browser.set_batch([*paths,original,self.root/"script.py"]),paths)
        browser.move(1)
        browser.move(-1)
        self.assertEqual(opened,[paths[2],paths[0]])
        paths[2].unlink()
        browser.move(1)
        self.assertEqual(opened[-1],paths[0])
        app.mode="ai"
        browser.move(1)
        self.assertEqual(len(opened),3)


    def test_visible_files_and_filters(self):
        for name in ("~$支架1.SLDPRT", "~$锁.sldasm", "图纸1.SLDDRW", "支架3.sldprt", "部件.sldasm"):
            (self.root / name).touch()
        files = folder_files(self.root)
        self.assertEqual([p.name for p in filter_files(files, kind="SolidWorks")],
                         ["图纸1.SLDDRW", "支架3.sldprt", "支架100.SLDPRT", "装配.SLDASM", "部件.sldasm"])
        self.assertEqual([p.name for p in filter_files(files, " sLd  支架  ")],
                         ["支架3.sldprt", "支架100.SLDPRT"])
        self.assertEqual([p.name for p in filter_files(files, kind="STEP")], ["支架2.STP", "支架10.step"])
        self.assertEqual(filter_files(files, kind="图片"), [self.root / "1.JPG"])
        self.assertTrue(all(not p.name.startswith((".", "~$")) for p in files))
        self.assertNotIn(self.root / "链接.step", files)
        self.assertNotIn(self.root / "目录.stp", files)
        self.assertNotIn(self.root / "零件.ff3d", files)

    def test_history_private_bounded_and_deduplicated(self):
        cache = self.root / "cache"
        cache.mkdir()
        browser = FileBrowser(SimpleNamespace(reference_dir=SimpleNamespace(name=cache)))
        originals = []
        for i in range(30):
            path = self.root / f"零件{i}.sldprt"
            path.touch()
            browser.remember(path)
            originals.insert(0, path)
        browser.remember(originals[1])
        originals.insert(0, originals.pop(1))
        ignored = [cache/"preview.png", self.root/"~$临时.SLDASM", self.root/"记录.txt"]
        for path in ignored:
            path.touch()
            self.assertEqual(browser.actions(path), [])
            browser.remember(path)
        browser.remember(self.root / "链接.step")
        self.assertEqual(browser.recent, originals[:24])
        batch = [str(p) for p in [*ignored, *originals[:3], originals[0]]]
        self.assertEqual(browser.set_batch(batch), originals[:3])
        self.assertEqual(browser.title(originals[1]), originals[1].name + "    2 / 3")
        self.assertEqual(FileBrowser(browser.app).recent, [])

    def test_original_is_used_for_every_action(self):
        source = self.root / "装配.SLDASM"
        preview = self.root / "view.glb"
        preview.touch()
        clipboard, messages = [], []
        app = SimpleNamespace(file=preview, sw_files={preview: (source, {})}, mode="view", linked_view=None,
                              assembly=None, measurement=None, comparison=None, task=None,
                              status=SimpleNamespace(set=messages.append), clipboard_clear=clipboard.clear,
                              clipboard_append=clipboard.append)
        browser = FileBrowser(app)
        self.assertEqual(browser.current(), source)
        self.assertEqual([label for label, _ in browser.actions(source)], ["上一件", "下一件", "文件列表"])
        self.assertEqual(browser.recent, [source])
        actions = dict(browser.file_actions())
        with patch("file_browser.launch_window") as new, patch("file_browser.launch_folder") as folder:
            new.return_value.poll.return_value = folder.return_value.poll.return_value = 0
            actions["新窗口打开"]()
            actions["所在目录"]()
            actions["复制路径"]()
            new.assert_called_once_with(source)
            folder.assert_called_once_with(source)
            self.assertEqual(clipboard, [str(source)])
            source.unlink()
            actions["新窗口打开"]()
            new.assert_called_once()
            self.assertIn("原件", messages[-1])

    def test_launch_errors_are_shown_without_blocking(self):
        queued, messages = [], []
        app = SimpleNamespace(status=SimpleNamespace(set=messages.append),
                              after=lambda delay, func, *args: queued.append((func, args)))
        browser = FileBrowser(app)
        source = self.root / "装配.SLDASM"
        with patch("file_browser.launch_folder") as launch:
            launch.return_value.poll.side_effect = [None, 3]
            browser.open_folder(source)
            func, args = queued.pop()
            func(*args)
            self.assertIn("返回码 3", messages[-1])
        with patch("file_browser.launch_window", side_effect=OSError("模拟启动失败")):
            browser.open_new(source)
            self.assertIn("无法启动", messages[-1])

    def test_busy_and_missing_sources_are_not_loaded(self):
        messages, opened = [], []
        app = SimpleNamespace(task=True, status=SimpleNamespace(set=messages.append), load=opened.append)
        browser = FileBrowser(app)
        browser.open(self.root / "装配.SLDASM")
        self.assertIn("正在处理", messages[-1])
        app.task = None
        browser.open(self.root / "缺失.stp")
        browser.open(self.root / "链接.step")
        self.assertFalse(opened)
        browser.open(self.root / "装配.SLDASM")
        self.assertEqual(opened, [self.root / "装配.SLDASM"])


@unittest.skipUnless(os.environ.get("FORMA_TEST_FILE_UI") == "1", "在 xvfb-run 中显式启用文件窗口测试")
class FileBrowserWindowTests(unittest.TestCase):
    """仅使用隔离的 Xvfb 与合成文件，文件选择器和新进程由测试替身接管。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.paths = [self.root / name for name in
                      ("底座2.STP", "底座10.step", "夹具.SLDASM", "零件.sldprt", "孔位图.pdf", "图片.jpg")]
        for path in self.paths:
            path.write_bytes(path.name.encode())
        app = self.app = tk.Tk()
        self.addCleanup(app.destroy)
        self.errors = []
        app.report_callback_exception = lambda *args: self.errors.append(args[1])
        app.geometry("800x600+0+0")
        app.mode = "view"
        app.file = self.paths[1]
        app.task = app.assembly = app.linked_view = app.measurement = app.comparison = None
        app.sw_files = {}
        app.status = tk.StringVar(app)
        self.opened = []
        app.load = self.opened.append
        app.update()
        self.browser = FileBrowser(app)
        self.browser.actions(app.file)

    def tearDown(self):
        self.app.update()
        self.assertEqual(self.errors, [])

    def test_subfolder_filter_navigation_and_cancel(self):
        from file_browser import TREE,FOLDER
        import time
        base=self.root/"示例"/"第一组"
        base.mkdir(parents=True)
        for name in ["同名10.step","同名2.STP","~$同名3.STP","同名9.txt",".隐藏.step","图纸.pdf"]:
            (base/name).touch()
        (self.root/"链接").symlink_to(base)
        (base/"无效.step").symlink_to(self.paths[0])
        self.browser.show()
        panel=self.browser.panel
        def idle():
            start=time.monotonic()
            while panel.searching:
                self.assertLess(time.monotonic()-start,5)
                self.app.update()
                time.sleep(.01)
        panel.query.set("底座")
        panel.change_scope(TREE,self.root)
        panel.query.set("示例")
        idle()
        self.assertEqual(len(panel.visible),3,panel.visible)
        panel.kind.set("STEP")
        panel.filter()
        view=[base/"同名2.STP",base/"同名10.step"]
        self.assertEqual(panel.visible,view)
        panel.choose()
        self.assertEqual(self.opened,[view[0]])
        self.app.file=view[0]
        self.browser.move(-1)
        self.assertEqual(self.opened,view)
        self.browser.show()
        panel=self.browser.panel
        self.assertEqual(panel.scope.get(),TREE)
        panel.change_scope(FOLDER,base)
        self.app.update()
        self.assertIsNone(panel.searching)
        self.assertEqual(len(panel.files),3)
        panel.change_scope(TREE,self.root)
        panel.win.destroy()
        self.assertIsNone(panel.searching)

    def test_narrow_layout_search_and_keyboard(self):
        entry, table = self.browser.show()
        panel = self.browser.panel
        panel.win.geometry("370x390")
        self.app.update()
        self.assertTrue(table.bbox(table.selection()[0]))
        for button in panel.buttons:
            self.assertTrue(button.winfo_ismapped())
            self.assertLessEqual(button.winfo_x() + button.winfo_width(), button.master.winfo_width())
        entry.insert(0, "座2")
        self.app.update()
        self.assertEqual(len(table.get_children()), 1)
        entry.focus_force()
        with patch("file_browser.launch_window") as start:
            start.return_value.poll.return_value = 0
            entry.event_generate("<Control-Return>")
            self.app.update()
            start.assert_called_once_with(self.paths[0])
        self.assertFalse(self.opened)
        entry.event_generate("<Down>")
        self.app.update()
        table.event_generate("<Control-c>")
        self.app.update()
        self.assertEqual(self.app.clipboard_get(), str(self.paths[0]))
        table.event_generate("<Control-f>")
        self.app.update()
        self.assertEqual(self.app.focus_get(), entry)
        entry.event_generate("<Return>")
        self.app.update()
        self.assertEqual(self.opened, [self.paths[0]])
        self.assertFalse(panel.win.winfo_exists())

    def test_folder_types_batch_and_recent(self):
        batch = [self.paths[3], self.paths[1], self.paths[5]]
        self.browser.set_batch(batch)
        entry, table = self.browser.show()
        panel = self.browser.panel
        self.assertEqual(panel.visible, batch)
        self.assertEqual(self.browser.show_folder(self.root), (entry, table))
        panel.kind.set("SolidWorks")
        panel.filter()
        self.assertCountEqual(panel.visible, [self.paths[2], self.paths[3]])
        panel.sort("name")
        self.assertEqual(panel.visible, [self.paths[3], self.paths[2]])
        self.browser.remember(self.paths[4])
        self.browser.show_recent()
        self.assertEqual(panel.visible, [self.paths[4], self.paths[1]])
        self.paths[1].unlink()
        panel.refresh()
        self.assertEqual(panel.visible, [self.paths[4]])
        self.app.task = True
        panel.choose()
        self.assertIn("正在处理", panel.note.get())
        self.assertFalse(self.opened)
        self.app.task = None
        panel.choose()
        self.assertEqual(self.opened, [self.paths[4]])
        self.assertEqual(self.browser.batch, [])

    def test_empty_recent_then_choose_folder(self):
        self.app.file = None
        self.browser.recent.clear()
        entry, table = self.browser.show_recent()
        panel = self.browser.panel
        self.assertFalse(table.get_children())
        self.assertIn("本次会话", panel.note.get())
        with patch("file_browser.filedialog.askdirectory", return_value=""):
            panel.choose_folder()
        self.assertFalse(table.get_children())
        with patch("file_browser.filedialog.askdirectory", return_value=str(self.root)):
            panel.choose_folder()
        self.assertEqual(len(table.get_children()), 6)
        entry.insert(0, "不存在")
        self.assertFalse(table.selection())
        self.assertTrue(panel.buttons[0].instate(["disabled"]))
        panel.choose()
        self.assertFalse(self.opened)

    def test_closing_panel_releases_search_trace(self):
        for _ in range(4):
            self.browser.show()
            panel = self.browser.panel
            self.assertTrue(panel.query.trace_info())
            panel.win.destroy()
            self.assertFalse(panel.query.trace_info())
            self.assertIsNone(self.browser.panel)
            self.assertIsNone(self.browser.window)

    def test_background_copy_updates_list_and_refuses_collision(self):
        self.browser.show()
        target = self.root / "另存.STEP"

        def save():
            with patch("file_browser.filedialog.asksaveasfilename", return_value=str(target)) as picker:
                self.browser.save_copy()
                self.assertFalse(picker.call_args.kwargs["confirmoverwrite"])
            limit = time.monotonic() + 4
            while self.browser._copy and time.monotonic() < limit:
                self.app.update()
                time.sleep(.005)
            self.assertIsNone(self.browser._copy)

        save()
        self.assertEqual(target.read_bytes(), self.app.file.read_bytes())
        self.assertIn(target, self.browser.panel.visible)
        target.write_bytes(b"keep")
        save()
        self.assertEqual(target.read_bytes(), b"keep")
        self.assertIn("未覆盖", self.app.status.get())
