"""Journalless VTK view worker. Only accepts a local scene written by sw_mesh.py."""

import json
import math
import mmap
import os
from pathlib import Path
import select
import sys
import time

os.environ.update(OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="2",VTK_SMP_MAX_THREADS="3")
os.environ.setdefault("LP_NUM_THREADS","3")
import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPlane, vtkPolyData
from vtkmodules.vtkCommonMath import vtkMatrix4x4
from vtkmodules.vtkFiltersSources import vtkLineSource, vtkSphereSource
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
from vtkmodules.vtkIOImage import vtkPNGWriter
from vtkmodules.vtkRenderingCore import (
    vtkActor, vtkPolyDataMapper, vtkPropPicker, vtkRenderer, vtkRenderWindowInteractor,
    vtkWindowToImageFilter,
)
from vtkmodules.vtkRenderingOpenGL2 import vtkXOpenGLRenderWindow
from mesh_scene import Index, bounds, delta, middle
from view_state import check_camera
from selection_box import SelectionBox
from display_edges import edge_lines


def send(**message):
    print(json.dumps(message,separators=(",",":"),allow_nan=False),flush=True)


class AssemblyView:
    def __init__(self, parent, width, height, scale, scene, scratch):
        self.index=idx=Index(scene)
        with scene.open("rb") as stream:
            self.buffer=mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_READ)
        self.scratch=scratch
        self.scale=scale
        self.actors={}
        self.ids={}
        self.data={}
        self.keep=[]
        self.appearance={}
        self.selected=set()
        self.visible=set(idx.drawable)
        self.explode=0
        self.outline=False
        self.lines=None
        self.ghost=False
        self.measuring=False
        self.markers=[]
        self.points=[]
        self.clip=None
        self.state=b""
        self.last=(None,0.)
        self.press=None
        self.renderer=r=vtkRenderer()
        self.window=w=vtkXOpenGLRenderWindow()
        w.SetParentInfo(str(parent))
        w.SetSize(width,height)
        w.SetPosition(0,0)
        w.SetMultiSamples(0)
        w.SetWindowName("Forma Assembly")
        w.AddRenderer(r)
        r.SetBackground(.884,.913,.954)
        r.SetBackground2(.97,.978,.994)
        r.GradientBackgroundOn()
        r.SetUseFXAA(True)
        self.picker=vtkPropPicker()
        for k in sorted(idx.drawable):
            self.attach(k)
        self.interactor=i=vtkRenderWindowInteractor()
        i.SetRenderWindow(w)
        self.style=vtkInteractorStyleTrackballCamera()
        i.SetInteractorStyle(self.style)
        i.Initialize()
        i.AddObserver("TimerEvent",self.tick)
        self.style.AddObserver("CharEvent",lambda *_:None)
        self.style.AddObserver("LeftButtonPressEvent",self.down)
        self.style.AddObserver("LeftButtonReleaseEvent",self.up)
        self.box=SelectionBox(self,send)
        i.AddObserver("KeyPressEvent",self.key,1.)
        i.CreateRepeatingTimer(40)
        self.orient("iso")
        send(ready=True,window=int(w.GetGenericWindowId().split("_")[1],16))

    def array(self, a, dtype, cols):
        start,n=self.index.span(a)
        raw=np.frombuffer(self.buffer,dtype=dtype,count=n//4,offset=start).reshape(-1,cols)
        return raw

    def mapper(self, p, n, i):
        key=p,n,i
        if key in self.data:
            return self.data[key]
        xyz=self.array(p,"<f4",3)
        normals=self.array(n,"<f4",3)
        indices=self.array(i,"<i4",3)
        if (not len(xyz) or not len(indices) or len(xyz)!=len(normals) or not np.isfinite(xyz).all()
                or not np.isfinite(normals).all() or indices.min()<0 or indices.max()>=len(xyz)):
            raise ValueError("Invalid mesh")
        poly=vtkPolyData()
        coords=vtkPoints()
        points=numpy_to_vtk(xyz)
        vector=numpy_to_vtk(normals)
        coords.SetData(points)
        poly.SetPoints(coords)
        poly.GetPointData().SetNormals(vector)
        cells=vtkCellArray()
        offsets=numpy_to_vtk(np.arange(0,indices.size+1,3,dtype=np.int32))
        conn=numpy_to_vtk(indices.ravel())
        cells.SetData(offsets,conn)
        poly.SetPolys(cells)
        self.keep.append((points,vector,offsets,conn))
        mapper=vtkPolyDataMapper()
        mapper.SetInputData(poly)
        self.data[key]=mapper
        return mapper

    def attach(self,k):
        index=self.index
        node=index.doc["nodes"][k]
        pos,nor,tri,style=index.primitives[node["mesh"]]
        actor=vtkActor()
        actor.SetMapper(self.mapper(pos,nor,tri))
        m=vtkMatrix4x4()
        source=node["matrix"]
        for row in range(4):
            for col in range(4):
                m.SetElement(row,col,source[4*col+row])
        actor.SetUserMatrix(m)
        material=index.doc["materials"][style]["pbrMetallicRoughness"]["baseColorFactor"]
        color=tuple(min(.97,max(.11,v**(1/2.2))) for v in material[:3])
        self.appearance[k]=(color,material[3])
        prop=actor.GetProperty()
        prop.SetInterpolationToPhong()
        prop.SetAmbient(.23)
        prop.SetDiffuse(.74)
        prop.SetSpecular(.17)
        prop.SetSpecularPower(26)
        prop.SetEdgeColor(.16,.24,.35)
        self.renderer.AddActor(actor)
        self.actors[k]=actor
        self.ids[actor.GetAddressAsString("vtkActor")]=k
        self.paint(k)

    def paint(self,k):
        prop=self.actors[k].GetProperty()
        color,alpha=self.appearance[k]
        chosen=k in self.selected
        selected=chosen and not self.visible<=self.selected
        prop.SetColor(*((.10,.48,.97) if selected else color))
        prop.SetOpacity(1. if selected else min(alpha,.14) if self.ghost and self.selected and not chosen else alpha)
        if self.outline and getattr(self,"lines",None) is None:
            ids=list(self.actors)
            lines=edge_lines([self.actors[i] for i in ids])
            self.lines=dict(zip(ids,lines)) if lines else {}
            if not lines:
                send(warning="此模型的网格过大，已保留着色视图。")
            for idx,line in self.lines.items():
                line.SetUserMatrix(self.actors[idx].GetUserMatrix())
                if self.clip:
                    line.GetMapper().AddClippingPlane(self.clip)
                self.renderer.AddActor(line)
        if getattr(self,"lines",None):
            line=self.lines[k]
            line.SetVisibility(bool(self.outline and k in self.visible))
            line.GetProperty().SetColor(*((.025,.21,.53) if selected else (.06,.12,.20)))
            line.GetProperty().SetOpacity(min(1.,prop.GetOpacity()*1.3))

    def fit(self, subset=None):
        # Use transformed bounding boxes, including the current explode displacement.
        ids=(subset or self.visible)&self.visible
        if not ids:
            return
        boxes=[self.actors[k].GetBounds() for k in ids]
        box=tuple(f(b[i] for b in boxes) for i,f in enumerate((min,max,min,max,min,max)))
        r=self.renderer
        r.ResetCamera(box)
        camera=r.GetActiveCamera()
        if camera.GetParallelProjection():
            w,h=self.window.GetSize()
            t=camera.GetViewTransformMatrix()
            center=camera.GetFocalPoint()
            corners=[(x,y,z) for x in box[0:2] for y in box[2:4] for z in box[4:6]]
            def span(a):
                return max(abs(sum(t.GetElement(a,k)*(pt[k]-center[k]) for k in range(3))) for pt in corners)
            camera.SetParallelScale(max(span(0)*h/max(w,1),span(1),1e-6)*1.095)
        r.ResetCameraClippingRange()

    def orient(self, name):
        positions={"front":(-1,0,0),"back":(1,0,0),"right":(0,0,1),"left":(0,0,-1),
                   "top":(0,1,0),"bottom":(0,-1,0),"iso":(.65,.53,1)}
        cam=self.renderer.GetActiveCamera()
        if name=="ortho":
            cam.SetParallelProjection(not cam.GetParallelProjection())
        elif name in positions:
            pos=positions[name]
            cam.SetPosition(*pos)
            cam.SetFocalPoint(0,0,0)
            cam.SetViewUp(*((0,0,-1) if name=="top" else (0,0,1) if name=="bottom" else (0,1,0)))
            cam.OrthogonalizeViewUp()
            cam.ParallelProjectionOn()
        self.fit()
        self.window.Render()

    def update(self, ids, selected, amount, ghost, edge, fit):
        visible=set(ids)&self.index.drawable
        selected=set(selected)&self.index.drawable
        if not visible:
            return
        if visible!=self.visible or amount!=self.explode:
            self.clear()
            self.cut(None)
        for k in visible ^ self.visible:
            self.actors[k].SetVisibility(k in visible)
        if amount!=self.explode:
            for k,actor in self.actors.items():
                vec=delta(self.index.nodes[k].bounds,self.index.bounds,amount)
                frame=actor.GetUserMatrix()
                original=self.index.doc["nodes"][k]["matrix"]
                for a,d in enumerate(vec):
                    frame.SetElement(a,3,original[12+a]+d)
        repaint=(self.actors if ghost or self.ghost or edge!=self.outline else self.selected|selected|(self.visible^visible))
        self.visible,self.selected,self.explode,self.ghost,self.outline=visible,selected,amount,ghost,edge
        for k in repaint:
            self.paint(k)
        if fit:
            self.fit()
        self.renderer.ResetCameraClippingRange()

    def cut(self, axis, ratio=.5, reverse=False):
        mappers=set(self.data.values())|{line.GetMapper() for line in (self.lines or {}).values()}
        for mapper in mappers:
            mapper.RemoveAllClippingPlanes()
        self.clip=None
        if axis is None:
            return
        b=bounds(self.index.nodes[k] for k in self.visible)
        k="XYZ".index(axis)
        v=middle(b)
        origin=list(v)
        origin[k]=b[2*k]+(b[2*k+1]-b[2*k])*ratio
        normal=[0.,0.,0.]
        normal[k]=-1. if reverse else 1.
        self.clip=plane=vtkPlane()
        plane.SetOrigin(*origin)
        plane.SetNormal(*normal)
        for mapper in mappers:
            mapper.AddClippingPlane(plane)

    def camera(self):
        cam=self.renderer.GetActiveCamera()
        return dict(eye=list(cam.GetPosition()),target=list(cam.GetFocalPoint()),
                    up=list(cam.GetViewUp()),parallel=bool(cam.GetParallelProjection()),
                    angle=cam.GetViewAngle(),scale=cam.GetParallelScale())

    def restore_camera(self,value):
        check_camera(value)
        cam=self.renderer.GetActiveCamera()
        cam.SetPosition(*value["eye"])
        cam.SetFocalPoint(*value["target"])
        cam.SetViewUp(*value["up"])
        cam.SetParallelProjection(value["parallel"])
        cam.SetViewAngle(value["angle"])
        cam.SetParallelScale(value["scale"])
        self.renderer.ResetCameraClippingRange()

    def capture(self,name):
        if not name.isdecimal() or len(name)>23:
            return
        target=self.scratch/(name+".png")
        if target.exists() or target.is_symlink():
            return
        frame=vtkWindowToImageFilter()
        frame.SetInput(self.window)
        frame.ReadFrontBufferOff()
        frame.SetInputBufferTypeToRGB()
        writer=vtkPNGWriter()
        writer.SetInputConnection(frame.GetOutputPort())
        writer.SetFileName(str(target))
        writer.Write()
        send(capture=name,ok=target.is_file())

    def tick(self,*_):
        try:
            self.handle()
        except Exception:
            send(error="三维窗口处理操作失败，仍可返回看图。")
            self.interactor.TerminateApp()

    def handle(self):
        if not select.select([sys.stdin],[],[],0)[0]:
            return
        text=os.read(sys.stdin.fileno(),131072)
        if not text:
            self.interactor.TerminateApp()
            return
        self.state+=text
        if len(self.state)>4*1024*1024:
            raise ValueError("Request too large")
        refresh=False
        while b"\n" in self.state:
            raw,self.state=self.state.split(b"\n",1)
            action,*args=json.loads(raw)
            if action=="quit":
                self.interactor.TerminateApp()
                return
            if action=="size":
                self.window.SetSize(*args)
                refresh=True
            elif action=="view":
                self.orient(*args)
            elif action=="state":
                self.update(*args)
                refresh=True
            elif action=="fit":
                self.fit(self.selected)
                refresh=True
            elif action=="cut":
                self.clear()
                self.cut(*args)
                refresh=True
            elif action=="box":
                self.box.mode(bool(args[0]))
                send(boxMode=self.box.armed)
            elif action=="measure":
                self.measuring=args[0]
                if self.measuring and self.box.armed:
                    self.box.mode(False)
                    send(boxMode=False)
                self.clear()
                refresh=True
            elif action=="camera":
                camera=self.camera()
                try:
                    check_camera(camera)
                except ValueError:
                    camera=None
                send(camera=camera,token=args[0])
            elif action=="restore":
                self.restore_camera(args[0])
                self.window.Render()
                refresh=False
                send(updated=True,restored=args[1])
            elif action=="capture":
                if refresh:
                    self.window.Render()
                    refresh=False
                self.capture(*args)
        if refresh:
            self.window.Render()
            send(updated=True)

    def key(self,caller,_):
        key=caller.GetKeySym()
        mapping={"1":"front","3":"right","7":"top","9":"iso","5":"ortho","Return":"iso"}
        if key=="Escape" and (self.box.armed or self.box.origin):
            self.box.mode(False)
            send(boxMode=False)
        elif key in mapping:
            self.orient(mapping[key])
        elif key in ("Escape","h","H","i","I","f","F","F8","F9","F12","Delete","z","Z"):
            send(key=key)

    def down(self,caller,_):
        if self.box.start():
            self.press=None
            return
        self.press=self.interactor.GetEventPosition()
        self.style.OnLeftButtonDown()

    def up(self,caller,_):
        if self.box.end():
            return
        x,y=self.interactor.GetEventPosition()
        self.style.OnLeftButtonUp()
        if self.press is None or math.dist((x,y),self.press)>5*self.scale:
            return
        self.press=None
        ok=self.picker.Pick(x,y,0,self.renderer)
        actor=self.picker.GetActor() if ok else None
        key=self.ids.get(actor.GetAddressAsString("vtkActor")) if actor else None
        if self.measuring:
            if key is not None and not self.explode:
                self.mark(self.picker.GetPickPosition())
            return
        now=time.monotonic()
        double=key is not None and self.last[0]==key and now-self.last[1]<.42
        self.last=(key,now)
        send(picked=key,add=bool(self.interactor.GetControlKey()),isolate=double)

    def clear(self):
        for actor in self.markers:
            self.renderer.RemoveActor(actor)
        self.markers.clear()
        self.points.clear()

    def mark(self,point):
        if len(self.points)==2:
            self.clear()
        self.points.append(point)
        diameter=math.sqrt(sum((hi-lo)**2 for lo,hi in zip(self.index.bounds[::2],self.index.bounds[1::2])))
        source=vtkSphereSource()
        source.SetRadius(max(1e-6,min(.004*diameter,self.renderer.GetActiveCamera().GetParallelScale()*.014)))
        source.SetCenter(*point)
        self.marker(source)
        if len(self.points)==2:
            line=vtkLineSource()
            line.SetPoint1(*self.points[0])
            line.SetPoint2(*self.points[1])
            self.marker(line)
        self.window.Render()
        send(points=[[round(1000*x,5) for x in pt] for pt in self.points])

    def marker(self,source):
        actor=vtkActor()
        mapper=vtkPolyDataMapper()
        mapper.SetInputConnection(source.GetOutputPort())
        actor.SetMapper(mapper)
        actor.PickableOff()
        actor.GetProperty().SetColor(.98,.33,.08)
        actor.GetProperty().SetLineWidth(3.)
        self.markers.append(actor)
        self.renderer.AddActor(actor)

    def run(self):
        self.interactor.Start()
        self.window.Finalize()


if __name__=="__main__":
    try:
        parent,width,height,scale,scene,scratch=sys.argv[1:]
        AssemblyView(int(parent),int(width),int(height),float(scale),Path(scene),Path(scratch)).run()
    except Exception:
        send(error="装配选择视图加载失败，仍可以用普通看图模式。")
        raise

