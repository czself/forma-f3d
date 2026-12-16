"""Synthetic bookcase with repeated boards. No input CAD or network access."""

from pathlib import Path
import sys
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
from sw_mesh import Scene


def box(dx,dy,dz):
    pts=[]
    tri=[]
    normals=[]
    for axis in range(3):
        for side in (-1,1):
            n=len(pts)
            tri.extend([[n,n+1,n+2],[n,n+2,n+3]])
            for b,c in ((-1,-1),(1,-1),(1,1),(-1,1)):
                pt=np.roll((side,b*side,c),axis)
                pts.append(pt*(dx,dy,dz)*.5)
                normals.append(np.roll((side,0,0),axis))
    return np.array(pts,dtype=np.float32),np.array(normals,dtype=np.float32),np.array(tri,dtype=np.uint32)


def offset(x,y,z):
    f=np.eye(4,dtype=float)
    f[3,:3]=np.array([x,y,z])*.001
    return f


def bookshelf(folder, source, missing=True):
    scene=Scene()
    items=[]
    def board(group,part,dimensions,positions,color,hidden=False):
        scene.add(box(*dimensions),[offset(*xyz) for xyz in positions],[color]*len(positions))
        for i,_ in enumerate(positions,1):
            items.append(dict(path=[group+"-1",f"{part}-{i}"],files=[group+".SLDASM",part+".SLDPRT"],
                              config="通用",hidden=hidden))
        for path in (group+".SLDASM",part+".SLDPRT"):
            (source.parent/path).touch()
    board("柜体","背板",(580,450,12),[(0,0,-126)],(123,163,196,1.))
    board("柜体","侧板",(20,450,250),[(-300,0,5),(300,0,5)],(45,87,135,1.))
    board("柜体","横板",(580,16,250),[(0,217,5),(0,-217,5),(0,-98,5)],(192,139,76,1.))
    board("隔架","竖隔板",(14,299,246),[(114,59.5,4)],(235,186,108,1.))
    board("隔架","层板",(164,14,240),[(204,50,5)],(235,186,108,1.),True)
    if missing:
        scene.g["extras"]={"unavailable":[dict(path=["柜体-1","占位-1"],files=["柜体.SLDASM","占位.SLDPRT"],
                                 config="无网格",hidden=True)]}
    scene.identify(items)
    scene.save(folder/"view.glb")
    return dict(complete=False,type="mesh",count=len(items),expected=len(items)+int(missing),
                hiddenCount=1+int(missing),hiddenShown=True,hiddenMissing=int(missing),notices=[])

