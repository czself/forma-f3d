"""读图离线回归。图形测试须通过 FORMA_READER_GUI=1 配合 xvfb-run 单独运行。"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
SAMPLE = ROOT / "docs/示例/02-沉孔槽板.step"
PLATE = ROOT / "examples/plate.png"
SLOT = ROOT / "examples/slot.png"
sys.path[:0] = [str(BIN), str(ROOT / "tests")]
from reader_context import design_note, local_check, question_prompt
from test_generation import FIXTURE, fixture_env


class ContextTests(unittest.TestCase):
    def test_history_limit_and_evidence(self):
        history = [(f"第{i}问", "A" * 3000 + "未发送的尾部") for i in range(1, 6)]
        prompt = question_prompt("第六问", history, pages=(0, 4))
        self.assertIn("参考图 2 是工程图第 4 页", prompt)
        self.assertNotIn("第2问", prompt)
        self.assertIn("第3问", prompt)
        self.assertIn("第5问", prompt)
        self.assertNotIn("未发送的尾部", prompt)
        self.assertTrue(prompt.endswith("本次问题\n第六问"))
        self.assertNotIn("对话", question_prompt("不附历史"))

    def test_body_data_opt_in_and_private_labels(self):
        bodies = {
            2: {"size": [12, 4, 3], "volume": 144, "label": "private-name"},
            3: {"size": [30, 4, 3], "volume": 360},
        }
        plain = question_prompt("看装配", snapshot=True, selection=(2,))
        self.assertIn("F3D 当前视角快照", plain)
        self.assertNotIn("编号", plain)
        details = question_prompt("看装配", snapshot=True, selection=(2,), bodies=bodies)
        self.assertIn('"id":2', details)
        self.assertNotIn("private-name", details)
        self.assertNotIn('"id":3', details)
        self.assertNotIn("360", details)
        self.assertIn("原编号为 [2,3]", question_prompt("看所选", selection=(2, 3)))
        self.assertIn("实体 2、3", design_note("保持安装面", selection=(2, 3)))

    def test_region_and_comparison(self):
        self.assertIn("框选", question_prompt("看文字", region=True))
        self.assertIn("不能推断图外", design_note("直径 8", region=True))
        region = {"size": [1, 2, 3], "volume": 6, "path": "private.step"}
        data = {"after": region, "removed": {"regions": [region], "bodies": 1}, "note": "private"}
        prompt = question_prompt("哪里改变了", differences=data)
        self.assertNotIn("private", prompt)
        self.assertIn('"volume":6', prompt)
        self.assertIn("几何摘要对应新版", prompt)
        self.assertIn("未通过", local_check({"size": [2, 3, 4], "unit": "mm", "bodies": 1, "valid": False}))

    def test_real_step_with_existing_local_fixture(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "fixture.py").write_text(FIXTURE)
            result = subprocess.run(["node", BIN / "forma-f3d.mjs", "ask", "--base", SAMPLE, "--prompt", "尺寸"],
                                    cwd=ROOT, env=fixture_env(folder), timeout=20, check=True,
                                    capture_output=True, text=True)
            reply = json.loads(result.stdout)
            self.assertEqual(reply["evidence"], "step")
            self.assertEqual(reply["measured"], {"bodies": 1, "size": [120, 80, 16], "unit": "mm", "valid": True})
            self.assertIn("120 × 80 × 16 mm", local_check(reply["measured"]))
            call = json.loads((folder / "seen.jsonl").read_text())
            self.assertIsNone(call["image"])
            self.assertIn('"planes"', call["prompt"])
            self.assertNotIn(SAMPLE.name, call["prompt"])
            self.assertNotIn(str(ROOT), call["prompt"])


@unittest.skipUnless(os.getenv("FORMA_READER_GUI") == "1" and os.getenv("DISPLAY"),
                     "请用 xvfb-run 和 FORMA_READER_GUI=1 单独运行")
class ReaderGuiTests(unittest.TestCase):
    def setUp(self):
        from studio_smoke import RESPONDER
        from ui_driver import Driver
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fixture = self.folder / "fixture.py"
        self.fixture.write_text(RESPONDER)
        self.enterContext(patch.dict(os.environ, fixture_env(self.folder), clear=True))
        self.ui = self.enterContext(Driver(self.folder))
        self.app = self.ui.app

    def tearDown(self):
        self.ui.wait(lambda: self.app.picture.pending is None, timeout=2)
        self.assertFalse(self.ui.errors)
        self.assertFalse((self.folder / "missing.db").exists())

    def test_cancel_history_save_select_and_transfer(self):
        app = self.app
        app.load(PLATE)
        self.ui.button("AI 读图")
        reader = app.reader
        reader.fill("等我取消")
        reader.run.invoke()
        self.assertTrue(reader.busy)
        reader.run.invoke()
        self.assertFalse(app.task or reader.history or reader.busy)
        reader.fill("孔距是多少")
        reader.run.invoke()
        self.ui.idle()
        self.assertIn("80 × 40", reader.history[0][1])
        reader.suggestions[0].invoke()
        self.assertFalse(app.task)
        self.assertIn("上次回答", reader.query.get("1.0", "end"))
        self.assertIn("孔距是多少", reader.prompt("依据呢"))
        reader.continue_box.invoke()
        self.assertNotIn("孔距是多少", reader.prompt("依据呢"))
        reader.fill("再核一次")
        reader.run.invoke()
        self.ui.idle()
        record = self.folder / "读图记录.txt"
        with self.ui.export_to(record):
            reader.save_button.invoke()
        saved = record.read_text()
        self.assertIn("第 1 问  孔距是多少", saved)
        self.assertIn("第 2 问  再核一次", saved)
        self.assertNotIn(str(ROOT), saved)
        at = reader.text.search("80 × 40", "1.0")
        reader.text.tag_add("sel", at, f"{at} + 7 chars")
        self.app.update()
        reader.copy_button.invoke()
        self.assertEqual(self.app.clipboard_get(), "80 × 40")
        reader.transfer.invoke()
        self.assertFalse(app.task or app.reader)
        self.assertEqual(app.mode, "ai")
        self.assertEqual(app.refs.images, (PLATE,))
        prompt = app.prompt.get("1.0", "end")
        self.assertIn("80 × 40", prompt)
        self.assertNotIn("毫米", prompt)

    def test_multi_image_scopes_and_reset(self):
        from references import Reference
        app = self.app
        app.show_references([Reference(PLATE, PLATE), Reference(SLOT, SLOT)], new=True)
        app.change_reference(1)
        self.ui.button("AI 读图")
        reader = app.reader
        reader.fill("对两张图一起提问")
        reader.run.invoke()
        self.ui.idle()
        reader.toggle.invoke()
        self.assertEqual(reader.images, (SLOT,))
        self.assertNotIn("对两张图一起提问", reader.prompt("问这张"))
        self.assertFalse(reader.history)
        reader.toggle.invoke()
        self.assertEqual(len(reader.history), 1)
        reader.reset()
        self.assertFalse(reader.history)
        self.assertTrue(reader.transfer.instate(["disabled"]))
        reader.toggle.invoke()
        reader.fill("只问这张")
        reader.run.invoke()
        self.ui.idle()
        reader.transfer.invoke()
        self.assertEqual(app.refs.images, (SLOT,))
        self.assertFalse(app.task or app.reader)

    def test_page_preview_failure_retry_and_crop(self):
        from tkinter import Toplevel
        app = self.app
        app.load(PLATE)
        app.rendered_pages[PLATE] = (self.folder / "private.pdf", 2, 3)
        reader = app.ask_drawing(images=[PLATE], page=2)
        reader.fill("读页码")
        reader.preview.invoke()
        app.update()
        dialog, = [w for w in app.winfo_children() if isinstance(w, Toplevel)]
        self.assertFalse(app.task)
        self.assertNotIn("private.pdf", reader.prompt("读页码"))
        self.assertIn("工程图第 2 页", reader.prompt("读页码"))
        dialog.destroy()
        with patch.dict(os.environ, {"FORMA_AI_COMMAND": "exit 40"}):
            reader.run.invoke()
            self.ui.idle()
        self.assertIn("读图失败", reader.text.get("1.0", "end"))
        self.assertFalse(reader.busy or reader.history)
        self.assertEqual(reader.query.get("1.0", "end-1c"), "读页码")
        reader.run.invoke()
        self.ui.idle()
        reader.transfer.invoke()
        self.assertEqual(app.refs.active.page, 2)
        app.ask_area((5, 5, 65, 65))
        crop = app.reader
        self.assertIn("框选", crop.prompt("在哪里"))
        self.assertNotIn("工程图第", crop.prompt("在哪里"))
        crop.run.invoke()
        self.ui.idle()
        crop.transfer.invoke()
        self.assertFalse(app.reader or app.task)
        self.assertEqual(app.refs.images, crop.images)
        self.assertNotIn(PLATE, app.refs.images)

    def test_selection_and_view_scope(self):
        from assembly import AssemblyPanel
        app = self.app
        step = self.folder / "private.step"
        with ZipFile(ROOT / "docs/示例/04-木椅.ff3d") as project:
            step.write_bytes(project.read("model.step"))
        data = subprocess.run([BIN / "step-tool", "inspect", step], capture_output=True,
                              text=True, timeout=10, check=True)
        panel = app.assembly = AssemblyPanel(app, step, step, json.loads(data.stdout))
        panel.tree.selection_set("2", "3")
        panel.extract({2, 3}, 0, lambda path: app.ask_drawing(model=path, selection=[2, 3]))
        self.ui.wait(lambda: app.reader, 10)
        reader = app.reader
        self.assertEqual(reader.kind, "parts")
        self.assertTrue(reader.model.is_file())
        self.fixture.write_text(FIXTURE)
        reader.run.invoke()
        self.ui.idle()
        call = json.loads((self.folder / "seen.jsonl").read_text())
        self.assertNotIn("private.step", call["prompt"])
        self.assertIn('"bodies":2', call["prompt"])
        self.assertIn("原编号为 [2,3]", call["prompt"])
        self.assertIn("2 个实体", reader.text.get("1.0", "end"))
        reader.transfer.invoke()
        self.assertIs(app.assembly, panel)
        self.assertEqual(panel.selection(), {2, 3})
        self.assertIn("实体 2、3", panel.selection_note)
        self.assertFalse(app.task)
        reader = app.ask_drawing(images=[PLATE], snapshot=step)
        self.assertNotIn('"id":2', reader.prompt("读快照"))
        reader.toggle.invoke()
        self.assertIn('"id":2', reader.prompt("读快照"))
        self.assertNotIn('"id":4', reader.prompt("读快照"))
        self.assertNotIn("private.step", reader.prompt("读快照"))
        reader.close()
        self.assertIs(app.assembly, panel)

    def test_narrow_snapshot_and_mesh_restore(self):
        from tkinter import ttk
        app = self.app
        app.minsize(600, 420)
        app.geometry("820x465+0+0")
        app.load(PLATE)
        app.mesh_panel = ttk.Frame(app.side)
        reader = app.ask_drawing(images=[PLATE, SLOT], model=SAMPLE, snapshot=PLATE)
        app.side.configure(width=280)
        app.update()
        self.assertIsNone(reader.model)
        self.assertEqual(reader.images, (PLATE,))
        self.assertTrue(reader.short)
        self.assertGreater(reader.text.winfo_height(), 30)
        self.assertEqual(reader.text.yview()[0], 0)
        for button in (reader.preview, reader.run, reader.save_button, reader.transfer):
            self.assertTrue(button.winfo_ismapped())
        reader.run.invoke()
        self.ui.idle()
        self.assertEqual(reader.history[-1][1], "已接收剖切视图")
        app.geometry("980x690+0+0")
        app.update()
        self.assertTrue(reader.card.winfo_ismapped())
        reader.close()
        app.update()
        self.assertTrue(app.mesh_panel.winfo_ismapped())
        self.assertEqual(app.side.winfo_width(), round(330 * app.scale_ui))
        app.mesh_panel.destroy()
        app.mesh_panel = None


if __name__ == "__main__":
    unittest.main()
