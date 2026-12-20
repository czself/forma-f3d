"""单个 STEP 实体的线性静力分析。mm、N、MPa。由 Gmsh 划分网格，CalculiX 求解。"""
import csv
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np

BIN=Path(__file__).resolve().parent
PRIVATE=BIN.parent.parent/"fea/usr"


def command(name,args,cwd):
    env={k:os.environ[k] for k in ("HOME","LANG","PATH","TMPDIR") if k in os.environ}
    env.update(OMP_NUM_THREADS="2",OPENBLAS_NUM_THREADS="1",CCX_NPROC_RESULTS="2")
    exe=PRIVATE/"bin"/name
    if exe.is_file():
        env["LD_LIBRARY_PATH"]=str(PRIVATE/"lib/x86_64-linux-gnu")
    else:
        exe=shutil.which(name)
        if not exe:
            raise ValueError("缺少静力分析组件。请安装 Gmsh 和 CalculiX，或运行 bin/install-static.sh。")
    with (cwd/(name+".log")).open("wb") as out:
        result=subprocess.run([exe,*args],cwd=cwd,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,
                              env=env,timeout=75)
    if result.returncode:
        raise ValueError("网格划分失败，请调整网格大小或检查 STEP 实体。" if name=="gmsh" else
                         "求解失败，请检查固定面、网格质量与材料参数。")


def read_mesh(file):
    with file.open("r",encoding="ascii") as stream:
        for line in stream:
            if line.strip()=="$Nodes":
                break
        n=int(next(stream))
        if n<10 or n>300000:
            raise ValueError("网格节点太多或太少。请调整单元尺寸。")
        positions=np.empty((n,3))
        index={}
        for i in range(n):
            key,x,y,z=next(stream).split()
            index[int(key)]=i
            positions[i]=[float(x),float(y),float(z)]
        for line in stream:
            if line.strip()=="$Elements":
                break
        triangles,volumes,groups=[],[],[]
        for _ in range(int(next(stream))):
            row=list(map(int,next(stream).split()))
            kind=row[1]
            if kind not in (9,11):
                continue
            ids=[index[k] for k in row[3+row[2]:]]
            if kind==9:
                if len(ids)!=6 or row[2]<2:
                    raise ValueError("二阶面网格不完整。")
                triangles.append(ids)
                groups.append(row[4])
            else:
                if len(ids)!=10:
                    raise ValueError("四面体网格不完整。")
                # Gmsh edge nodes 9,10 are (3,4),(2,4). C3D10 uses (2,4),(3,4).
                ids[8],ids[9]=ids[9],ids[8]
                volumes.append(ids)
    if not triangles or not volumes or not np.isfinite(positions).all():
        raise ValueError("未生成完整的表面和体网格。")
    return positions,np.asarray(triangles),np.asarray(groups),np.asarray(volumes)


def mesh(folder,params):
    path=Path(params["source"])
    if path.suffix.lower() not in (".step",".stp") or not path.is_file():
        raise ValueError("请选择一个 STEP 实体。")
    shutil.copyfile(path,folder/"input.step")
    check=subprocess.run([BIN/"step-tool","inspect",folder/"input.step"],capture_output=True,timeout=40)
    if check.returncode:
        raise ValueError("无法从这份 STEP 中读取实体。")
    metrics=json.loads(check.stdout)["metrics"]
    if not metrics["valid"] or metrics["bodies"]!=1:
        raise ValueError("静力分析适用于单个有效实体。可在「部件」里单独打开一件后再试。")
    size=max(metrics["size"])
    h=float(params.get("length",0)) or size/14
    if not size/300<=h<=size*2:
        raise ValueError(f"网格尺寸建议取 {size/14:.4g} mm。")
    command("gmsh",["input.step","-3","-order","2","-clmax",f"{h:.11g}","-clmin",f"{h*.3:.11g}",
                    "-format","msh2","-o","solid.msh","-nt","1","-v","2"],folder)
    xyz,tri,groups,tet=read_mesh(folder/"solid.msh")
    regions=[]
    for g in np.unique(groups):
        ids=np.unique(tri[groups==g])
        pts=xyz[ids]
        lo,hi=np.min(pts,axis=0),np.max(pts,axis=0)
        regions.append(dict(id=int(g),nodes=len(ids),min=lo.tolist(),max=hi.tolist(),center=((lo+hi)*.5).tolist()))
    np.savez(folder/"model.npz",xyz=xyz,tri=tri,groups=groups,tet=tet)
    return dict(length=h,size=metrics["size"],nodes=len(xyz),elements=len(tet),surfaces=regions)


def load_weights(xyz,triangles):
    # Uniform vector traction on the quadratic skin. Integrate Ni*dA by a degree-five
    # triangle rule, preserving a total force even when the face contains rounded edges.
    pts=xyz[triangles]
    weights=np.zeros(len(xyz))
    area=0.
    rule=[(1/3,1/3,.225)]
    for a,b,w in ((.05971587178977,.470142064105115,.132394152788506),
                  (.797426985353087,.101286507323456,.125939180544827)):
        rule.extend([(a,b,w),(b,a,w),(b,b,w)])
    for x,y,w in rule:
        z=1-x-y
        basis=np.array([z*(2*z-1),x*(2*x-1),y*(2*y-1),4*z*x,4*x*y,4*y*z])
        dx=[1-4*z,4*x-1,0,4*(z-x),4*y,-4*y]
        dy=[1-4*z,0,4*y-1,-4*x,4*x,4*(z-y)]
        du=np.einsum("ijk,j->ik",pts,dx)
        dv=np.einsum("ijk,j->ik",pts,dy)
        portions=np.linalg.norm(np.cross(du,dv),axis=1)*(.5*w)
        area+=float(portions.sum())
        np.add.at(weights,triangles,(portions[:,None]*basis))
    if not math.isfinite(area) or area<=0:
        raise ValueError("所选加载面的面积无效。")
    return weights/area,area


def write_input(folder,params,xyz,tri,groups,tet):
    fixed,loaded=set(params["fixed"]),set(params["loaded"])
    if not fixed or not loaded or fixed&loaded or not (fixed|loaded)<=set(groups):
        raise ValueError("请选不同的固定面和受力面。")
    if len(xyz)>90000:
        raise ValueError("当前网格超过 9 万节点。请增大单元尺寸后重新划分。")
    young,poisson=params["young"],params["poisson"]
    force=np.array(params["force"],dtype=float)
    if (not 0<young<=1e7 or not -1<poisson<.5 or force.shape!=(3,) or
            not 0<np.linalg.norm(force)<=1e9):
        raise ValueError("请检查弹性模量、泊松比和载荷。")
    boundary=np.unique(tri[np.isin(groups,list(fixed))])
    weights,area=load_weights(xyz,tri[np.isin(groups,list(loaded))])
    with (folder/"result.inp").open("w",encoding="ascii") as f:
        def put(*items):
            print(*items,file=f,sep=",")
        put("*NODE,NSET=NALL")
        for i,p in enumerate(xyz,1):
            put(i,*[f"{v:.11g}" for v in p])
        put("*ELEMENT,TYPE=C3D10,ELSET=EALL")
        for i,ids in enumerate(tet+1,1):
            put(i,*ids)
        put(f"*MATERIAL,NAME=MAT\n*ELASTIC\n{young:.10g},{poisson:.10g}\n*SOLID SECTION,ELSET=EALL,MATERIAL=MAT")
        put("*BOUNDARY")
        for k in boundary:
            put(k+1,1,3)
        put("*STEP\n*STATIC\n*CLOAD")
        for i in np.flatnonzero(abs(weights)>1.e-13):
            for j,v in enumerate(force,1):
                if v:
                    put(i+1,j,f"{weights[i]*v:.10g}")
        put("*NODE FILE\nU,RF\n*EL FILE\nS\n*END STEP")
    return boundary,area,weights[boundary].sum()


def results(path,n):
    fields={"DISP":3,"STRESS":6,"FORC":3}
    data={k:np.full((n,size),np.nan) for k,size in fields.items()}
    current=None
    with path.open(encoding="ascii",errors="replace") as source:
        for line in source:
            if line.startswith(" -4 "):
                current=line.split()[1]
            elif line.startswith(" -3"):
                current=None
            elif current in fields and line.startswith(" -1"):
                idx=int(line[3:13])-1
                if not 0<=idx<n:
                    raise ValueError("结果与网格节点编号不一致。")
                data[current][idx]=[float(line[13+12*i:25+12*i]) for i in range(fields[current])]
    if not all(np.isfinite(v).all() for v in data.values()):
        raise ValueError("求解结果不完整，请检查网格和边界条件。")
    sx,sy,sz,txy,tyz,tzx=data["STRESS"].T
    mises=np.sqrt(.5*((sx-sy)**2+(sy-sz)**2+(sz-sx)**2)+3*(txy*txy+tyz*tyz+tzx*tzx))
    return data["DISP"],mises,data["FORC"]


def solve(folder,p):
    with np.load(folder/"model.npz",allow_pickle=False) as data:
        xyz,tri,groups,tet=(data[k] for k in ("xyz","tri","groups","tet"))
    boundary,area,fixed_share=write_input(folder,p,xyz,tri,groups,tet)
    for name in ("result.frd","result.sta","result.dat","result.cvg"):
        (folder/name).unlink(missing_ok=True)
    command("ccx",["result"],folder)
    if "Job finished" not in (folder/"ccx.log").read_text(errors="replace"):
        raise ValueError("求解未完成。请检查网格和边界条件。")
    u,vm,rf=results(folder/"result.frd",len(xyz))
    displacement=np.linalg.norm(u,axis=1)
    force=np.asarray(p["force"])
    # CCX FORC includes the load on shared fixed nodes. Remove it for the support reaction.
    reaction=rf[boundary].sum(axis=0)-force*fixed_share
    imbalance=np.linalg.norm(reaction+force)/np.linalg.norm(force)
    np.savez(folder/"field.npz",u=u,mises=vm,displacement=displacement)
    with (folder/"nodes.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["节点","X mm","Y mm","Z mm","Ux mm","Uy mm","Uz mm","合位移 mm","等效应力 MPa"])
        for i,(point,delta,d,s) in enumerate(zip(xyz,u,displacement,vm),1):
            writer.writerow([i,*point,*delta,d,s])
    return dict(displacement=float(displacement.max()),stress=float(vm.max()),area=area,
                reaction=reaction.tolist(),imbalance=float(imbalance),
                peakPosition=xyz[np.argmax(vm)].tolist(),deflectedPosition=xyz[np.argmax(displacement)].tolist())


if __name__=="__main__":
    try:
        folder=Path(sys.argv[2]).resolve()
        p=json.load(sys.stdin)
        answer=mesh(folder,p) if sys.argv[1]=="mesh" else solve(folder,p)
        print(json.dumps(answer,allow_nan=False))
    except (OSError,ValueError,KeyError,StopIteration,TypeError,IndexError,subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc)[:200] or "无法完成单件静力分析。")
