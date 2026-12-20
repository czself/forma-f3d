"""Private STEP display. All geometry is built in the same order as the B-Rep inspector."""
from pathlib import Path
import json
import struct
import subprocess
import sys

from mesh_view import AssemblyView, send
from sw_mesh import Scene, np


def build_step_scene(step, folder):
    raw = folder/"pick.dat"
    manifest = json.loads((folder/"bodies.json").read_text())
    process = subprocess.run([Path(__file__).resolve().with_name("step-tool"),
                              "pick-mesh",step,raw],capture_output=True,timeout=80)
    if process.returncode:
        raise ValueError("STEP 点选视图生成失败。")
    preview = Scene()
    entries = []
    with raw.open("rb") as stream:
        magic, count = struct.unpack("<4sI",stream.read(8))
        if magic!=b"FFP1" or count!=len(manifest) or count>2000:
            raise ValueError("点选和原件数量不一致。")
        for i, info in enumerate(manifest,1):
            nv, nf = struct.unpack("<II",stream.read(8))
            if not (1<=nv<=12_000_000 and 1<=nf<=23_000_000):
                raise ValueError("点选网格超过上限。")
            points = np.fromfile(stream,dtype="<f4",count=3*nv).reshape(nv,3)
            normals = np.fromfile(stream,dtype="<f4",count=3*nv).reshape(nv,3)
            indices = np.fromfile(stream,dtype="<u4",count=3*nf).reshape(nf,3)
            # Compare each mesh with the bounds of the exact body. Mesh extrema can
            # be slightly inside an analytic cylinder or sphere after tessellation.
            tol = .18 + 2.e-6*max(abs(v) for v in info["min"]+info["max"])
            if (np.abs(points.min(axis=0)-info["min"]).max()>tol or
                    np.abs(points.max(axis=0)-info["max"]).max()>tol):
                raise ValueError("点选与实体外形不一致。")
            preview.add((points,normals,indices),[np.eye(4)])
            color = info.get("color")
            if color:
                style = preview.g["materials"]
                preview.g["meshes"][-1]["primitives"][0]["material"] = len(style)
                style.append({"doubleSided":True,"pbrMetallicRoughness":{"baseColorFactor":color}})
            entries.append({"files":[""],"path":[f"实体 {i}"]})
        if stream.read(1):
            raise ValueError("预览尺寸不符。")
    raw.unlink()
    preview.identify(entries)
    target = folder/"pick.glb"
    preview.save(target)
    return target


class StepView(AssemblyView):
    def motion(self,ids,transform,highlight,fit):
        moving=set(ids)
        changed=moving|getattr(self,"moving",set())|set(getattr(self,"highlighted",[]))
        self.highlighted=highlight
        self.moving=moving
        for k in changed:
            matrix=self.actors[k].GetUserMatrix()
            # STEP scene vertices already include original occurrence positions.
            # Only the translation column changes units from mm to metres.
            original=self.index.doc["nodes"][k]["matrix"]
            for row in range(3):
                for col in range(4):
                    value=original[4*col+row]
                    if k in moving:
                        value=transform[row][col]*(.001 if col==3 else 1.)
                    matrix.SetElement(row,col,value)
            self.paint(k)
        if highlight:
            for k in highlight:
                self.actors[k].GetProperty().SetColor(.94,.24,.08)
        if fit:
            self.fit()
        self.renderer.ResetCameraClippingRange()

    def orient(self,name):
        positions = {"front":(0,-1,0),"back":(0,1,0),"right":(1,0,0),"left":(-1,0,0),
                     "top":(0,0,1),"bottom":(0,0,-1),"iso":(.72,-1,.76)}
        cam = self.renderer.GetActiveCamera()
        if name=="ortho":
            cam.SetParallelProjection(not cam.GetParallelProjection())
        elif name in positions:
            cam.SetPosition(*positions[name])
            cam.SetFocalPoint(0,0,0)
            cam.SetViewUp(*((0,1,0) if name=="top" else (0,-1,0) if name=="bottom" else (0,0,1)))
            cam.OrthogonalizeViewUp()
            cam.ParallelProjectionOn()
        self.fit()
        self.window.Render()


if __name__=="__main__":
    try:
        parent,w,h,scale,step,scratch = sys.argv[1:]
        saved=Path(scratch)/"pick.glb"
        scene = saved if Path(step)==saved and saved.is_file() else build_step_scene(Path(step),Path(scratch))
        StepView(int(parent),int(w),int(h),float(scale),scene,Path(scratch)).run()
    except Exception:
        send(error="无法建立点选视图，可继续通过列表操作。")
        raise
