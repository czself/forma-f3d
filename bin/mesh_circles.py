"""在用户点到的本机网格上找闭合圆边。结果只用于看图估算。"""
import math

import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy
from display_edges import feature_edges


def fit_ring(points):
    """Fit a plane and circle in local coordinates. Reject incomplete arcs and oblongs."""
    origin=points.mean(axis=0)
    local=points-origin
    _,scale,basis=np.linalg.svd(local,full_matrices=False)
    if scale[1]<1e-10 or scale[2]>scale[1]*.002:
        return None
    plane=local@basis[:2].T
    # 2*d·center + c = d·d
    rhs=(plane**2).sum(axis=1)
    a=np.column_stack((2*plane,np.ones(len(plane))))
    center=np.linalg.lstsq(a,rhs,rcond=None)[0][:2]
    xy=plane-center
    radii=np.linalg.norm(xy,axis=1)
    radius=radii.mean()
    if radius<1.e-7 or np.max(np.abs(radii-radius))>radius*.002:
        return None
    # Require one complete turn with a consistent direction. Avoid mistaking a
    # slot, a sector, an interrupted edge or a star for a circular rim.
    angles=np.arctan2(xy[:,1],xy[:,0])
    step=(np.roll(angles,-1)-angles+np.pi)%(2*np.pi)-np.pi
    if (np.abs(step).max()>np.pi/4 or abs(abs(step.sum())-math.tau)>1.e-5
            or abs(np.abs(step).sum()-math.tau)>1.e-5):
        return None
    return origin+center@basis[:2],basis[2],radius,points


def rings(mesh):
    """Boundary and crease edges are welded across adjacent triangle patches."""
    if mesh.GetNumberOfCells()>1300000:
        raise ValueError("此件网格过密，请改用实体测量。")
    data=feature_edges(mesh).GetOutput()
    if not data.GetNumberOfLines():
        return []
    vertices=vtk_to_numpy(data.GetPoints().GetData())
    lines=data.GetLines()
    edges=vtk_to_numpy(lines.GetConnectivityArray())
    if len(edges)!=2*data.GetNumberOfLines() or len(edges)>650000:
        return []
    neighbors={}
    for a,b in edges.reshape(-1,2).tolist():
        if a!=b:
            neighbors.setdefault(a,set()).add(b)
            neighbors.setdefault(b,set()).add(a)
    found=[]
    while neighbors:
        start=next(iter(neighbors))
        loop=[]
        current=start
        while current in neighbors:
            links=neighbors.pop(current)
            if len(links)!=2:
                break
            previous=loop[-1] if loop else None
            loop.append(current)
            current=next(k for k in links if k!=previous)
            if current==start:
                if 10<=len(loop)<=8192:
                    ring=fit_ring(vertices[loop].astype(float))
                    if ring:
                        found.append(ring)
                break
    return found


def pick(view,actor,x,y):
    """Use 3D proximity to the picked point to reject a back-side coaxial rim."""
    candidates=[]
    if actor:
        candidates=[actor]
    elif len(view.visible)<=12:
        candidates=[view.actors[k] for k in sorted(view.visible)]
    if not candidates:
        raise ValueError("请点圆边旁的实体表面。可先双击单独看这一件。")
    options=[]
    for obj in candidates:
        mapper=obj.GetMapper()
        key=mapper.GetAddressAsString("vtkMapper")
        if key not in view.circle_cache:
            if len(view.circle_cache)>=12:
                view.circle_cache.pop(next(iter(view.circle_cache)))
            view.circle_cache[key]=rings(mapper.GetInput())
        matrix=obj.GetMatrix()
        linear=np.array([[matrix.GetElement(i,j) for j in range(3)] for i in range(3)])
        shift=np.array([matrix.GetElement(i,3) for i in range(3)])
        # The reader stores rigid transforms. Do not report a diameter for an ellipse.
        if not np.allclose(linear.T@linear,np.eye(3),atol=1e-5):
            continue
        for center,normal,radius,points in view.circle_cache[key]:
            c=linear@center+shift
            if view.clip and view.clip.EvaluateFunction(c)<-1.e-8:
                continue
            cx,cy,depth=view.project(c*1000)
            if not 0<=depth<=1:
                continue
            dc=math.hypot(cx-x,cy-y)
            # A tap at the empty centre chooses the frontmost matching rim.
            # For a tap on the part, require proximity to the physical edge.
            if actor is None:
                if dc>15*view.scale:
                    continue
                distance=dc
            else:
                world=points@linear.T+shift
                world_point=np.array(view.picker.GetPickPosition())
                i=int(np.argmin(np.sum((world-world_point)**2,axis=1)))
                near=world[i]
                if view.clip and view.clip.EvaluateFunction(near)<-1.e-8:
                    continue
                distance=float("inf")
                for j in (i-1,(i+1)%len(world)):
                    v=world[j]-near
                    t=np.clip((world_point-near)@v/max(v@v,1.e-30),0.,1.)
                    pt=near+v*t
                    px,py,_=view.project(pt*1000)
                    if math.hypot(x-px,y-py)<=16*view.scale:
                        distance=min(distance,math.dist(pt,world_point))
                if not math.isfinite(distance):
                    continue
            axis=linear@normal
            options.append((distance,depth,dict(kind="center",axis=np.clip(axis/np.linalg.norm(axis),-1,1).tolist(),
                             point=np.round(c*1000,8).tolist(),diameter=float(radius*2000))))
    if not options:
        raise ValueError("附近没有可识别的完整圆边。请放大后点圆边，或切回「表面」。")
    return min(options,key=lambda opt:(round(opt[0],7),opt[1]))[2]
