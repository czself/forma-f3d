"""3MF 核心网格只读预览。只读取压缩包内的模型，不解压外部资源。"""

import json
import os
from pathlib import Path
import resource
import sys
import zipfile

os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
import numpy as np
from defusedxml import ElementTree as xml


CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
UNITS = {"micron":.001, "millimeter":1., "centimeter":10., "meter":1000., "inch":25.4, "foot":304.8}
MAX_FACES = 2_000_000
STL = np.dtype([("normal","<f4",3),("points","<f4",(3,3)),("attr","<u2")])


def transform(item):
    if any(name.endswith("}path") or name=="path" for name in item.attrib):
        raise ValueError("3MF 使用了外部组件，请将装配合并到同一个模型后再打开。")
    value=item.get("transform")
    result=np.eye(4)
    if value is not None:
        result[:,:3]=np.array(value.split(),dtype=float).reshape(4,3)
        if not np.isfinite(result).all() or abs(np.linalg.det(result[:3,:3]))<1e-15:
            raise ValueError("3MF 含无效的位置变换。")
    return result


def mesh_arrays(mesh):
    vertices=mesh.find(CORE+"vertices")
    faces=mesh.find(CORE+"triangles")
    if vertices is None or faces is None or not 3<=len(vertices)<=MAX_FACES or not 1<=len(faces)<=MAX_FACES:
        raise ValueError("3MF 的网格为空或过大。")
    points=np.fromiter((v.attrib[k] for v in vertices for k in ("x","y","z")),
                       dtype=float,count=3*len(vertices)).reshape(-1,3)
    triangles=np.fromiter((int(f.attrib[k]) for f in faces for k in ("v1","v2","v3")),
                          dtype=np.int64,count=3*len(faces)).reshape(-1,3)
    if triangles.min()<0 or triangles.max()>=len(points) or not np.isfinite(points).all():
        raise ValueError("3MF 的顶点坐标或三角面编号有误。")
    return points,triangles


def read_model(source):
    if source.stat().st_size>128*1024*1024:
        raise ValueError("3MF 文件过大，请先简化网格。")
    with zipfile.ZipFile(source) as archive:
        models=[p for p in archive.infolist() if p.filename.lower().endswith(".model")]
        if len(models)!=1 or not models[0].filename.lower().startswith("3d/"):
            raise ValueError("仅支持一个 3D 目录内主模型的 3MF。多文件装配请先导出 STL。")
        info=models[0]
        if (info.file_size>96*1024*1024 or info.flag_bits&1 or
                info.compress_type not in (zipfile.ZIP_DEFLATED,zipfile.ZIP_STORED)):
            raise ValueError("3MF 模型过大、加密或压缩格式不支持。")
        with archive.open(info) as stream:
            root=xml.parse(stream,forbid_dtd=True,forbid_entities=True,forbid_external=True).getroot()
    resources=root.find(CORE+"resources")
    build=root.find(CORE+"build")
    unit=root.get("unit","millimeter")
    if root.tag!=CORE+"model" or unit not in UNITS or resources is None or build is None:
        raise ValueError("缺少可显示的 3MF 核心模型，或文件单位无法识别。")
    objects={}
    for obj in resources.findall(CORE+"object"):
        key=obj.attrib["id"]
        if key in objects:
            raise ValueError("3MF 包含重复的对象编号。")
        objects[key]=obj
    return objects,build,UNITS[unit]


def convert(source, target):
    objects,build,unit=read_model(source)
    instances=[]
    meshes={}
    count=0
    visits=0

    def visit(item, parent, chain):
        nonlocal count,visits
        visits+=1
        key=item.attrib["objectid"]
        if key in chain or key not in objects or len(chain)>48 or visits>20000:
            raise ValueError("3MF 组件引用缺失、循环或过多。")
        matrix=transform(item) @ parent
        obj=objects[key]
        mesh=obj.find(CORE+"mesh")
        group=obj.find(CORE+"components")
        if mesh is not None:
            if key not in meshes:
                meshes[key]=mesh_arrays(mesh)
            count+=len(meshes[key][1])
            if count>MAX_FACES:
                raise ValueError("展开后超过 200 万个三角面，请简化网格再打开。")
            instances.append((key,matrix))
        elif group is not None and len(group):
            for child in group.findall(CORE+"component"):
                visit(child,matrix,chain|{key})
        else:
            raise ValueError("存在无法读取的 3MF 组件，请先导出 STL。")

    for item in build.findall(CORE+"item"):
        visit(item,np.eye(4),set())
    if not instances:
        raise ValueError("3MF 文件中没有可打印的三角网格。")
    low=np.full(3,np.inf)
    high=-low
    with target.open("xb") as out:
        out.write(b"Forma F3D preview in mm".ljust(80,b"\0")+count.to_bytes(4,"little"))
        for key,matrix in instances:
            points,faces=meshes[key]
            linear=matrix[:3,:3]
            coords=(points @ linear+matrix[3,:3])*unit
            if not np.isfinite(coords).all() or np.max(np.abs(coords))>1e10:
                raise ValueError("3MF 展开后的坐标超出可显示范围。")
            if np.linalg.det(linear)<0:
                faces=faces[:,::-1]
            for start in range(0,len(faces),50000):
                tri=coords[faces[start:start+50000]]
                low=np.minimum(low,tri.min(axis=(0,1)))
                high=np.maximum(high,tri.max(axis=(0,1)))
                data=np.zeros(len(tri),dtype=STL)
                data["points"]=tri
                normals=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
                length=np.linalg.norm(normals,axis=1,keepdims=True)
                data["normal"]=normals/np.where(length>0,length,1.)
                out.write(data.tobytes())
    return {"size":(high-low).round(6).tolist(),"count":count,"parts":len(instances)}


if __name__=="__main__":
    source,target=map(Path,sys.argv[1:])
    try:
        # Parsing and conversion run in a separate, time-limited worker.
        limit=1536*1024*1024
        hard=resource.getrlimit(resource.RLIMIT_AS)[1]
        resource.setrlimit(resource.RLIMIT_AS,(limit if hard<0 else min(hard,limit),hard))
        result=convert(source,target)
        print(json.dumps(result,allow_nan=False))
    except MemoryError:
        sys.exit("3MF 展开后占用内存过多，请简化模型。")
    except ValueError as error:
        sys.exit(str(error) if str(error).startswith(("3MF","存在","展开","仅支持","缺少")) else "3MF 格式或数值无效。")
    except Exception:
        sys.exit("无法读取 3MF，请检查模型内容或另存为 STL。")
