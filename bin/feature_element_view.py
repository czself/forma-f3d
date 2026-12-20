"""Local child process. Display only the rebuilt single solid, never an editable mesh."""
import json
import math
import os
from pathlib import Path
import select
import sys

os.environ.update(OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",VTK_SMP_MAX_THREADS="2")
os.environ.setdefault("LP_NUM_THREADS","2")

from vtkmodules.vtkCommonCore import vtkPoints, vtkUnsignedCharArray
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkDataObject, vtkPolyData, vtkSelectionNode
from vtkmodules.vtkFiltersSources import vtkSphereSource
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper, vtkRenderer, vtkRenderWindowInteractor
from vtkmodules.vtkRenderingOpenGL2 import vtkOpenGLHardwareSelector, vtkXOpenGLRenderWindow

from feature_preview import TOOL, execute, prepare


def send(**data):
    print(json.dumps(data,allow_nan=False,separators=(",",":")),flush=True)


VIEWS = {"iso":(.75,-1,.9),"+X":(1,0,0),"-X":(-1,0,0),"+Y":(0,1,0),
         "-Y":(0,-1,0),"+Z":(0,0,1),"-Z":(0,0,-1)}


class ElementView:
    def __init__(self, parent, width, height, scale, model):
        self.scale = scale
        self.model = model
        self.actors = {}
        self.cells = {}
        self.colors = {}
        self.group = "edges"
        self.press = None
        self.last = b""
        self.renderer = r = vtkRenderer()
        self.window = w = vtkXOpenGLRenderWindow()
        w.SetParentInfo(str(parent))
        w.SetSize(width,height)
        w.SetPosition(0,0)
        w.SetMultiSamples(0)
        w.SetWindowName("Forma Feature")
        w.AddRenderer(r)
        r.SetBackground(.88,.92,.96)
        r.SetBackground2(.98,.99,1.)
        r.GradientBackgroundOn()
        r.SetUseFXAA(True)
        self.build_scene()
        self.marker=vtkSphereSource()
        self.marker.SetThetaResolution(18)
        self.marker.SetPhiResolution(14)
        self.marker.SetRadius(.012*max(model["size"]))
        mapper=vtkPolyDataMapper()
        mapper.SetInputConnection(self.marker.GetOutputPort())
        self.pin=vtkActor()
        self.pin.SetMapper(mapper)
        self.pin.GetProperty().SetColor(.02,.28,.81)
        self.pin.GetProperty().LightingOff()
        self.pin.PickableOff()
        self.pin.VisibilityOff()
        self.renderer.AddActor(self.pin)
        self.interactor = it = vtkRenderWindowInteractor()
        it.SetRenderWindow(w)
        self.style = vtkInteractorStyleTrackballCamera()
        it.SetInteractorStyle(self.style)
        it.Initialize()
        self.style.AddObserver("CharEvent",lambda *_:None)
        self.style.AddObserver("LeftButtonPressEvent",self.down)
        self.style.AddObserver("LeftButtonReleaseEvent",self.up)
        it.AddObserver("TimerEvent",self.tick)
        it.CreateRepeatingTimer(40)
        self.orient("iso")
        self.window.Render()
        send(ready=True,window=int(w.GetGenericWindowId().split("_")[1],16),**self.ready_data())

    def build_scene(self):
        for group in ("faces","edges"):
            self.attach(group)
        self.paint("edges",[])

    def ready_data(self):
        return {"refs":{key:[obj["ref"] for obj in self.model[key]] for key in self.actors}}

    def attach(self, group):
        coordinates=vtkPoints()
        coordinates.SetDataTypeToDouble()
        cells=vtkCellArray()
        owners=[]
        for idx,obj in enumerate(self.model[group]):
            offset=coordinates.GetNumberOfPoints()
            for point in obj["points"]:
                coordinates.InsertNextPoint(point)
            if group=="faces":
                for triangle in obj["tri"]:
                    cells.InsertNextCell(3,[offset+i for i in triangle])
                    owners.append(idx)
            else:
                count=coordinates.GetNumberOfPoints()-offset
                cells.InsertNextCell(count,list(range(offset,offset+count)))
                owners.append(idx)
        colors=vtkUnsignedCharArray()
        colors.SetNumberOfComponents(3)
        colors.SetNumberOfTuples(len(owners))
        data=vtkPolyData()
        data.SetPoints(coordinates)
        if group=="faces":
            data.SetPolys(cells)
        else:
            data.SetLines(cells)
        data.GetCellData().SetScalars(colors)
        mapper=vtkPolyDataMapper()
        mapper.SetInputData(data)
        mapper.SetScalarModeToUseCellData()
        mapper.SetColorModeToDirectScalars()
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        if group=="edges":
            mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-1,-2)
        actor=vtkActor()
        actor.SetMapper(mapper)
        prop=actor.GetProperty()
        if group=="faces":
            prop.SetAmbient(.30)
            prop.SetDiffuse(.75)
            prop.SetSpecular(.12)
            prop.SetSpecularPower(23)
        else:
            prop.LightingOff()
        self.renderer.AddActor(actor)
        self.cells[group]=owners
        self.colors[group]=colors
        self.actors[group]=actor

    def paint(self,group,selection):
        self.group=group
        chosen=set(selection)
        for key,owners in self.cells.items():
            plain=(119,164,214) if key=="faces" else (31,63,101)
            colors=self.colors[key]
            for cell,idx in enumerate(owners):
                colors.SetTuple3(cell,*((254,123,25) if group==key and idx in chosen else plain))
            colors.Modified()
        self.actors["edges"].GetProperty().SetLineWidth(max(1.5,(3 if group=="edges" else 1.4)*self.scale))

    def orient(self, view):
        cam=self.renderer.GetActiveCamera()
        cam.SetFocalPoint(0,0,0)
        cam.SetPosition(*VIEWS[view])
        cam.SetViewUp(*((0,1,0) if view.endswith("Z") else (0,0,1)))
        cam.OrthogonalizeViewUp()
        cam.ParallelProjectionOn()
        self.renderer.ResetCamera()
        cam.Zoom(1.14)

    def down(self,*_):
        self.press=self.interactor.GetEventPosition()
        self.style.OnLeftButtonDown()

    def up(self,*_):
        x,y=self.interactor.GetEventPosition()
        self.style.OnLeftButtonUp()
        start,self.press=self.press,None
        if start is None or math.dist((x,y),start)>4*self.scale:
            return
        try:
            idx=self.pick(x,y)
            if self.group=="faces" and idx is not None:
                send(picked=idx,point=self.hit_point(idx,x,y),group=self.group)
            else:
                send(picked=idx,group=self.group)
        except (RuntimeError,ValueError,TypeError):
            send(warning="无法识别该处，可放大后重试。")
        self.window.Render()

    def hit_point(self,idx,x,y):
        ref=self.model["faces"][idx]["ref"]
        if ref[0]!=0:
            return None
        # Intersect the display ray with the actual axial plane. Mesh vertices
        # are never projected back into the feature history.
        axis=max(range(3),key=lambda i:abs(ref[11+i]))
        if abs(ref[11+axis])<.999999 or any(abs(ref[11+i])>1e-6 for i in range(3) if i!=axis):
            return None

        def world(z):
            self.renderer.SetDisplayPoint(x,y,z)
            self.renderer.DisplayToWorld()
            p=self.renderer.GetWorldPoint()
            return [v/p[3] for v in p[:3]]
        a,b=world(0.),world(1.)
        component=b[axis]-a[axis]
        if abs(component)<1e-8:
            return None
        t=(ref[2+axis]-a[axis])/component
        return [round(u+(v-u)*t,6) for u,v in zip(a,b)]

    def pick(self,x,y):
        # A depth-tested ID pass excludes edges behind the visible surfaces.
        width,height=self.window.GetSize()
        tolerance=max(4,round(8*self.scale)) if self.group=="edges" else 1
        selector=vtkOpenGLHardwareSelector()
        selector.SetRenderer(self.renderer)
        selector.SetArea(max(0,x-tolerance),max(0,y-tolerance),
                         min(width-1,x+tolerance),min(height-1,y+tolerance))
        selector.SetFieldAssociation(vtkDataObject.FIELD_ASSOCIATION_CELLS)
        visible=self.pin.GetVisibility()
        self.pin.VisibilityOff()
        try:
            hits=selector.Select()
        finally:
            self.pin.SetVisibility(visible)
        if not hits:
            return None
        found=set()
        for i in range(hits.GetNumberOfNodes()):
            node=hits.GetNode(i)
            prop=node.GetProperties().Get(vtkSelectionNode.PROP())
            if prop!=self.actors[self.group]:
                continue
            ids=node.GetSelectionList()
            for j in range(ids.GetNumberOfValues()):
                cell=ids.GetValue(j)
                if 0<=cell<len(self.cells[self.group]):
                    found.add(self.cells[self.group][cell])
        if self.group=="faces":
            return found.pop() if len(found)==1 else None

        def distance(idx):
            best=float("inf")
            previous=None
            for point in self.model["edges"][idx]["points"]:
                self.renderer.SetWorldPoint(*point,1.)
                self.renderer.WorldToDisplay()
                u,v,_=self.renderer.GetDisplayPoint()
                if previous:
                    a,b=previous
                    du,dv=u-a,v-b
                    t=max(0,min(1,((x-a)*du+(y-b)*dv)/max(du*du+dv*dv,1e-10)))
                    best=min(best,math.hypot(x-a-t*du,y-b-t*dv))
                previous=u,v
            return best
        return min(found,key=distance,default=None)

    def tick(self,*_):
        if not select.select([sys.stdin],[],[],0)[0]:
            return
        chunk=os.read(sys.stdin.fileno(),32768)
        if not chunk:
            self.interactor.TerminateApp()
            return
        self.last+=chunk
        while b"\n" in self.last:
            raw,self.last=self.last.split(b"\n",1)
            command,*args=json.loads(raw)
            if command=="quit":
                self.interactor.TerminateApp()
                return
            if command=="size":
                self.window.SetSize(*args)
            elif command=="view":
                self.orient(*args)
            else:
                self.command(command,args)
        self.window.Render()

    def command(self,command,args):
        if command=="mark":
            self.pin.SetVisibility(bool(args))
            if args:
                self.marker.SetCenter(*args)
        elif command=="paint":
            self.paint(*args)

    def run(self):
        self.interactor.Start()
        self.window.Finalize()


if __name__=="__main__":
    try:
        parent,width,height,scale,file,root=sys.argv[1:]
        folder=Path(root)
        spec=json.loads((folder/"request.json").read_text())
        base,operations=prepare(Path(file),folder,spec)
        model=json.loads(execute([TOOL,"feature-elements",base],json.dumps(operations)))
        ElementView(int(parent),int(width),int(height),float(scale),model).run()
    except ValueError as exc:
        send(error=str(exc)[:180] or "无法显示边和面。")
    except Exception:
        send(error="无法显示点选窗口，请检查零件或重试。")
        raise
