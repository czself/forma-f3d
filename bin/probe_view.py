"""STEP 测量视口子进程。网格显示，精确拾取交给 OCCT。"""

import json
import math
import os
from pathlib import Path
import select
import subprocess
import sys

os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="2", VTK_SMP_MAX_THREADS="3")
os.environ.setdefault("LP_NUM_THREADS","3")
from vtkmodules.vtkRenderingCore import vtkRenderer, vtkActor, vtkPolyDataMapper, vtkRenderWindowInteractor
from vtkmodules.vtkRenderingOpenGL2 import vtkXOpenGLRenderWindow
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
from vtkmodules.vtkIOGeometry import vtkSTLReader
from vtkmodules.vtkFiltersCore import vtkPolyDataNormals
from dim_overlay import Overlay
from display_edges import edge_lines
import vtkmodules.vtkRenderingFreeType  # noqa: F401  注册 VTK 字体渲染器

TOOL=Path(__file__).with_name("step-tool")


def send(**payload):
    print(json.dumps(payload,ensure_ascii=False,allow_nan=False),flush=True)


def dot(u,v):
    return sum(a*b for a,b in zip(u,v))


def cube_delta(a,b):
    return [y-x for x,y in zip(a,b)]


class Viewer:
    def __init__(self,parent,w,h,scale,mesh,info,probe):
        self.probe=probe
        self.info=info
        self.scale=scale
        self.mode="smart"
        self.scratch=Path(mesh).parent
        self.press=None
        self.command_buffer=b""
        self.renderer=r=vtkRenderer()
        self.win=win=vtkXOpenGLRenderWindow()
        win.SetParentInfo(str(parent))
        win.SetSize(w,h)
        win.SetPosition(0,0)
        win.SetMultiSamples(4)
        win.SetWindowName("Forma STEP")
        win.AddRenderer(r)
        reader=vtkSTLReader()
        reader.SetFileName(str(mesh))
        smooth=vtkPolyDataNormals()
        smooth.SetInputConnection(reader.GetOutputPort())
        smooth.SetFeatureAngle(35)
        smooth.SplittingOn()
        smooth.ConsistencyOn()
        self.model=self.actor(smooth,(.47,.64,.83))
        prop=self.model.GetProperty()
        prop.SetInterpolationToPhong()
        prop.SetAmbient(.22)
        prop.SetDiffuse(.76)
        prop.SetSpecular(.2)
        prop.SetSpecularPower(28)
        # Perpendicular views otherwise lose steps and pockets with the same surface normal.
        # Draw creases only on modest meshes. Picking still uses the original B-rep.
        reader.Update()
        if reader.GetOutput().GetNumberOfCells()<=250_000:
            for line in edge_lines([self.model]) or ():
                line.GetProperty().SetColor(.10,.25,.43)
                line.GetProperty().SetLineWidth(1.15*scale)
                r.AddActor(line)
        r.SetBackground(.96,.976,.997)
        r.SetBackground2(.855,.906,.955)
        r.GradientBackgroundOn()
        self.interactor=i=vtkRenderWindowInteractor()
        i.SetRenderWindow(win)
        self.style=vtkInteractorStyleTrackballCamera()
        i.SetInteractorStyle(self.style)
        i.Initialize()
        i.AddObserver("TimerEvent",self.tick)
        self.style.AddObserver("LeftButtonPressEvent",self.down)
        self.style.AddObserver("LeftButtonReleaseEvent",self.up)
        self.style.AddObserver("CharEvent",lambda *_:None)
        i.AddObserver("KeyPressEvent",self.key,1.)
        self.overlay=Overlay(self)
        i.CreateRepeatingTimer(42)
        self.orient("iso")
        send(ready=True,window=int(win.GetGenericWindowId().split("_")[1],16),
             shape={k:info["metrics"][k] for k in ("min","max","size","bodies","valid")})

    def actor(self,source,color):
        mapper=vtkPolyDataMapper()
        mapper.SetInputConnection(source.GetOutputPort())
        actor=vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetColor(*color)
        self.renderer.AddActor(actor)
        return actor

    def orient(self,name):
        views={"top":((0,0,1),(0,1,0)),"bottom":((0,0,-1),(0,1,0)),
               "front":((0,-1,0),(0,0,1)),"back":((0,1,0),(0,0,1)),
               "left":((-1,0,0),(0,0,1)),"right":((1,0,0),(0,0,1)),
               "iso":((.55,-1,.82),(0,0,1))}
        pos,up=views[name]
        r=self.renderer
        cam=r.GetActiveCamera()
        cam.SetPosition(*pos)
        cam.SetFocalPoint(0,0,0)
        cam.SetViewUp(*up)
        cam.OrthogonalizeViewUp()
        cam.ParallelProjectionOn()
        bounds=self.model.GetBounds()
        r.ResetCamera(bounds)
        r.ResetCameraClippingRange()
        # Fit all eight corners, including after a vertical resize.
        w,h=self.win.GetSize()
        center=cam.GetFocalPoint()
        cam.SetParallelScale(1)
        right=cam.GetViewTransformMatrix()
        pts=[cube_delta(center,[x,y,z]) for x in bounds[0:2] for y in bounds[2:4] for z in bounds[4:6]]
        axes=[[right.GetElement(j,k) for k in (0,1,2)] for j in (0,1)]
        ext=max(max(abs(dot(p,axes[0]))*h/max(w,1),abs(dot(p,axes[1]))) for p in pts)
        cam.SetParallelScale(max(ext*1.16,1e-6))
        self.win.Render()

    def tick(self,*_):
        if not select.select([sys.stdin],[],[],0)[0]:
            return
        text=os.read(sys.stdin.fileno(),16384)
        if not text:
            self.interactor.TerminateApp()
            return
        self.command_buffer+=text
        while b"\n" in self.command_buffer:
            msg,self.command_buffer=self.command_buffer.split(b"\n",1)
            cmd=json.loads(msg)
            action=cmd[0]
            if action=="quit":
                self.interactor.TerminateApp()
                return
            if action=="size":
                self.win.SetSize(*cmd[1:])
                self.win.Render()
            elif action=="mode":
                self.mode=cmd[1]
            elif action=="marks":
                self.overlay.replace(cmd[1])
            elif action=="capture" and cmd[1].isdecimal():
                try:
                    target=self.scratch/(cmd[1]+".png")
                    lines,scale=self.overlay.capture(target)
                    send(capture=cmd[1],lines=lines,scale=scale)
                except (ValueError,OSError,RuntimeError) as exc:
                    send(capture=cmd[1],failure=str(exc)[:180])
            elif action=="view":
                self.orient(cmd[1])

    def key(self,caller,_):
        keys={"1":"front","3":"right","7":"top","9":"iso","Return":"iso"}
        key=caller.GetKeySym()
        if key in keys:
            self.orient(keys[key])
        elif key=="Escape":
            send(change="cancel")
        elif key=="Delete":
            send(change="delete")
        elif key=="F12":
            send(screenshot=True)
        elif self.interactor.GetControlKey() and key in ("z","y"):
            send(change="undo" if key=="z" else "redo")

    def down(self,caller,_):
        self.press=self.interactor.GetEventPosition()
        self.style.OnLeftButtonDown()

    def up(self,caller,_):
        pos=self.interactor.GetEventPosition()
        self.style.OnLeftButtonUp()
        if self.press is not None and math.dist(pos,self.press)<5*self.scale:
            self.pick(*pos)
        self.press=None

    def project(self,pt):
        r=self.renderer
        r.SetWorldPoint(*pt,1.)
        r.WorldToDisplay()
        return r.GetDisplayPoint()

    def unproject(self,x,y,z):
        r=self.renderer
        r.SetDisplayPoint(x,y,z)
        r.DisplayToWorld()
        w=r.GetWorldPoint()
        return [val/w[3] for val in w[:3]]

    def face(self,x,y):
        line=[self.unproject(x,y,z) for z in (0.,1.)]
        self.probe.stdin.write(json.dumps(line)+"\n")
        self.probe.stdin.flush()
        return json.loads(self.probe.stdout.readline())

    def candidates(self,x,y):
        if self.mode in ("smart","center"):
            for c in self.info["metrics"]["cylinders"]:
                if c["arc"]<359.99 or c["axis"] not in ("X","Y","Z"):
                    continue
                index="XYZ".index(c["axis"])
                for sign in (-1,1):
                    pt=c["center"].copy()
                    pt[index]=round(pt[index]+sign*c["height"]/2,6)
                    dx,dy,z=self.project(pt)
                    pixels=math.hypot(dx-x,dy-y)
                    if pixels<15*self.scale and 0<=z<=1:
                        yield pixels,z,{"kind":"center","point":pt,"axis":c["axis"],"diameter":c["diameter"]}
        if self.mode in ("smart","vertex"):
            for pt in self.info["vertices"]:
                dx,dy,z=self.project(pt)
                pixels=math.hypot(dx-x,dy-y)
                if pixels<10*self.scale and 0<=z<=1:
                    yield pixels,z,{"kind":"vertex","point":pt}

    def pick(self,x,y):
        candidates=sorted(self.candidates(x,y),key=lambda row:(round(row[0],2),row[1]))
        found=None
        for _,z,candidate in candidates[:8]:
            px,py,d=self.project(candidate["point"])
            occluder=self.face(px,py)
            if occluder and self.project(occluder["point"])[2]<d-1e-5:
                continue
            found=candidate
            break
        if found is None and self.mode in ("smart","surface"):
            found=self.face(x,y)
        if not found:
            send(hint="请点圆心附近，也可切到正对孔口的视角。" if self.mode=="center" else
                 "没有选中可见几何，请放大或旋转再点。")
            return
        send(point=found)

    def run(self):
        self.interactor.Start()
        self.win.Finalize()


def main():
    parent,w,h,scale,filename,mesh=sys.argv[1:]
    with subprocess.Popen([TOOL,"probe",filename,mesh],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,text=True) as probe:
        try:
            line=probe.stdout.readline()
            if not line:
                send(error=probe.stderr.read()[:230] or "无法加载实体。")
                return
            viewer=Viewer(parent,int(w),int(h),float(scale),mesh,json.loads(line),probe)
            viewer.run()
        finally:
            if probe.poll() is None:
                probe.terminate()


if __name__=="__main__":
    main()
