"""Two local VTK viewports with a shared orthographic camera and optional overlay."""
from __future__ import annotations

import json
import mmap
import os
from pathlib import Path
import select
import sys
import time

os.environ.update(OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="2",VTK_SMP_MAX_THREADS="3")
os.environ.setdefault("LP_NUM_THREADS","2")
from display_edges import edge_lines
from mesh_scene import Index
from mesh_view import AssemblyView,send
from pair_data import checked, prepare_model, prepare_sheet, MAX_TRI, FLAT
import numpy as np
from vtkmodules.vtkCommonMath import vtkMatrix4x4
from vtkmodules.vtkIOGeometry import vtkSTLReader,vtkOBJReader
from vtkmodules.vtkIOPLY import vtkPLYReader
from vtkmodules.vtkIOImport import vtkGLTFImporter
from vtkmodules.vtkIOImage import vtkPNGReader
from vtkmodules.vtkRenderingCore import (vtkActor,vtkCamera,vtkImageActor,vtkPolyDataMapper,
                                        vtkRenderer,vtkRenderWindowInteractor)
from vtkmodules.vtkRenderingOpenGL2 import vtkXOpenGLRenderWindow
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleUser

DIRECTIONS={"front":(0,-1,0),"back":(0,1,0),"right":(1,0,0),"left":(-1,0,0),
            "top":(0,0,1),"bottom":(0,0,-1),"iso":(.76,-1,.72)}
COLORS=((.91,.29,.065),(.04,.36,.94))


def matrix(raw):
    out=vtkMatrix4x4()
    out.DeepCopy(raw.flatten().tolist())
    return out


def bounds(actors):
    extents=np.array([a.GetBounds() for a in actors])
    if not len(extents) or not np.isfinite(extents).all() or np.abs(extents).max()>1e11:
        raise ValueError("模型坐标超出可用范围。")
    low=extents[:,::2].min(axis=0)
    high=extents[:,1::2].max(axis=0)
    if (high<low).any() or (high-low).max()<1e-7:
        raise ValueError("无法读取外形，请检查模型。")
    return low,high


class Internal(AssemblyView):
    """Reuse the bounded, memory-mapped internal mesh reader without creating a second window."""
    def __init__(self,scene):
        self.index=idx=Index(scene)
        if sum(idx.doc["accessors"][idx.primitives[idx.nodes[k].mesh][2]]["count"]//3
               for k in idx.drawable)>12_000_000:
            raise ValueError("装配过大，请选择较小的子装配。")
        with scene.open("rb") as stream:
            self.buffer=mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_READ)
        self.renderer=vtkRenderer()
        self.actors={}
        self.ids={}
        self.data={}
        self.keep=[]
        self.appearance={}
        self.selected=set()
        self.visible=set(idx.drawable)
        self.ghost=self.outline=False
        for k in sorted(idx.drawable):
            self.attach(k)


def load_solid(path):
    reader={".ply":vtkPLYReader,".obj":vtkOBJReader,".stl":vtkSTLReader}[path.suffix.lower()]()
    reader.SetFileName(str(path))
    reader.Update()
    poly=reader.GetOutput()
    if not poly.GetNumberOfPoints() or not 1<=poly.GetNumberOfCells()<=MAX_TRI:
        raise ValueError("模型没有三角面，或网格过大。")
    mapper=vtkPolyDataMapper()
    mapper.SetInputData(poly)
    mapper.ScalarVisibilityOff()
    actor=vtkActor()
    actor.SetMapper(mapper)
    prop=actor.GetProperty()
    prop.SetColor(.38,.59,.82)
    prop.SetInterpolationToPhong()
    prop.SetAmbient(.25)
    prop.SetDiffuse(.71)
    prop.SetSpecular(.18)
    prop.SetSpecularPower(30)
    return [actor]


class Sheet:
    def __init__(self,source,page,root):
        self.png=root/f"{time.monotonic_ns()}.png"
        try:
            self.info=prepare_sheet(source,page,self.png)
            reader=vtkPNGReader()
            reader.SetFileName(str(self.png))
            reader.Update()
            image=reader.GetOutput()
            x,y,_=image.GetDimensions()
            if min(x,y)<2 or x*y>45_000_000:
                raise ValueError("图像尺寸无效。")
            self.actor=vtkImageActor()
            self.actor.SetInputData(image)
            self.actor.InterpolateOn()
            self.actor.SetScale(*(1000/max(x-1,y-1),)*3)
        finally:
            self.png.unlink(missing_ok=True)


class Scene:
    def __init__(self,spec,root):
        self.request=spec
        self.path=p=checked(spec)
        self.flat=p.suffix.lower() in FLAT
        self.root=root
        root.mkdir(mode=0o700)
        self.renderer=r=vtkRenderer()
        r.SetBackground(.882,.91,.949)
        r.SetBackground2(.978,.985,.998)
        r.GradientBackgroundOn()
        r.SetUseFXAA(not self.flat)
        if self.flat:
            self.page(spec["page"])
        else:
            display,self.info=prepare_model(p,root)
            self.actors=self.read(display)
            for a in self.actors:
                r.AddActor(a)
            self.calibrate()
            if "size" not in self.info:
                self.info["size"]=(self.hi-self.lo).round(4).tolist()
            self.lines=None
            self.appearance=[]
            for a in self.actors:
                prop=a.GetProperty()
                self.appearance.append((prop.GetColor(),prop.GetOpacity()))
        checked(spec)

    def read(self,p):
        if p.suffix.lower()!=".glb":
            return load_solid(p)
        if self.info.get("internal"):
            self.reader=Internal(p)
            items=list(self.reader.actors.values())
            # Saved CAD assembly placements are in world axes; convert m to mm.
            orient=np.diag([1000.,1000.,1000.,1.])
        else:
            reader=self.reader=vtkGLTFImporter()
            reader.SetFileName(str(p))
            reader.Update()
            r=reader.GetRenderer()
            collection=r.GetActors()
            if not 0<collection.GetNumberOfItems()<=4000:
                raise ValueError("GLB 没有可用几何，或对象过多。")
            items=[collection.GetItemAsObject(i) for i in range(collection.GetNumberOfItems())]
            orient=np.array([[1000.,0,0,0],[0,0,-1000.,0],[0,1000.,0,0],[0,0,0,1.]])
        actors=[]
        for source in items:
            if not source.GetVisibility() or not source.GetMapper():
                continue
            mat=source.GetMatrix()
            raw=np.array([[mat.GetElement(i,j) for j in range(4)] for i in range(4)])
            a=vtkActor()
            a.SetMapper(source.GetMapper())
            a.GetMapper().ScalarVisibilityOff()
            prop=a.GetProperty()
            prop.SetColor(*source.GetProperty().GetColor())
            prop.SetOpacity(source.GetProperty().GetOpacity())
            prop.SetAmbient(.26)
            prop.SetDiffuse(.72)
            prop.SetSpecular(.15)
            prop.SetSpecularPower(26)
            a.SetUserMatrix(matrix(orient@raw))
            actors.append(a)
        return actors

    def page(self,n):
        temp=Sheet(checked(self.request),n,self.root)
        checked(self.request)
        if getattr(self,"actors",None):
            self.renderer.RemoveActor(self.actors[0])
        self.actors=[temp.actor]
        self.info=temp.info
        self.renderer.AddActor(temp.actor)
        self.calibrate()

    def calibrate(self):
        self.lo,self.hi=bounds(self.actors)
        self.center=(self.lo+self.hi)/2
        self.matrices=[]
        for a in self.actors:
            mat=a.GetMatrix()
            self.matrices.append(np.array([[mat.GetElement(i,j) for j in range(4)] for i in range(4)]))

    def position(self,centered):
        shift=self.center if centered or self.flat else np.zeros(3)
        for a,initial in zip(self.actors,self.matrices):
            raw=initial.copy()
            raw[:3,3]-=shift
            # The full matrix now includes each actor's scale, rotation and translation.
            a.SetScale(1,1,1)
            a.SetPosition(0,0,0)
            a.SetUserMatrix(matrix(raw))
        self.origin=self.center-shift

    def paint(self,overlay,index,alpha,edge):
        if self.flat:
            prop=self.actors[0].GetProperty()
            prop.SetOpacity(alpha if overlay and index else 1.)
            return
        if edge and self.lines is None:
            self.lines=edge_lines(self.actors) or []
            for line in self.lines:
                self.renderer.AddActor(line)
            if not self.lines:
                send(warning="该侧网格较大或没有可用棱线，已保留着色显示。")
        for n,(a,(color,opacity)) in enumerate(zip(self.actors,self.appearance)):
            prop=a.GetProperty()
            prop.SetColor(*(COLORS[index] if overlay else color))
            prop.SetOpacity((alpha if index else 1-alpha) if overlay else opacity)
            a.SetVisibility(not overlay or prop.GetOpacity()>.001)
            if self.lines:
                line=self.lines[n]
                line.SetVisibility(bool(edge and a.GetVisibility()))
                line.SetUserMatrix(a.GetUserMatrix())
                line.GetProperty().SetColor(*(((.48,.17,.025),(.03,.19,.5))[index] if overlay else (.072,.145,.236)))
                line.GetProperty().SetOpacity(min(1.,prop.GetOpacity()*1.45))


class Pair:
    def __init__(self,parent,w,h,scale,request,scratch):
        self.scratch=scratch
        self.scale=scale
        self.state=b""
        self.drag=None
        self.overlay=False
        self.centered=True
        self.edges=False
        self.reversed=False
        self.alpha=.5
        self.scenes=[]
        self.layer=None
        self.hot=0
        specs=json.loads(request.read_text(encoding="utf8"))
        if len(specs)!=2:
            raise ValueError("需要两个文件。")
        for i,spec in enumerate(specs):
            send(progress="正在读取 "+("A" if not i else "B")+" …")
            self.scenes.append(Scene(spec,scratch/str(i)))
        self.flat=[s.flat for s in self.scenes]
        self.compatible=self.flat[0]==self.flat[1]
        self.locked=self.compatible
        self.window=window=vtkXOpenGLRenderWindow()
        window.SetParentInfo(str(parent))
        window.SetSize(w,h)
        window.SetPosition(0,0)
        window.SetMultiSamples(0)
        window.SetWindowName("Forma Compare")
        self.interactor=it=vtkRenderWindowInteractor()
        it.SetRenderWindow(window)
        self.style=vtkInteractorStyleUser()
        it.SetInteractorStyle(self.style)
        for s in self.scenes:
            window.AddRenderer(s.renderer)
        self.arrange()
        it.Initialize()
        self.fit("iso")
        it.AddObserver("TimerEvent",self.tick)
        it.AddObserver("KeyPressEvent",self.key,1.)
        for key,mode in (("Left","turn"),("Middle","pan"),("Right","pan")):
            it.AddObserver(key+"ButtonPressEvent",lambda c,e,m=mode:self.begin(m),1.)
            it.AddObserver(key+"ButtonReleaseEvent",self.release,1.)
        it.AddObserver("MouseMoveEvent",self.move,1.)
        it.AddObserver("MouseWheelForwardEvent",lambda *_:self.zoom(1.22),1.)
        it.AddObserver("MouseWheelBackwardEvent",lambda *_:self.zoom(1/1.22),1.)
        it.CreateRepeatingTimer(32)
        self.draw()
        send(ready=True,window=int(window.GetGenericWindowId().split("_")[1],16),
             info=[s.info for s in self.scenes],compatible=self.compatible)
        self.confirm()

    def arrange(self):
        self.drag=None
        a,b=self.scenes
        if self.layer:
            self.window.RemoveRenderer(self.layer)
            self.layer=None
        self.window.SetNumberOfLayers(1)
        for n,s in enumerate(self.scenes):
            side=n^self.reversed
            s.position(self.centered)
            s.paint(self.overlay,n,self.alpha,self.edges)
            s.renderer.SetLayer(0)
            s.renderer.SetDraw(True)
            s.renderer.SetViewport(side*.5,0.,.5+side*.5,1.)
        if self.overlay:
            a.renderer.SetViewport(0,0,1,1)
            b.renderer.SetDraw(False)
            # Composite B on a transparent, independent depth layer.
            top=self.layer=vtkRenderer()
            self.window.SetNumberOfLayers(2)
            top.SetLayer(1)
            top.SetViewport(0,0,1,1)
            top.SetActiveCamera(a.renderer.GetActiveCamera())
            top.InteractiveOff()
            for actor in b.actors+(getattr(b,"lines",None) or []):
                top.AddActor(actor)
            self.window.AddRenderer(top)
        if self.locked:
            b.renderer.SetActiveCamera(a.renderer.GetActiveCamera())
        elif a.renderer.GetActiveCamera()==b.renderer.GetActiveCamera():
            cam=vtkCamera()
            cam.DeepCopy(a.renderer.GetActiveCamera())
            b.renderer.SetActiveCamera(cam)

    def regions(self,n):
        return self.scenes if self.locked else [self.scenes[n]]

    def fit(self,direction=None):
        w,h=self.window.GetSize()
        aspect=(w if self.overlay else w/2)/max(h,1)
        for n,s in enumerate(self.scenes):
            if n and self.locked:
                break
            group=self.regions(n)
            cam=s.renderer.GetActiveCamera()
            cam.ParallelProjectionOn()
            points=[]
            for g in group:
                corners=np.array([[x,y,z] for x in (g.lo[0],g.hi[0]) for y in (g.lo[1],g.hi[1])
                                  for z in (g.lo[2],g.hi[2])])
                points.extend(corners+g.origin-g.center)
            points=np.array(points)
            target=(points.min(axis=0)+points.max(axis=0))/2
            extent=max(float(np.linalg.norm(np.ptp(points,axis=0))),1e-6)
            name="top" if s.flat else direction
            axis=np.array(DIRECTIONS[name] if name in DIRECTIONS else
                          -np.array(cam.GetDirectionOfProjection()),dtype=float)
            eye=target+axis*(2.4*extent/np.linalg.norm(axis))
            cam.SetPosition(*eye)
            cam.SetFocalPoint(*target)
            if name in DIRECTIONS:
                cam.SetViewUp(*((0,1,0) if name=="top" else (0,-1,0) if name=="bottom" else (0,0,1)))
            cam.OrthogonalizeViewUp()
            transform=cam.GetViewTransformMatrix()
            axes=np.array([[transform.GetElement(i,j) for j in range(3)] for i in range(2)])
            spans=np.abs((points-target)@axes.T).max(axis=0)
            cam.SetParallelScale(max(spans[0]/max(.01,aspect),spans[1],1e-7)*(1.015 if s.flat else 1.09))
            cam.SetClippingRange(extent*.001,extent*6)

    def draw(self):
        self.window.Render()

    def side(self):
        return 0 if self.overlay else (int(self.interactor.GetEventPosition()[0]>=self.window.GetSize()[0]/2)^self.reversed)

    def begin(self,mode):
        n=self.hot=self.side()
        self.drag=(n,"pan" if self.flat[n] or self.interactor.GetShiftKey() else mode,self.interactor.GetEventPosition())

    def release(self,*_):
        if self.drag:
            self.move()
            self.drag=None
            self.confirm()

    def pan(self,cam,dx,dy):
        unit=2*cam.GetParallelScale()/max(self.window.GetSize()[1],1)
        d=np.array(cam.GetDirectionOfProjection())
        up=np.array(cam.GetViewUp())
        side=np.cross(d,up)
        shift=-(side*dx+up*dy)*unit
        cam.SetPosition(*(np.array(cam.GetPosition())+shift))
        cam.SetFocalPoint(*(np.array(cam.GetFocalPoint())+shift))

    def move(self,*_):
        if not self.drag:
            return
        n,mode,old=self.drag
        pos=self.interactor.GetEventPosition()
        dx,dy=pos[0]-old[0],pos[1]-old[1]
        if not dx and not dy:
            return
        cam=self.scenes[n].renderer.GetActiveCamera()
        if mode=="pan":
            self.pan(cam,dx,dy)
        else:
            cam.Azimuth(-dx*.48/max(self.scale,.5))
            cam.Elevation(-dy*.48/max(self.scale,.5))
            cam.OrthogonalizeViewUp()
        self.drag=(n,mode,pos)
        self.draw()

    def zoom(self,factor,mouse=True):
        n=self.hot=self.side() if mouse else self.hot
        cam=self.scenes[n].renderer.GetActiveCamera()
        if mouse:
            w,h=self.window.GetSize()
            x,y=self.interactor.GetEventPosition()
            center=w/2 if self.overlay else w*(.25+.5*(n^self.reversed))
            self.pan(cam,-(x-center)*(1-1/factor),-(y-h/2)*(1-1/factor))
        cam.SetParallelScale(min(1e11,max(1e-8,cam.GetParallelScale()/factor)))
        self.draw()
        self.confirm()

    def key(self,caller,_):
        key=caller.GetKeySym().lower()
        mapping={"1":"front","3":"right","7":"top","9":"iso","return":None}
        if key in mapping:
            self.fit(mapping[key])
            self.draw()
            self.confirm()
        elif key in ("escape","f12","space"):
            send(key=key)

    def confirm(self):
        states=[]
        for s in self.scenes:
            c=s.renderer.GetActiveCamera()
            states.append(dict(eye=c.GetPosition(),target=c.GetFocalPoint(),up=c.GetViewUp(),zoom=c.GetParallelScale()))
        send(updated=True,cameras=states,overlay=self.overlay,linked=self.locked,
             centered=self.centered,edges=self.edges,swapped=self.reversed)

    def command(self,cmd,*args):
        if cmd=="size":
            w,h=self.window.GetSize()
            neww,newh=args
            self.window.SetSize(neww,newh)
            if w<80 or h<80:
                self.fit()
        elif cmd=="view":
            self.fit(*args)
        elif cmd=="edge":
            self.edges=bool(args[0])
            self.arrange()
        elif cmd=="alpha":
            self.alpha=min(1.,max(0.,float(args[0])))
            self.repaint()
        elif cmd in ("sync","center","overlay","swap"):
            if cmd=="sync" and self.compatible and not self.overlay:
                self.locked=bool(args[0])
                if self.locked:
                    self.scenes[0].renderer.SetActiveCamera(self.scenes[self.hot].renderer.GetActiveCamera())
            elif cmd=="center" and not any(self.flat):
                self.centered=bool(args[0])
            elif cmd=="overlay" and self.compatible:
                self.overlay=bool(args[0])
                if self.overlay:
                    if not self.locked:
                        self.scenes[0].renderer.SetActiveCamera(self.scenes[self.hot].renderer.GetActiveCamera())
                    self.hot=0
                    self.locked=True
            elif cmd=="swap" and not self.overlay:
                self.reversed=not self.reversed
            self.arrange()
            if cmd in ("center","overlay"):
                self.fit()
        elif cmd=="zoom":
            self.zoom(*args,mouse=False)
            return
        elif cmd=="page":
            n,new=args
            s=self.scenes[n]
            if not s.flat or not 1<=new<=s.info["pages"]:
                return
            try:
                s.page(new)
            except Exception:
                send(warning="此页无法显示，已保留原画面。")
                return
            self.arrange()
            self.fit()
            send(pages=[g.info for g in self.scenes])
        elif cmd=="capture":
            self.draw()
            AssemblyView.capture(self,*args)
            return
        elif cmd=="quit":
            self.interactor.TerminateApp()
            return
        else:
            return
        self.draw()
        self.confirm()

    def repaint(self):
        for i,s in enumerate(self.scenes):
            s.paint(self.overlay,i,self.alpha,self.edges)

    def tick(self,*_):
        try:
            if not select.select([sys.stdin],[],[],0)[0]:
                return
            text=os.read(sys.stdin.fileno(),65536)
            if not text:
                self.interactor.TerminateApp()
                return
            self.state+=text
            if len(self.state)>131072:
                raise ValueError
            while b"\n" in self.state:
                line,self.state=self.state.split(b"\n",1)
                self.command(*json.loads(line))
        except Exception:
            send(error="对照视图未能更新，请返回后重试。")
            self.interactor.TerminateApp()

    def run(self):
        self.interactor.Start()
        self.window.Finalize()


if __name__=="__main__":
    try:
        parent,w,h,scale,request,scratch=sys.argv[1:]
        Pair(int(parent),int(w),int(h),float(scale),Path(request),Path(scratch)).run()
    except Exception as exc:
        reason=str(exc) if isinstance(exc,ValueError) and not str(exc).isascii() else "对照文件无法读取，请核对文件格式或尝试较小的模型。"
        send(error=reason[:160])
        raise
