"""为 STEP 部件列表提供可选的实时点选视图。"""
import json
import math
import tkinter as tk

from mesh_channel import MeshChannel


class StepPicker(MeshChannel,tk.Frame):
    def __init__(self,panel):
        super().__init__(panel.app.stage,bg="#e7edf5")
        self.init_channel()
        self.panel = panel
        self.app = panel.app
        self.canvas = self
        self.path = panel.step
        self.root = panel.root
        self.ghost = self.edge = False
        self.cut = None
        self.ratio = .5
        self.reverse = False
        self.stack = []
        self.previous = tuple(self.app.ui.commands)
        self.msg = tk.Label(self,text="正在准备 STEP 点选…",bg="#e7edf5",fg="#526783")
        self.msg.place(relx=.5,rely=.5,anchor="center")
        self.bind("<Configure>",self.resize)
        try:
            self.prepare()
        except (OSError, ValueError, TypeError):
            self.destroy()
            raise

    def prepare(self):
        rows = []
        scene = self.panel.scene
        for i,b in self.panel.bodies.items():
            data = {"min":b["min"],"max":b["max"]}
            if scene:
                try:
                    mesh = scene.doc["meshes"][scene.nodes[i]["mesh"]]
                    mat = scene.doc["materials"][mesh["primitives"][0]["material"]]
                    color = mat["pbrMetallicRoughness"]["baseColorFactor"]
                    if (len(color)==4 and all(isinstance(x,(int,float)) and math.isfinite(x)
                                             and 0<=x<=1 for x in color)):
                        data["color"] = color
                except (KeyError,IndexError,TypeError):
                    pass
            rows.append(data)
        (self.root/"bodies.json").write_text(json.dumps(rows,allow_nan=False))

    def start(self):
        from section_panel import begin as open_section
        app = self.app
        app.viewport.stop()
        app.viewport.pack_forget()
        self.pack(fill="both",expand=True)
        app.surface = self
        source=app.sw_files.get(self.path,(None,))[0]
        if source is None and self.path.is_relative_to(app.reference_dir.name):
            source=app.ui.original()
        self.init_views(source or self.path,"step")
        actions = [("返回三维",self.panel.close), ("框选部件",self.box_select), ("全部显示",self.panel.reset),("命名视图",self.views.open),
                   ("撤销显示",self.undo),("装配编号图",self.numbered),
                   ("定位",lambda:self.send("fit")),("淡化其他",self.fade),("爆炸视图",self.panel.explode),
                   ("剖面图",lambda:open_section(app,self.path,self.panel.record,self.panel)),
                   ("剖切",self.section), ("−",lambda:self.slide(-.05)), ("+",lambda:self.slide(.05)),
                   ("反向",self.flip), ("边线",self.edges)]
        actions.extend((label,lambda v=v:self.send("view",v)) for label,v in
                       [("正视","front"),("右视","right"),("俯视","top"),("轴测","iso"),
                        ("正交","ortho"),("复位","iso"),("后视","back"),("左视","left"),("仰视","bottom")])
        actions.extend([("问当前视图",lambda:self.capture("ask")),("存图",lambda:self.capture("save")),("批注",app.markup_view),
                        ("全屏",app.fullscreen),("加入装配",self.panel.assemble_selected)])
        if len(self.panel.bodies)>1:
            actions.insert(2,("运动检查",self.panel.motion))
        self.toolbar(actions)
        app.update_idletasks()
        self.launch("step_pick_worker.py")

    def toolbar(self,actions):
        for child in self.app.toolbar.winfo_children():
            child.destroy()
        self.app.ui.switch(self.app.surface,actions)

    def view_geometry(self):
        p=self.panel
        return ([(i,p.names[i],b["min"],b["max"],b["volume"]) for i,b in p.bodies.items()],
                p.bodies,p.bodies)

    def view_fields(self):
        p=self.panel
        return dict(visible=sorted(p.visible),selected=sorted(p.selection()),amount=p.amount,
                    edge=self.edge,ghost=self.ghost,axis=self.cut,ratio=self.ratio if self.cut else .5,
                    reverse=bool(self.cut and self.reverse))

    def restore_fields(self,state):
        p=self.panel
        self.edge=state["edge"]
        self.ghost=state["ghost"]
        selected=[str(i) for i in state["selected"]]
        p.tree.selection_set(*selected)
        if selected:
            p.tree.see(selected[0])
            p.tree.focus(selected[0])
        self.update_visible(state["visible"],state["amount"])
        self.cut,self.ratio,self.reverse=state["axis"],state["ratio"],state["reverse"]
        self.slide(0)

    def push(self,fit=False):
        p = self.panel
        self.send("state",[i-1 for i in sorted(p.visible)],[i-1 for i in sorted(p.selection())],
                  p.amount,self.ghost,self.edge,fit)

    def update_visible(self,ids,amount,record=True):
        p = self.panel
        if record:
            self.stack.append((p.visible.copy(),p.amount))
            self.stack = self.stack[-32:]
        if self.cut:
            self.cut = None
            self.send("cut",None)
        p.visible,p.amount = set(ids),amount
        p.update_list()
        self.push(True)
        p.note.set(f"显示 {len(ids)} / {len(p.bodies)} 个实体。测距、干涉和导出按原始位置。")

    def undo(self):
        if self.stack:
            self.update_visible(*self.stack.pop(),record=False)
        else:
            self.panel.note.set("没有可撤销的显示操作。")

    def fade(self):
        if not self.panel.selection() and not self.ghost:
            self.panel.note.set("请先选要保留清晰显示的零件。")
            return
        self.ghost = not self.ghost
        self.push()

    def edges(self):
        self.edge = not self.edge
        self.push()

    def section(self):
        if self.panel.amount:
            self.panel.display(self.panel.visible,0)
        self.cut = {None:"X","X":"Y","Y":"Z","Z":None}[self.cut]
        self.ratio,self.reverse = .5,False
        self.slide(0)

    def slide(self,step):
        if self.cut:
            self.ratio = min(.98,max(.02,self.ratio+step))
            self.panel.note.set(f"沿 {self.cut} 轴剖切   {self.ratio:.0%}    − / + 移动，再点剖切换轴。")
        else:
            self.panel.note.set("点“剖切”可依次查看 X、Y、Z 方向。")
        self.send("cut",self.cut,self.ratio,self.reverse)

    def flip(self):
        if not self.cut:
            return self.section()
        self.reverse = not self.reverse
        self.slide(0)

    def clear(self):
        p = self.panel
        self.cut = None
        self.ghost = self.edge = False
        self.send("cut",None)
        p.tree.selection_remove(*p.tree.selection())
        p.reset()
        self.push(True)

    def received(self,data):
        p = self.panel
        if data.get("ready"):
            self.window = int(data["window"])
            self.msg.place_forget()
            self.resize()
            self.push(True)
            if self.cut:
                self.slide(0)
            self.app.status.set("单击选实体    Shift 拖框    双击单独看    右键操作    H 隐藏    F 定位    Esc 恢复")
        elif data.get("error"):
            self.fail(data["error"])
        elif "picked" in data and not self.app.reader:
            k = data["picked"]
            if k is None:
                if not data.get("add"):
                    p.tree.selection_remove(*p.tree.selection())
                return
            if type(k) is not int or k+1 not in p.visible:
                return
            target = str(k+1)
            if data.get("add"):
                p.tree.selection_toggle(target)
            else:
                p.tree.selection_set(target)
            p.tree.see(target)
            if data.get("isolate") and not data.get("add"):
                p.isolate()
        elif "key" in data and not self.app.reader:
            key = data["key"].lower()
            fn = {"escape":self.clear,"h":p.hide,"delete":p.hide,"i":p.isolate,
                  "f":lambda:self.send("fit"),"f12":lambda:self.capture("save"),"z":self.undo}.get(key)
            if fn:
                fn()
        elif "capture" in data:
            self.captured(data["capture"],data.get("ok"))
        elif data.get("updated"):
            self.version+=1

    def fail(self,message):
        self.shutdown()
        self.panel.picker = None
        self.app.viewport.pack(fill="both",expand=True)
        self.app.surface = self.app.viewport
        self.toolbar(self.previous)
        self.panel.visible = set(self.panel.bodies)
        self.panel.amount = 0
        self.panel.update_list()
        self.app.viewport.open(self.panel.path)
        self.panel.note.set("点选未就绪，可用列表双击、导出或测距。")
        self.app.status.set(message)

    def shutdown(self):
        self.closed = True
        self.stop()
        self.destroy()
