"""快速装配的本机索引。只读取 sw_mesh 写入的内部 GLB，不打开外部 URI。"""

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import struct


MB = 1024*1024


def text_field(value):
    # No line breaks or formula-leading text in spreadsheet exports.
    value=" ".join(str(value).split())
    return "'"+value if value.startswith(("=","+","-","@")) else value


def bounds(nodes):
    b=[n.bounds for n in nodes]
    if not b:
        raise ValueError("没有可显示的几何。")
    return tuple(f(a[i] for a in b) for i,f in enumerate((min,max,min,max,min,max)))


def middle(box):
    return tuple((lo+hi)/2 for lo,hi in zip(box[::2],box[1::2]))


def dimensions(box):
    return tuple(round((hi-lo)*1000,4) for lo,hi in zip(box[::2],box[1::2]))


def transformed_bounds(lo, hi, matrix):
    # The node matrix maps local glTF coordinates into assembly space (metres).
    limits=[]
    for i in range(3):
        a=b=matrix[12+i]
        for j in range(3):
            v=matrix[4*j+i]
            a+=min(lo[j]*v,hi[j]*v)
            b+=max(lo[j]*v,hi[j]*v)
        limits.extend((a,b))
    return tuple(limits)


def delta(box, whole, distance):
    return tuple(distance*(a-b) for a,b in zip(middle(box),middle(whole)))


@dataclass(frozen=True)
class Node:
    key: int
    path: tuple
    files: tuple
    config: str
    hidden: bool
    mesh: int
    bounds: tuple
    excluded: bool = False
    virtual: bool = False
    reference: str = ""
    partial: bool = False
    recovered: str = ""

    @property
    def name(self):
        return self.files[-1] or self.path[-1]

    @property
    def available(self):
        return self.mesh>=0


def file_index(source):
    """Resolve by unambiguous basename from regular files in the actual assembly directory."""
    root=source.resolve().parent
    if root in (Path.home(),Path("/")):
        return {}
    entries={}
    visited=0
    for folder,dirs,files in os.walk(root):
        dirs[:]=sorted(d for d in dirs if not d.startswith(".") and not (Path(folder)/d).is_symlink())
        visited+=1+len(files)
        if visited>50000:
            return {}
        for name in files:
            key=name.casefold()
            if name.startswith((".","~$")) or not key.endswith((".sldprt",".sldasm")):
                continue
            path=Path(folder)/name
            if path.is_symlink() or not path.is_file():
                continue
            entries[key]=path if key not in entries else None
            if len(entries)>3000:
                return {}
    return entries


class Index:
    def __init__(self, glb):
        try:
            self._load(glb)
        except (struct.error,IndexError,KeyError,TypeError,AttributeError,OverflowError,RecursionError) as exc:
            raise ValueError("装配索引不完整，请重新读取原文件。") from exc

    def _load(self,glb):
        if glb.is_symlink() or not glb.is_file():
            raise ValueError("请选择本机生成的三维视图。")
        self.file=glb
        size=glb.stat().st_size
        with glb.open("rb") as source:
            magic,version,length,n,kind=struct.unpack("<4sIII4s",source.read(20))
            if ((magic,version,length,kind)!=(b"glTF",2,size,b"JSON") or n>24*MB
                    or size>365*MB or n%4):
                raise ValueError("不是可用的内部视图。")
            self.doc=g=json.loads(source.read(n))
            self.length,block=struct.unpack("<I4s",source.read(8))
            self.offset=source.tell()
        if (g["asset"].get("generator")!="Forma + F3D" or block!=b"BIN\0"
                or self.length+self.offset!=size or len(g["nodes"])>100000
                or len(g["buffers"])!=1 or "uri" in g["buffers"][0]
                or g["buffers"][0]["byteLength"]!=self.length or g["asset"]["version"]!="2.0"
                or len(g["nodes"])+len(g.get("extras",{}).get("unavailable",[]))>100000):
            raise ValueError("需要本机生成的装配视图。")
        self.nodes={}
        self.branches=defaultdict(list)
        self.paths={}
        self.part_files=defaultdict(list)
        self.branch_file={}
        self.drawable=set()
        self.unavailable=set()
        self.partial=set()
        self.recovered=set()
        self.stored=set()
        self.names={}
        self.primitives={}
        for i,mesh in enumerate(g["meshes"]):
            primitive=mesh["primitives"][0]
            a=primitive["attributes"]
            p,n,f,m=a["POSITION"],a["NORMAL"],primitive["indices"],primitive["material"]
            if (not all(type(j) is int and j>=0 for j in (p,n,f,m)) or m>=len(g["materials"])
                    or g["accessors"][p]["count"]!=g["accessors"][n]["count"]
                    or g["accessors"][f]["count"]%3 or len(mesh["primitives"])!=1):
                raise ValueError("三角面或材质索引无效。")
            for j,kind in ((p,"VEC3"),(n,"VEC3"),(f,"SCALAR")):
                if g["accessors"][j]["type"]!=kind:
                    raise ValueError("显示缓冲区类型不一致。")
                self.span(j)
            self.primitives[i]=(p,n,f,m)
        for k,node in enumerate(g["nodes"]):
            m=node["mesh"]
            attrs=g["accessors"][self.primitives[m][0]]
            matrix=node["matrix"]
            if (len(matrix)!=16 or not all(math.isfinite(n) for n in matrix)
                    or len(attrs["min"])!=3 or len(attrs["max"])!=3
                    or not all(math.isfinite(x) and math.isfinite(y) and x<=y
                               for x,y in zip(attrs["min"],attrs["max"]))):
                raise ValueError("三维位置无效。")
            box=transformed_bounds(attrs["min"],attrs["max"],matrix)
            self._record(k,node["extras"],m,box)
        for entry in g.get("extras",{}).get("unavailable",[]):
            self._record(len(self.nodes),entry,-1,())
        self.bounds=bounds(self.nodes[k] for k in self.drawable)

    def _record(self,k,entry,mesh,box):
        path=tuple(entry["path"])
        files=tuple(entry["files"])
        if (not path or len(path)>50 or len(path)!=len(files) or path in self.paths
                or not all(isinstance(name,str) and len(name)<2048 for name in (*path,*files))):
            raise ValueError("装配树中有不可靠的实例名。")
        item=Node(k,path,files,str(entry.get("config","")),bool(entry.get("hidden")),mesh,box,
                  bool(entry.get("excluded")),bool(entry.get("virtual")),str(entry.get("reference","")),
                  bool(entry.get("partial")),str(entry.get("recovered") or ""))
        self.nodes[k]=item
        self.paths[path]=k
        self.part_files[item.name.casefold()].append(k)
        self.names[k]=" ".join((*path,*files,item.config,item.reference)).casefold()
        if item.available:
            if item.partial:
                self.partial.add(k)
            if item.recovered:
                self.recovered.add(k)
            self.drawable.add(k)
            if not item.hidden:
                self.stored.add(k)
        else:
            self.unavailable.add(k)
        for i in range(1,len(path)):
            prefix=path[:i]
            self.branches[prefix].append(k)
            self.branch_file[prefix]=files[i-1]

    def find(self, query, subset=None):
        words=query.casefold().split()
        return {k for k in (self.nodes if subset is None else subset) if all(word in self.names[k] for word in words)}

    def original(self,key,entries,root):
        if isinstance(key,int) and self.nodes[key].virtual:
            return None
        name=self.nodes[key].name if isinstance(key,int) else self.branch_file[key]
        if not name or "\\" in name or "/" in name or name.startswith(("~$",".")):
            return None
        path=entries.get(name.casefold())
        if (path is None or path.is_symlink() or not path.is_file()
                or not path.resolve().is_relative_to(root.resolve())):
            return None
        return path

    def span(self,accessor):
        entry=self.doc["accessors"][accessor]
        if type(entry["bufferView"]) is not int or entry["bufferView"]<0 or entry.get("sparse"):
            raise ValueError("不支持的显示缓冲区。")
        view=self.doc["bufferViews"][entry["bufferView"]]
        if (view["buffer"]!=0 or view.get("byteStride") or entry.get("byteOffset",0)
                or (entry["type"],entry["componentType"]) not in (("SCALAR",5125),("VEC3",5126))):
            raise ValueError("不支持的显示缓冲区。")
        count=entry["count"]
        n=view["byteLength"]
        offset=view["byteOffset"]
        if not (all(type(v) is int for v in (offset,n,count)) and offset%4==0 and 0<=offset<self.length and offset+n<=self.length and 0<count<=25_000_000*3
                and count*(4 if entry["type"]=="SCALAR" else 12)==n):
            raise ValueError("显示缓冲区大小不匹配。")
        return self.offset+offset,n

    def gap_input(self,keys):
        if len(keys)!=2 or len(set(keys))!=2 or not set(keys).issubset(self.drawable):
            raise ValueError("请选中两件带网格的零件。")
        data=[]
        for k in keys:
            item=self.doc["nodes"][k]
            xyz,_,faces,_=self.primitives[item["mesh"]]
            data.append(dict(points=self.span(xyz),faces=self.span(faces),matrix=item["matrix"]))
        return data

    def write_bom(self,target,visible):
        groups=Counter()
        actual=Counter()
        unavailable=Counter()
        partial,recovered=Counter(),Counter()
        for k,n in self.nodes.items():
            key=n.name,n.config
            groups[key]+=1
            actual[key]+=int(k in visible)
            unavailable[key]+=int(not n.available)
            partial[key]+=int(n.partial)
            recovered[key]+=int(bool(n.recovered))
        with target.open("x",encoding="utf-8-sig",newline="") as stream:
            out=csv.writer(stream)
            out.writerow(["序号","文件","配置","实例数","当前显示","无显示网格","网格不全","补显实例"])
            for i,(key,number) in enumerate(sorted(groups.items()),1):
                out.writerow([i,text_field(key[0]),text_field(key[1]),number,actual[key],unavailable[key],partial[key],recovered[key]])
        return len(groups)

    def subset(self, ids, target, *, keep_tree=False, include_missing=True):
        """Keep names only for internal view switching. Exports omit all assembly metadata."""
        ids=sorted(set(ids))
        if not ids or set(ids)-self.drawable:
            raise ValueError("请选择有网格的零件。")
        doc=self.doc
        scene={"asset":{"version":"2.0","generator":"Forma + F3D"},"scene":0,
               "scenes":[{"nodes":list(range(len(ids)))}],"nodes":[],"meshes":[],
               "materials":[],"accessors":[],"bufferViews":[],"buffers":[{}]}
        buffer_ranges=[]
        mapped={}
        materials={}
        meshes={}
        size=0

        def field(a):
            nonlocal size
            if a in mapped:
                return mapped[a]
            start,length=self.span(a)
            access=doc["accessors"][a]
            view=doc["bufferViews"][access["bufferView"]]
            mapped[a]=len(scene["accessors"])
            buffer_ranges.append((start,length))
            scene["bufferViews"].append(dict(view,byteOffset=size))
            scene["accessors"].append(dict(access,bufferView=mapped[a]))
            size+=length
            return mapped[a]

        for key in ids:
            mesh=self.nodes[key].mesh
            if mesh not in meshes:
                p,n,i,material=self.primitives[mesh]
                if material not in materials:
                    materials[material]=len(scene["materials"])
                    scene["materials"].append(doc["materials"][material])
                primitive={"attributes":{"POSITION":field(p),"NORMAL":field(n)},"indices":field(i),
                           "material":materials[material]}
                meshes[mesh]=len(scene["meshes"])
                scene["meshes"].append({"primitives":[primitive]})
            node={"mesh":meshes[mesh],"matrix":doc["nodes"][key]["matrix"]}
            if keep_tree:
                node["extras"]=doc["nodes"][key]["extras"]
            scene["nodes"].append(node)
        if keep_tree and include_missing:
            lost=[n for n in doc.get("extras",{}).get("unavailable",[]) if not n.get("hidden")]
            if lost:
                scene["extras"]={"unavailable":lost}
        scene["buffers"][0]["byteLength"]=size
        raw=json.dumps(scene,separators=(",",":"),allow_nan=False).encode()
        raw+=b" "*(-len(raw)%4)
        with self.file.open("rb") as src,target.open("xb") as out:
            out.write(struct.pack("<4sIII4s",b"glTF",2,28+len(raw)+size,len(raw),b"JSON"))
            out.write(raw)
            out.write(struct.pack("<I4s",size,b"BIN\0"))
            for pos,n in buffer_ranges:
                src.seek(pos)
                while n:
                    data=src.read(min(n,MB))
                    if not data:
                        raise ValueError("原装配数据读取中断。")
                    out.write(data)
                    n-=len(data)

