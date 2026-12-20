"""只读显示 SolidWorks 保存的三角网格，独立于实体转换。"""

from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import struct
import sys
import tempfile
from xml.etree import ElementTree as ET

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from sw_sources import MAX_SOURCE, sources, signature

os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
import numpy as np

LIB = Path.home()/".local/share/forma-f3d/saved-mesh/0.3.3"
NS = "{http://www.solidworks.com/sw2003/schema}"
MB = 1024 * 1024
MAX_MODEL = 340 * MB


def progress(text):
    print(text, file=sys.stderr, flush=True)


def library():
    sys.path.insert(0, str(LIB))
    import sldkit
    return sldkit


def read_tree(kit, src):
    inv = kit.inspect_file(src).inventory
    if not inv:
        raise ValueError("没有装配索引。")
    entry = next((e for e in inv.entries if e.path and e.path.endswith("/COMPINSTANCETREE")), None)
    if not entry or (entry.decoded_size or 0) > 32 * MB:
        raise ValueError("未找到可用的装配树。")
    raw = kit.extract_file(src,entry.id).data
    if len(raw) > 32 * MB or b"<!DOCTYPE" in raw.upper() or b"\0" in raw:
        raise ValueError("不能读取这份装配树。")
    return ET.fromstring(raw)


def configuration_node(root, name=None):
    configs = list(root.iter(NS+"swConfiguration"))
    if not configs:
        raise ValueError("装配缺少保存配置。")
    if name is None:
        return next((c for c in configs if c.get("swMostRecentConfiguration")=="YES"),configs[0])
    matches = [c for c in configs if c.get("swName")==name]
    if len(matches)!=1 or not name or len(name)>256:
        raise ValueError("装配配置不存在或重名。")
    if matches[0].get("swConfigurationNeedsUpdate")=="YES":
        raise ValueError("此配置标记为需要重建，请先在原软件中更新并保存。")
    return matches[0]


def model_box(model):
    """Return part-local XYZ bounds in mm, independent of the occurrence transform."""
    try:
        values = tuple(float(x)*1000 for x in model.get("swBoundingBox","").split())
        if (len(values)==6 and all(abs(v)<1e8 for v in values)
                and all(values[i] < values[i+3] for i in range(3))):
            return values
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def placements(root, overrides=None, labels=None, configuration=None, details=None):
    """Resolve instance transforms in one explicit or most recently saved configuration."""
    models = {node.get("id"):node for node in root.iter(NS+"swModel")}
    files = {node.get("id"):node for node in root.iter(NS+"swFile")}
    active = configuration_node(root, configuration)
    found = {}
    skipped = 0
    visited = properties = 0
    hidden = set()

    def visit(ref_id, path, parent, parents, chain, inherited=False, excluded=False, virtual=False):
        nonlocal skipped,visited,properties
        if ref_id in chain or len(chain)>48 or ref_id not in models:
            raise ValueError("装配树存在无效的层级引用。")
        if overrides is not None:
            # Parent assembly overrides take precedence over a subassembly's own style.
            for prop in models[ref_id].iterfind(NS+"swPropertyList/"+NS+"swProperty"):
                properties+=1
                if properties>250000:
                    raise ValueError('装配属性太多，无法读取。')
                color=assembly_color(prop)
                if color and prop.get("swReference"):
                    overrides.setdefault(path+occurrence_path(prop.get("swReference")),color)
        for ref in models[ref_id].findall(NS+"swReference"):
            visited += 1
            if visited > 100000:
                raise ValueError("装配树过大。")
            if ref.get("swSuppressed")=="YES":
                skipped += 1
                continue
            is_hidden = inherited or ref.get("swHidden")=="YES"
            no_bom = excluded or ref.get("swExcludeFromBOM")=="YES"
            is_virtual = virtual or ref.get("swIsVirtualComponent")=="YES"
            key = ref.get("swModelRef")
            if key not in models or models[key].get('swFileRef') not in files:
                raise ValueError('装配里有无法定位的组件。')
            model = models[key]
            file = files[model.get("swFileRef")]
            name = ref.get("swName") or ref.get("swComponentName") or ""
            number = ref.get("swReferenceNumber") or ""
            instance = path + ((name+"-"+number).casefold(),)
            if labels is not None:
                labels[instance]=name+"-"+number
            if details is not None:
                details[instance] = dict(box=model_box(model), excluded=no_bom,
                                         virtual=is_virtual, reference=ref.get("swComponentReference",""))
            frame = np.array(ref.get("swTransform","").split(),dtype=float).reshape(4,4)
            # SW uses row vectors. glTF serializes the transposed matrix column first.
            frame = frame @ parent
            if (not np.isfinite(frame).all() or abs(np.linalg.det(frame[:3,:3]))<1e-12 or
                    not np.allclose(frame[:,3],[0,0,0,1],atol=1e-7)):
                raise ValueError("装配里有无效的组件位置。")
            filename = PureWindowsPath(file.get("swPath","")).name.casefold()
            if file.get("swDocType")=="ASSEMBLY":
                visit(key,instance,frame,parents+(filename,),chain|{ref_id},is_hidden,no_bom,is_virtual)
            else:
                if instance in found:
                    raise ValueError("出现同名装配实例，无法可靠定位。")
                if is_hidden:
                    hidden.add(instance)
                found[instance] = (frame,filename,parents,ref.get("swConfigurationName") or model.get("swConfigurationName",""))
    visit(active.get("swModelRef"),(),np.eye(4),(),set())
    return found,hidden,skipped


def repeated_positions(items):
    """Flag repeated placements of the same part and configuration. Never drop instances."""
    occurrences=defaultdict(list)
    for path,(matrix,name,_,config) in items.items():
        if name:
            key=(name,config.casefold(),tuple(round(float(v),9) for v in matrix.flat))
            occurrences[key].append(path)
    return [group for group in occurrences.values() if len(group)>1]


def occurrence_path(path):
    return tuple(segment.split("@",1)[0].casefold() for segment in path.split("/"))


class Display:
    def __init__(self, result):
        self.result = result
        mesh = result.mesh
        if not mesh or mesh.length_unit != "millimeter" or not mesh.triangle_count:
            raise ValueError("没有可读取的三维显示网格。")
        self.instances = mesh.instances
        self.xyz = np.frombuffer(result.positions,dtype="<f4").reshape(-1,3)
        self.normals = np.frombuffer(result.normals,dtype="<f4").reshape(-1,3)
        self.tris = np.frombuffer(result.indices,dtype="<u4").reshape(-1,3)
        if len(self.xyz)!=len(self.normals) or self.xyz.nbytes*2+self.tris.nbytes>MAX_MODEL:
            raise ValueError("保存的网格过大或缺少法向数据。")
        self.owners = {}
        self.ranges = {}
        for inst in self.instances:
            if inst.tables_from is None:
                continue
            key = occurrence_path(inst.path)
            if self.owners.setdefault(key,inst.tables_from)!=inst.tables_from:
                raise ValueError("同一实例出现不同的网格。")
        for table in mesh.parts:
            k = table.instance_index
            spans = self.ranges.setdefault(k,[table.vertex_start,0,table.triangle_start,0])
            if table.vertex_start != spans[0]+spans[1] or table.triangle_start != spans[2]+spans[3]:
                raise ValueError("显示数据不连续。")
            spans[1] += table.vertex_count
            spans[3] += table.triangle_count

    def complete(self, k):
        inst = self.instances[k]
        return inst.declared_face_count is None or inst.face_count==inst.declared_face_count

    def arrays(self, k):
        if k is None and self.instances:
            raise ValueError("需要按装配位置显示网格。")
        start,n,first,count = self.ranges.get(k,(0,len(self.xyz),0,len(self.tris)))
        if start+n>len(self.xyz) or first+count>len(self.tris) or not n or not count:
            raise ValueError("显示数据不完整。")
        return (self.xyz[start:start+n], self.normals[start:start+n],
                self.tris[first:first+count]-np.uint32(start))


def assembly_color(prop):
    """Optional per-occurrence COLORREF and transparency in COMPINSTANCETREE."""
    fields=(prop.get("swColor") or "").split()
    if len(fields)!=9:
        return None
    try:
        value=int(fields[0])
        transparency=float(fields[7])
        if 0<=value<=0xFFFFFF and 0<=transparency<1:
            return (*value.to_bytes(3,"little"),1.-transparency)
    except (ValueError,OverflowError):
        pass
    return None


def visual_color(data):
    """Recognize just the whole-document color record. Never execute or load its texture paths."""
    tag=b"moVisualProperties_c"
    pos=data.find(tag)
    if pos<0 or data.count(tag)!=1:
        return None
    pos+=len(tag)
    if (pos<203 or pos+20>len(data) or
            data[pos-203:pos-189]!=b"moCompHolder_c" or data[pos-183:pos-166]!=b"moUnitComponent_c" or
            data[pos-65:pos-30]!=b"visStateVisualPropertiesAttribute_c" or
            data[pos-26:pos-20]!=b"\xff\xff\x01\x00\x14\x00" or data[pos+3:pos+8]!=b"\0"*5 or
            data[pos+8:pos+12] not in (b"\xc0\xc0\xc0\0",b"\0"*4)):
        return None
    offset=pos+12
    for _ in range(2):
        if offset+4>len(data) or data[offset:offset+3]!=b"\xff\xfe\xff" or data[offset+3]>=254:
            return None
        offset+=4+2*data[offset+3]
    if offset+48>len(data):
        return None
    optical=struct.unpack_from("<6d",data,offset)
    if not all(0<=n<=1 for n in optical) or optical[4]==1:
        return None
    return (*data[pos:pos+3],1.-optical[4])


def part_color(kit, path):
    try:
        inv=kit.inspect_file(path).inventory
        if not inv:
            return None
        entries=[e for e in inv.entries if e.path and e.path.endswith("/VisualStates")]
        if len(entries)!=1 or not 0<(entries[0].decoded_size or 0)<=5*MB:
            return None
        return visual_color(kit.extract_file(path,entries[0].id).data)
    except (AttributeError,IndexError,ValueError,KeyError,OSError,RuntimeError,TypeError,struct.error):
        return None


def read_colors(kit, files, items, overrides):
    """Use a common part base color only as fallback for a missing assembly override."""
    result={}
    seen={}
    budget=400*MB
    for path,(_,name,_,_) in items.items():
        if path in overrides:
            result[path]=overrides[path]
            continue
        f=files.get(name)
        if f is None or f.suffix.lower()!=".sldprt":
            continue
        if f not in seen:
            if len(seen)>=512 or f.is_symlink() or not f.is_file():
                continue
            size=f.stat().st_size
            if size>budget:
                continue
            budget-=size
            seen[f]=part_color(kit,f)
        if seen[f]:
            result[path]=seen[f]
    return result


def linear_channel(value):
    # glTF baseColorFactor expects linear-light values.
    u=value/255
    return round(u/12.92 if u<=.04045 else ((u+.055)/1.055)**2.4,7)



class Scene:
    def __init__(self):
        self.data = bytearray()
        self.faces = self.colored = self.groups = 0
        self.materials = {}
        # Neutral display swatches, never represented as the source part material.
        colors = ((.35,.41,.49),(.24,.29,.37),(.42,.46,.52),(.19,.25,.33),
                  (.28,.34,.41),(.48,.51,.56),(.33,.37,.45))
        self.neutral_count=len(colors)
        materials = [{"doubleSided":True,"pbrMetallicRoughness":{
            "baseColorFactor":[*rgb,1.],"metallicFactor":.22,"roughnessFactor":.44}} for rgb in colors]
        self.g = {"asset":{"version":"2.0","generator":"Forma + F3D"},"scene":0,"scenes":[{"nodes":[]}],
                  "nodes":[],"buffers":[{}],"bufferViews":[],"accessors":[],"meshes":[],"materials":materials}

    def field(self, value, index=False, limits=False):
        ar=np.ascontiguousarray(value,dtype="<u4" if index else "<f4")
        if len(self.data)+ar.nbytes>MAX_MODEL:
            raise ValueError("网格超过本机预览上限。")
        self.g["bufferViews"].append({"buffer":0,"byteOffset":len(self.data),"byteLength":ar.nbytes,
                                      "target":34963 if index else 34962})
        self.data.extend(memoryview(ar).cast("B"))
        attrs={"bufferView":len(self.g["bufferViews"])-1,"componentType":5125 if index else 5126,
               "count":ar.size if index else len(ar),"type":"SCALAR" if index else "VEC3"}
        if limits:
            attrs.update(min=ar.min(axis=0).tolist(),max=ar.max(axis=0).tolist())
        self.g["accessors"].append(attrs)
        return len(self.g["accessors"])-1

    def material(self, rgba):
        if rgba is None:
            return (self.groups-1)%self.neutral_count
        if rgba not in self.materials:
            if len(self.materials)>4096:
                return (self.groups-1)%self.neutral_count
            rgb=[linear_channel(v) for v in rgba[:3]]
            mat={"doubleSided":True,"pbrMetallicRoughness":{
                "baseColorFactor":[*rgb,rgba[3]],"metallicFactor":.15,"roughnessFactor":.52}}
            if rgba[3]<1:
                mat["alphaMode"]="BLEND"
            self.materials[rgba]=len(self.g["materials"])
            self.g["materials"].append(mat)
        self.colored+=1
        return self.materials[rgba]

    def add(self, arrays, matrices, colors=None):
        xyz,normals,triangles=arrays
        if (not len(xyz) or not len(triangles) or triangles.max()>=len(xyz) or triangles.min()<0 or
                normals.shape!=xyz.shape or xyz.ndim!=2 or xyz.shape[1]!=3 or triangles.size%3 or
                not np.isfinite(xyz).all() or not np.isfinite(normals).all()):
            raise ValueError("三角面或顶点数据无效。")
        self.faces+=len(triangles)*len(matrices)
        if self.faces>25_000_000:
            raise ValueError("装配显示网格超过 2500 万个三角面。")
        self.groups+=1
        primitive={"attributes":{"POSITION":self.field(xyz*.001,limits=True),"NORMAL":self.field(normals)},
                   "indices":self.field(triangles,index=True)}
        styles={}
        for i,m in enumerate(matrices):
            mat=self.material(colors[i] if colors else None)
            if mat not in styles:
                # Reuse all buffers when only an instance's display color differs.
                styles[mat]=len(self.g["meshes"])
                self.g["meshes"].append({"primitives":[dict(primitive,material=mat)]})
            self.g["scenes"][0]["nodes"].append(len(self.g["nodes"]))
            self.g["nodes"].append({"matrix":m.flatten().tolist(),"mesh":styles[mat]})

    def identify(self, records):
        if len(records)!=len(self.g["nodes"]):
            raise ValueError("装配清单和三维视图未能对应。")
        for node,record in zip(self.g["nodes"],records):
            node["extras"]=record

    def save(self, dest):
        if not self.faces:
            raise ValueError("装配中没有可显示的零件。")
        self.g["buffers"][0]["byteLength"]=len(self.data)
        meta=json.dumps(self.g,separators=(",",":"),allow_nan=False).encode()
        if len(meta)>24*MB:
            raise ValueError("装配清单过大。")
        meta+=b" "*(-len(meta)%4)
        with dest.open("xb") as f:
            f.write(struct.pack("<4sIII4s",b"glTF",2,28+len(meta)+len(self.data),len(meta),b"JSON"))
            f.write(meta)
            f.write(struct.pack("<I4s",len(self.data),b"BIN\0"))
            f.write(self.data)


def build(src, files, dest, include_hidden=True, configuration=None, *, fast=False):
    from sw_recover import Recovery, matches
    kit=library()
    progress("正在读取文件里保存的三维网格")
    scene=Scene()
    sub=part=solid=missing=skipped=gaps=hidden_missing=0
    hidden=set()
    selected=""
    repeats=0
    deferred=False
    alternate=False
    if src.suffix.lower()==".sldasm":
        progress("正在核对装配层级和每个部件的位置")
        root=read_tree(kit,src)
        active=configuration_node(root)
        choice=configuration_node(root,configuration)
        alternate=choice is not active
        selected=choice.get("swName","")[:256]
        overrides,labels,details={},{},{}
        items,hidden,skipped=placements(root,overrides,labels,configuration,details)
        records=[]
        repeats=len(repeated_positions(items))

        def entry(key,spec,recovered=None,partial=False):
            # Only store display names. Resolve actual sources separately in the original folder.
            chain=[labels[key[:i]] for i in range(1,len(key)+1)]
            names=[*spec[2],spec[1]]
            names=[files[name].name if files.get(name) else name for name in names]
            note=details[key]
            return {"path":chain,"files":names,"config":spec[3],"hidden":key in hidden,
                    "excluded":note["excluded"],"virtual":note["virtual"],
                    "reference":note["reference"][:255],"recovered":recovered,"partial":partial}

        progress("正在读取装配和零件的显示颜色")
        colors=read_colors(kit,files,items,overrides)
        try:
            display=Display(kit.decode_display_mesh_file(src))
        except (ValueError,RuntimeError,KeyError,IndexError,TypeError):
            display=None
        # Some older files store only flat tables. They cannot be assigned by order.
        # Reuse only an occurrence whose original file, configuration and bounds agree.
        saved=placements(root)[0] if alternate and display and display.instances else {}
        groups=defaultdict(list)
        for path,spec in items.items():
            if path in hidden and not include_hidden:
                continue
            k=display.owners.get(path) if display else None
            detail=details[path]
            if k is not None and k in display.ranges:
                if alternate and (path not in saved or saved[path][1:]!=spec[1:] or
                                  not matches(display.arrays(k),detail["box"])):
                    k=None
            else:
                k=None
            if k is not None and display.complete(k):
                group=(k,)
            else:
                group=(k,spec[1:],detail["box"],detail["virtual"])
            groups[group].append((path,spec))
        total=sum(len(v) for v in groups.values())
        progress(f"正在准备 {total} 个零件实例")
        recovery=Recovery(kit,files,Display,placements,read_tree,fast=fast)
        for i,(group,entries) in enumerate(groups.items()):
            k=group[0]
            arrays=display.arrays(k) if k is not None else None
            kind=None
            if len(group)>1:
                path,spec=entries[0]
                if i%10==0 or len(groups)<10:
                    progress(f"正在核对原零件和保存配置  {i+1}/{len(groups)}")
                known=display.instances[k] if k is not None else None
                fixed=recovery.lookup(path,spec,details[path],known)
                if fixed:
                    arrays,kind=fixed
                    sub+=len(entries)*int(kind=="subassembly")
                    part+=len(entries)*int(kind=="part")
                    solid+=len(entries)*int(kind=="solid")
                elif arrays is not None:
                    gaps+=len(entries)
            if arrays is not None:
                scene.add(arrays,[s[0] for _,s in entries],[colors.get(p) for p,_ in entries])
                records.extend(entry(p,s,kind,len(group)>1 and not kind) for p,s in entries)
            else:
                lost=scene.g.setdefault("extras",{}).setdefault("unavailable",[])
                for path,spec in entries:
                    missing+=1
                    hidden_missing+=int(path in hidden)
                    lost.append(entry(path,spec))
        deferred=recovery.deferred
        scene.identify(records)
    else:
        if configuration is not None:
            raise ValueError("单个零件只显示文件中保存的网格。")
        display=Display(kit.decode_display_mesh_file(src))
        scene.add(display.arrays(None),[np.eye(4)],[part_color(kit,src)])
        scene.identify([{"path":[src.stem],"files":[src.name]}])
        gaps=int(str(display.result.status)!="decoded")
    progress("正在生成可旋转的三维视图")
    scene.save(dest)
    count=len(scene.g["nodes"])
    notices=[]
    if deferred:
        notices.append("部分引用还未核对，点「补查引用」继续")
    if missing>hidden_missing:
        notices.append(f"{missing-hidden_missing} 个可见实例无可读网格")
    if hidden_missing:
        notices.append(f"{hidden_missing} 个隐藏实例无可读网格")
    if gaps:
        notices.append(f"{gaps} 处网格不完整")
    if sub or part or solid:
        notices.append("，".join(f"{label}补显 {n} 件" for label,n in
                      (("子装配",sub),("原零件",part),("实体",solid)) if n))
    if repeats:
        notices.append(f"原记录有 {repeats} 组同件同位姿，见设计树")
    if skipped:
        notices.append(f"已压缩 {skipped} 项")
    notices.append("文件底色，材质近似" if scene.colored==count else "部分底色可读" if scene.colored else "预览配色，仅供看图")
    return dict(type="mesh",complete=False,count=count,expected=count+missing,missing=missing,
                hiddenShown=include_hidden,hiddenCount=len(hidden),hiddenMissing=hidden_missing,
                skipped=skipped,groups=scene.groups,triangles=scene.faces,colored=scene.colored,
                subassembly=sub,part=part,solid=solid,gaps=gaps,notices=notices,
                configuration=selected,alternate=alternate,repeats=repeats,deferred=deferred)


def restore(cache, target, key):
    from compression import zstd
    if (not cache.is_file() or cache.is_symlink() or cache.stat().st_size>MAX_MODEL
            or target.exists() or target.is_symlink()):
        return None
    created=False
    try:
        with zstd.open(cache,"rb") as f:
            header=json.loads(f.readline(8192))
            if (header["key"]!=key or not isinstance(header["size"],int)
                    or not 28<header["size"]<=MAX_MODEL+24*MB or not isinstance(header["info"],dict)):
                return None
            info=header["info"]
            if info.get("type")!="mesh" or info.get("complete") is not False:
                return None
            fields=("count","expected","missing","gaps","triangles","hiddenCount","hiddenMissing")
            if (not all(isinstance(info.get(f),int) and info[f]>=0 for f in fields)
                    or info["count"]+info["missing"]!=info["expected"] or info["count"]<1
                    or not isinstance(info.get("notices"),list) or not all(isinstance(n,str) for n in info["notices"])):
                return None
            remaining=header["size"]
            digest=hashlib.sha256()
            with target.open("xb") as out:
                created=True
                while remaining:
                    chunk=f.read(min(remaining,MB))
                    if not chunk:
                        raise ValueError("缓存被截断。")
                    digest.update(chunk)
                    out.write(chunk)
                    remaining-=len(chunk)
            if f.read(1) or digest.hexdigest()!=header["sha256"]:
                raise ValueError("三维缓存校验失败。")
            header["info"]["cached"]=True
            return header["info"]
    except (OSError,ValueError,KeyError,TypeError,AttributeError,RecursionError,EOFError,zstd.ZstdError):
        if created:
            target.unlink(missing_ok=True)
        return None


def remember(cache, model, key, info, *, retain=False):
    from compression import zstd
    if not retain and (model.stat().st_size<3*MB or shutil.disk_usage(cache.parent).free<400*MB):
        return
    with model.open("rb") as src:
        digest=hashlib.file_digest(src,"sha256").hexdigest()
    meta=dict(key=key,info=info,size=model.stat().st_size,sha256=digest)
    with tempfile.TemporaryDirectory(dir=cache.parent) as temp:
        staged=Path(temp)/"view.zst"
        with zstd.open(staged,"wb",level=1) as out,model.open("rb") as src:
            out.write(json.dumps(meta,separators=(",",":")).encode()+b"\n")
            shutil.copyfileobj(src,out,MB)
        if not retain and staged.stat().st_size>120*MB:
            return
        if staged.stat().st_size>MAX_MODEL:
            raise ValueError("三维数据太大，不能留存。")
        staged.chmod(0o600)
        staged.replace(cache)
    if retain:
        return
    total=0
    for old in sorted(cache.parent.glob("view-*.zst"),key=lambda p:p.stat().st_mtime_ns,reverse=True):
        total+=old.stat().st_size
        if total>160*MB and old!=cache:
            old.unlink(missing_ok=True)


def load(src, folder, include_hidden=True, configuration=None, *, fast=False, refresh=False, retained=True, explicit=False):
    if src.suffix.lower() not in (".sldasm",".sldprt") or not src.is_file() or src.stat().st_size>MAX_SOURCE:
        raise ValueError("SolidWorks 文件不存在或过大。")
    folder.mkdir(exist_ok=True,parents=True)
    target=folder/"view.glb"
    if target.exists() or target.is_symlink():
        raise ValueError("预览目录已被占用。")
    files=sources(src)
    key=signature(src,files,include_hidden,configuration)
    if retained and not refresh and configuration is None and src.suffix.lower()==".sldasm":
        from sw_retained import get_view
        try:
            info=get_view(src,files,target,include_hidden,restore,explicit=explicit,automatic=fast)
            if info:
                return info
        except (ValueError,OSError,ImportError,KeyError,TypeError):
            target.unlink(missing_ok=True)
        if explicit:
            raise ValueError("未找到可用的本机留存视图。")
    cache=Path(os.getenv("XDG_CACHE_HOME") or Path.home()/".cache")/"forma-f3d"/"solidworks"/("view-6-"+key+".zst")
    try:
        cache.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        if cache.exists() and not refresh:
            progress("正在打开本机三维缓存")
            info=restore(cache,target,key)
            if info:
                info["sourceStamp"]=key
                return info
    except (OSError,ImportError,AttributeError):
        pass
    info=build(src,files,target,include_hidden,configuration,fast=fast)
    info["sourceStamp"]=key
    if signature(src,files,include_hidden,configuration)!=key:
        raise ValueError("文件已在读取时变化，请重新打开。")
    try:
        if not info.get('deferred'):
            remember(cache,target,key,info)
    except (OSError,ImportError,AttributeError):
        pass
    return info


if __name__=="__main__":
    import resource
    try:
        os.umask(0o077)
        hard=resource.getrlimit(resource.RLIMIT_AS)[1]
        cap=2700*MB
        resource.setrlimit(resource.RLIMIT_AS,(min(cap,hard) if hard>=0 else cap,hard))
        options=sys.argv[3:]
        name=next((opt.partition("=")[2] for opt in options if opt.startswith("--configuration=")),None)
        print(json.dumps(load(Path(sys.argv[1]).resolve(),Path(sys.argv[2]),"--saved" not in options,name,
                              fast="--fast" in options,refresh="--refresh" in options,
                              retained="--original" not in options,explicit="--retained" in options),ensure_ascii=False))
    except ImportError:
        sys.exit("未安装快速三维预览组件。")
    except MemoryError:
        sys.exit("内存不足，请先关闭其他大模型。")
    except Exception:
        sys.exit("无法读取保存的三维显示数据。")

