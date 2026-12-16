"""本地练习板交互回归。用 xvfb-run -a python3 -m unittest discover -s tests -p test_sketch.py 运行。"""

import os
import sys
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
from part import Hole, Part, demo
from sketch import PartPanel, Sketch


def controls(parent, kind):
    for child in parent.winfo_children():
        if isinstance(child, kind):
            yield child
        yield from controls(child, kind)


def invoke(parent, text):
    next(b for b in controls(parent, ttk.Button) if b["text"] == text).invoke()


def enter(entry, value):
    entry.delete(0, "end")
    entry.insert(0, str(value))


@unittest.skipUnless(os.environ.get("DISPLAY"), "草图交互测试需要 Xvfb")
class SketchTests(unittest.TestCase):
    def setUp(self):
        root = self.root = tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry("980x535")
        root.scale_ui = 1
        root.status = tk.StringVar(root)
        self.errors = []
        self.callbacks = []
        root.report_callback_exception = lambda kind, error, trace: self.callbacks.append(error)
        root.error = self.errors.append
        root.show_sketch = lambda: self.canvas.measure(False)
        side = ttk.Frame(root, width=298)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        self.panel = PartPanel(side, root, root)
        self.panel.pack(fill="both", expand=True)
        self.canvas = self.panel.sketch
        self.canvas.pack(fill="both", expand=True)
        root.update()
        self.canvas.focus_force()
        root.update()

    def tearDown(self):
        self.root.update()
        self.assertEqual(self.callbacks, [])
        self.assertEqual(self.errors, [])

    def send(self, event, x, y, state=0):
        px, py = self.canvas.pixel(x, y)
        self.canvas.event_generate(event, x=round(px), y=round(py), state=state)
        self.root.update()

    def click(self, x, y, state=0):
        self.send("<ButtonPress-1>", x, y, state)
        self.send("<ButtonRelease-1>", x, y, state)

    def drag(self, start, end):
        self.send("<ButtonPress-1>", *start)
        self.send("<B1-Motion>", *end, state=256)
        self.send("<ButtonRelease-1>", *end)

    def dimension(self, key, value):
        x0, y0, x1, y1 = self.canvas.bbox("edit_" + key)
        for event in ("<Motion>", "<ButtonPress-1>", "<ButtonRelease-1>"):
            self.canvas.event_generate(event, x=(x0+x1)//2, y=(y0+y1)//2)
            self.root.update()
        entry = self.panel.entries[key]
        self.assertTrue(entry.selection_present())
        enter(entry, value)
        entry.event_generate("<Return>")
        self.root.update()

    def test_single_feature_and_outline_dimensions(self):
        panel = self.panel
        self.click(40, 20)
        self.assertEqual(panel.selected, (3,))
        self.dimension("diameter", 7.5)
        self.dimension("y", 18.345)
        self.assertEqual(panel.part.holes[3], Hole(40, 18.345, 7.5))
        self.drag((40, 18.345), (30, 18.345))
        self.assertEqual(panel.part.holes[3].y, 18.345)
        self.dimension("width", 140)
        self.dimension("height", 90)
        self.assertEqual((panel.part.width, panel.part.height), (140, 90))
        self.assertFalse(panel.modified())
        self.assertEqual(panel.selected, ())
        panel.commit(Part(profile="circle"))
        self.assertFalse(self.canvas.find_withtag("edit_height"))
        self.dimension("width", 92)
        self.assertEqual(panel.part.width, 92)

    def test_selection_order_and_relationship_buttons(self):
        panel = self.panel
        panel.commit(Part(holes=[Hole(-30, -10, 4), Hole(0, 0, 6), Hole(30, 10, 8)]))
        self.click(30, 10)
        self.click(-30, -10, 4)
        self.click(0, 0, 1)
        self.assertEqual(panel.selected, (2, 0, 1))
        self.assertEqual(set(panel.tree.selection()), {"h0", "h1", "h2"})
        self.assertLessEqual(panel.fields.winfo_reqwidth(), panel.fields.winfo_width())
        invoke(panel.fields, "水平对齐")
        invoke(panel.fields, "等径 / 等宽")
        self.assertEqual(panel.part.holes, [Hole(x, 10, 8) for x in (-30, 0, 30)])
        panel.tree.selection_remove("h0")
        self.root.update()
        self.assertEqual(panel.selected, (2, 1))
        panel.tree.selection_add("h0")
        self.root.update()
        self.assertEqual(panel.selected, (2, 1, 0))
        panel.apply_button.invoke()
        self.root.update()
        self.assertEqual(panel.selected, (2,))
        self.assertIn("diameter", panel.entries)
        self.click(30, 10, 4)
        self.assertEqual(panel.selected, ())

    def test_pending_field_on_selection_change_or_escape(self):
        panel = self.panel
        self.click(40, 20)
        enter(panel.entries["diameter"], 9.25)
        self.click(-40, 20, 4)
        self.assertEqual(panel.selected, (3, 2))
        self.assertEqual(panel.part.holes[3].diameter, 9.25)
        panel.tree.selection_set("h0")
        self.root.update()
        enter(panel.entries["diameter"], "bad")
        panel.tree.selection_set("h1")
        self.root.update()
        self.assertIn("数字", self.errors.pop())
        self.assertEqual(panel.tree.selection(), ("h0",))
        self.assertEqual(panel.entries["diameter"].get(), "bad")
        field = panel.entries["diameter"]
        field.focus_force()
        self.root.update()
        field.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(panel.modified())
        self.assertEqual(panel.entries["diameter"].get(), "10")
        enter(panel.entries["x"], -35)
        panel.tree.selection_set("h1")
        self.root.update()
        self.assertEqual(panel.part.holes[0].x, -35)
        self.assertEqual(panel.selected, (1,))

    def test_box_drag_snap_delete_and_history(self):
        panel = self.panel
        self.drag((52, 28), (-50, 12))
        self.assertEqual(panel.selected, (2, 3))
        self.drag((40, 20), (40, 0.8))
        self.assertEqual([h.y for h in panel.part.holes], [-20, -20, 0, 0])
        self.assertEqual(len(panel.undo_stack), 1)
        self.canvas.event_generate("<Delete>")
        self.root.update()
        self.assertEqual(len(panel.part.holes), 2)
        panel.undo()
        self.assertEqual(panel.selected, (2, 3))
        panel.undo()
        self.assertEqual(panel.part, demo())
        panel.redo()
        self.assertEqual([h.y for h in panel.part.holes], [-20, -20, 0, 0])
        self.send("<ButtonPress-1>", 40, 0)
        self.send("<B1-Motion>", 40, 19, state=256)
        self.canvas.event_generate("<Escape>")
        self.send("<ButtonRelease-1>", 40, 19)
        self.assertEqual([h.y for h in panel.part.holes], [-20, -20, 0, 0])
        self.drag((40, 0), (40, -20))
        self.assertIn("重叠", self.errors.pop())
        self.assertEqual([h.y for h in panel.part.holes], [-20, -20, 0, 0])
        self.canvas.event_generate("<Control-a>")
        self.root.update()
        self.assertEqual(panel.selected, (0, 1, 2, 3))

    def test_offset_dialog_retries_and_copies_whole_group(self):
        panel = self.panel
        panel.select_many([1, 0])
        dialog = panel.move_dialog()
        dx, dy = controls(dialog, ttk.Entry)
        for invalid in ("abc", 0, 40, "nan"):
            enter(dy, invalid)
            invoke(dialog, "复制")
            self.assertTrue(dialog.winfo_exists())
            self.assertFalse(panel.undo_stack)
            self.assertEqual(panel.part, demo())
        enter(dy, 20)
        invoke(dialog, "复制")
        self.root.update()
        self.assertEqual(panel.selected, (4, 5))
        self.assertEqual(panel.part.holes[4:], [Hole(40, 0, 10), Hole(-40, 0, 10)])
        dialog = panel.move_dialog()
        dx, dy = controls(dialog, ttk.Entry)
        enter(dx, -2.125)
        invoke(dialog, "移动")
        self.root.update()
        self.assertEqual(panel.part.holes[4:], [Hole(37.875, 0, 10), Hole(-42.125, 0, 10)])
        panel.undo()
        panel.undo()
        self.assertEqual(panel.selected, (1, 0))
        self.assertEqual(panel.part, demo())
        self.assertEqual(Part.loads(panel.part.dumps()), demo())

    def test_add_snap_and_slot_measurement(self):
        panel = self.panel
        panel.add()
        self.root.update()
        self.send("<Motion>", 0.9, 19.2)
        self.assertEqual(len(self.canvas.find_withtag("guide")), 3)
        self.click(0.9, 19.2)
        self.assertEqual(panel.part.holes[-1], Hole(0, 20, 8))
        panel.snapping.set(False)
        panel.add()
        self.click(0.9, -19.2)
        self.assertNotEqual(panel.part.holes[-1].x, 0)
        self.assertNotEqual(panel.part.holes[-1].y, -20)
        slot = Hole(0, 0, 6, length=26, angle=30)
        panel.commit(Part(holes=[slot]))
        panel.measure()
        self.click(0.9, 0.9)
        self.assertNotEqual(self.canvas.picks[0], (0, 0))
        self.assertFalse(self.canvas.find_withtag("snap_target"))
        panel.snapping.set(True)
        self.canvas.measure(True)
        self.assertEqual(len(self.canvas.find_withtag("snap_target")), 2)
        for p in slot.endpoints():
            self.click(*p)
        self.assertEqual(self.canvas.picks, list(slot.endpoints()))
        self.assertIn("20.000 mm", self.root.status.get())

    def test_mirror_pattern_and_read_only_canvas(self):
        panel = self.panel
        plate = Part(holes=[Hole(-30, 20, 6, 4, length=22, angle=-35)])
        panel.commit(plate, 0)
        panel.mirror()["四角"].invoke()
        self.root.update()
        self.assertEqual(panel.part, plate.mirror(0, "四角"))
        self.assertEqual(panel.selected, (1,))
        panel.undo()
        self.assertEqual(panel.part, plate)
        plate = Part(holes=[Hole(-26, 12, 4, length=10, angle=20), Hole(-12, 22, 6)])
        panel.commit(plate, selection=(0, 1))
        dialog = panel.pattern()
        mode = next(controls(dialog, ttk.Combobox))
        mode.current(1)
        mode.event_generate("<<ComboboxSelected>>")
        self.root.update()
        invoke(dialog, "生成阵列")
        self.assertEqual(panel.part, plate.pattern([0, 1], 4, circular=True))
        panel.undo()
        panel.mirror()["左右"].invoke()
        self.assertEqual(panel.part, plate.mirror([0, 1], "左右"))
        self.assertEqual(panel.selected, (2, 3))
        preview = Sketch(self.root, SimpleNamespace(part=plate, index=None, app=self.root))
        self.canvas.pack_forget()
        preview.pack(fill="both", expand=True)
        self.root.update()
        self.assertTrue(preview.find_all())
        self.assertFalse(preview.bind("<ButtonPress-1>"))
        self.assertFalse(preview.find_withtag("edit_width"))


if __name__ == "__main__":
    unittest.main()
