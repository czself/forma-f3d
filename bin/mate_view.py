"""独立的配合面选择视图。三角片只对应原 STEP 面的编号。"""

import json
import math
import os
from pathlib import Path
import select
import struct
import sys

os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", VTK_SMP_MAX_THREADS="2")
os.environ.setdefault("LP_NUM_THREADS", "2")
import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkFiltersSources import vtkLineSource, vtkRegularPolygonSource
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
from vtkmodules.vtkRenderingCore import (
    vtkActor, vtkCellPicker, vtkPolyDataMapper, vtkRenderer, vtkRenderWindowInteractor,
)
from vtkmodules.vtkRenderingOpenGL2 import vtkXOpenGLRenderWindow

from display_edges import edge_lines


def send(**message):
    print(json.dumps(message, separators=(",", ":"), allow_nan=False), flush=True)


def vector(values):
    n = math.hypot(*values)
    return tuple(x/n for x in values)


def read_mesh(path, spans):
    with path.open("rb") as stream:
        magic, count = struct.unpack("<4sI", stream.read(8))
        if magic != b"FFP1" or count != len(spans) or not 1 <= count <= 2000:
            raise ValueError("配合面与网格不一致。")
        for ranges in spans:
            nv, nf = struct.unpack("<II", stream.read(8))
            if not 1 <= nv <= 6_000_000 or not 1 <= nf <= 8_000_000 or sum(n for _, n in ranges) != nf:
                raise ValueError("点选网格数量异常。")
            coords = np.fromfile(stream, "<f4", 3*nv).reshape(nv, 3)
            normals = np.fromfile(stream, "<f4", 3*nv).reshape(nv, 3)
            triangles = np.fromfile(stream, "<i4", 3*nf)
            if (not np.isfinite(coords).all() or not np.isfinite(normals).all()
                    or triangles.size != 3*nf or triangles.min() < 0 or triangles.max() >= nv):
                raise ValueError("无法使用此点选网格。")
            indices = np.repeat(np.array([i for i, _ in ranges], dtype=np.int32),
                                [n for _, n in ranges])
            yield coords, normals, triangles, indices
        if stream.read(1):
            raise ValueError("点选网格长度有误。")


class FacePicker:
    def __init__(self, parent, width, height, scale, mesh, folder):
        data = json.loads((folder / "faces.json").read_text())
        self.faces = {face["id"]: face for face in data["faces"]}
        self.scale = scale
        self.selected = None
        self.cylinders = False
        self.press = None
        self.pending = b""
        self.actors = {}
        self.indices = {}
        self.colors = {}
        self.keep = []
        self.renderer = r = vtkRenderer()
        self.win = win = vtkXOpenGLRenderWindow()
        win.SetParentInfo(str(parent))
        win.SetSize(width, height)
        win.SetPosition(0, 0)
        win.SetMultiSamples(0)
        win.SetWindowName("Forma Mate")
        win.AddRenderer(r)
        r.SetUseFXAA(True)
        r.SetBackground(.88, .92, .96)
        r.SetBackground2(.98, .99, 1.)
        r.GradientBackgroundOn()
        self.picker = vtkCellPicker()
        self.picker.SetTolerance(.0002)
        for points, normals, triangles, ids in read_mesh(mesh, data["spans"]):
            actor = self.body(points, normals, triangles, ids)
            key = actor.GetAddressAsString("vtkActor")
            self.actors[key] = actor
            self.indices[key] = ids
        self.bounds = r.ComputeVisiblePropBounds()
        self.span = math.hypot(*(b-a for a,b in zip(self.bounds[::2], self.bounds[1::2])))
        for edge in edge_lines(list(self.actors.values())) or ():
            edge.GetProperty().SetColor(.15, .25, .35)
            edge.GetProperty().SetLineWidth(1.1*scale)
            r.AddActor(edge)
        self.guide = vtkLineSource()
        self.line = self.guide_actor(self.guide, 3)
        self.rims = []
        for _ in range(2):
            rim = vtkRegularPolygonSource()
            rim.GeneratePolygonOff()
            rim.SetNumberOfSides(144)
            actor = self.guide_actor(rim, 2.5)
            self.rims.append((rim, actor))
        self.interactor = i = vtkRenderWindowInteractor()
        i.SetRenderWindow(win)
        self.style = vtkInteractorStyleTrackballCamera()
        i.SetInteractorStyle(self.style)
        i.Initialize()
        i.AddObserver("TimerEvent", self.tick)
        i.AddObserver("KeyPressEvent", self.key, 1.)
        self.style.AddObserver("CharEvent", lambda *_: None)
        self.style.AddObserver("LeftButtonPressEvent", self.down)
        self.style.AddObserver("LeftButtonReleaseEvent", self.up)
        i.CreateRepeatingTimer(45)
        self.orient(data["initial"])
        send(ready=True, window=int(win.GetGenericWindowId().split("_")[1], 16))

    def guide_actor(self, source, width):
        mapper = vtkPolyDataMapper()
        mapper.SetInputConnection(source.GetOutputPort())
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-3., -3.)
        actor = vtkActor()
        actor.SetMapper(mapper)
        actor.PickableOff()
        actor.VisibilityOff()
        actor.GetProperty().SetLineWidth(width*self.scale)
        actor.GetProperty().SetColor(.96, .35, .025)
        actor.GetProperty().LightingOff()
        self.renderer.AddActor(actor)
        return actor

    def body(self, points, normals, triangles, ids):
        poly = vtkPolyData()
        xyz = vtkPoints()
        xyz.SetData(numpy_to_vtk(points))
        poly.SetPoints(xyz)
        poly.GetPointData().SetNormals(numpy_to_vtk(normals))
        cells = vtkCellArray()
        offsets = np.arange(0, len(triangles)+1, 3, dtype=np.int32)
        cells.SetData(numpy_to_vtk(offsets), numpy_to_vtk(triangles))
        poly.SetPolys(cells)
        mapper = vtkPolyDataMapper()
        mapper.SetInputData(poly)
        mapper.SetScalarModeToUseCellData()
        mapper.SetColorModeToDirectScalars()
        actor = vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetInterpolationToPhong()
        prop.SetAmbient(.30)
        prop.SetDiffuse(.69)
        prop.SetSpecular(.08)
        colors = np.full((len(ids), 3), (156, 191, 222), dtype=np.uint8)
        values = numpy_to_vtk(colors)
        poly.GetCellData().SetScalars(values)
        self.colors[actor.GetAddressAsString("vtkActor")] = (colors, values)
        self.keep.append((points, normals, triangles, offsets))
        self.renderer.AddActor(actor)
        return actor

    def choose(self, index, cylinder_mode):
        self.cylinders = cylinder_mode
        if self.selected == index:
            return
        self.selected = index
        for key, (colors, values) in self.colors.items():
            colors[:] = (156, 191, 222)
            if index:
                colors[self.indices[key] == index] = (5, 120, 250)
            values.Modified()
        face = self.faces.get(index)
        self.line.SetVisibility(bool(face))
        for _, actor in self.rims:
            actor.VisibilityOff()
        if face:
            axis = vector(face["axis"])
            length = self.span*.12
            cylinder = face["kind"] == "cylinder"
            if cylinder:
                length += face["length"]/2
            start = -length if cylinder else 0.
            def at(dist):
                return [p + u*dist for p, u in zip(face["center"], axis)]
            self.guide.SetPoint1(*at(start))
            self.guide.SetPoint2(*at(length))
            # Viewed along the axis even the highlighted bore wall disappears.
            # Trace the ends of complete cylindrical faces in the same colour.
            if cylinder and face["arc"] >= 359.99:
                for sign, (rim, actor) in zip((-1, 1), self.rims):
                    rim.SetCenter(*at(sign*face["length"]*.5))
                    rim.SetNormal(*axis)
                    rim.SetRadius(face["diameter"]*.5)
                    actor.VisibilityOn()
        self.renderer.ResetCameraClippingRange()

    def orient(self, name):
        positions = {"front": (0,-1,0), "back": (0,1,0), "right": (1,0,0), "left": (-1,0,0),
                     "top": (0,0,1), "bottom": (0,0,-1), "iso": (.70,-1,.78), "under": (.70,-1,-.78)}
        r = self.renderer
        cam = r.GetActiveCamera()
        center = [(lo+hi)/2 for lo,hi in zip(self.bounds[::2], self.bounds[1::2])]
        if name == "normal" and self.selected:
            direction = self.faces[self.selected]["axis"]
        elif name == "opposite":
            direction = cam.GetDirectionOfProjection()
        else:
            direction = positions.get(name, positions["iso"])
        direction = vector(direction)
        cam.SetFocalPoint(*center)
        cam.SetPosition(*(c+u*max(1.,self.span*2) for c,u in zip(center,direction)))
        up = (0,1 if direction[2]>0 else -1,0) if abs(direction[2])>.98 else (0,0,1)
        cam.SetViewUp(*up)
        cam.OrthogonalizeViewUp()
        cam.ParallelProjectionOn()
        m = cam.GetViewTransformMatrix()
        width, height = self.win.GetSize()
        length = [(hi-lo)/2 for lo, hi in zip(self.bounds[::2], self.bounds[1::2])]
        def extent(i):
            return sum(abs(m.GetElement(i,k))*length[k] for k in range(3))
        cam.SetParallelScale(max(1.e-5, extent(0)*height/max(1,width), extent(1))*1.14)
        r.ResetCameraClippingRange()
        self.win.Render()

    def key(self, caller, _):
        key = caller.GetKeySym()
        name = {"1":"front","3":"right","7":"top","9":"iso","f":"normal","F":"normal","Return":"iso"}.get(key)
        if name:
            self.orient(name)
        elif key == "Escape":
            send(cancel=True)

    def down(self, caller, _):
        self.press = self.interactor.GetEventPosition()
        self.style.OnLeftButtonDown()

    def project(self, pt):
        r = self.renderer
        r.SetWorldPoint(*pt, 1.)
        r.WorldToDisplay()
        return r.GetDisplayPoint()

    def center_hit(self, pos, nearest):
        """A click near a visible opening can select even an exactly axial bore."""
        hits = []
        for face in self.faces.values():
            if (face["kind"] != "cylinder" or face["arc"] < 359.99 or not face["inner"]):
                continue
            for sign in (-1, 1):
                pivot = [p + u*sign*face["length"]*.5 for p,u in zip(face["center"],face["axis"])]
                x,y,z = self.project(pivot)
                delta = math.dist(pos, (x,y))
                if (delta < 11*self.scale and 0 <= z <= 1 and z <= nearest+1.e-5):
                    hits.append((round(delta, 1), z, face["id"]))
        return min(hits)[2] if hits else None

    def up(self, caller, _):
        pos = self.interactor.GetEventPosition()
        self.style.OnLeftButtonUp()
        if self.press is None or math.dist(pos, self.press) > 4*self.scale:
            return
        self.press = None
        index, depth = 0, 1.
        if self.picker.Pick(*pos, 0, self.renderer):
            actor = self.picker.GetActor()
            cell = self.picker.GetCellId()
            if actor and cell >= 0:
                index = int(self.indices[actor.GetAddressAsString("vtkActor")][cell])
                depth = self.project(self.picker.GetPickPosition())[2]
        if self.cylinders and (not index or self.faces[index]["kind"] != "cylinder"):
            index = self.center_hit(pos, depth) or index
        send(picked=index)

    def tick(self, *_):
        if not select.select([sys.stdin], [], [], 0)[0]:
            return
        data = os.read(sys.stdin.fileno(), 65536)
        if not data:
            self.interactor.TerminateApp()
            return
        self.pending += data
        while b"\n" in self.pending:
            command, self.pending = self.pending.split(b"\n", 1)
            action, *args = json.loads(command)
            if action == "quit":
                self.interactor.TerminateApp()
                return
            if action == "size":
                self.win.SetSize(*args)
            elif action == "choose":
                self.choose(*args)
            elif action == "view":
                self.orient(*args)
        self.win.Render()

    def run(self):
        self.interactor.Start()
        self.win.Finalize()


if __name__ == "__main__":
    try:
        parent, w, h, scale, mesh, directory = sys.argv[1:]
        FacePicker(int(parent), int(w), int(h), float(scale), Path(mesh), Path(directory)).run()
    except Exception:
        send(error="选面视图无法显示，仍可用上方面列表选择。")
