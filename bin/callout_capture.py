"""取当前可见三维表面的内部像素作序号引线锚点，避免给遮挡件标错位置。"""
import numpy as np
from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter
from vtkmodules.vtkIOImage import vtkPNGWriter
from vtkmodules.util.numpy_support import vtk_to_numpy


def frame(view,scale=1):
    image=vtkWindowToImageFilter()
    image.SetInput(view.window)
    image.ReadFrontBufferOff()
    image.SetInputBufferTypeToRGB()
    image.SetScale(scale)
    image.Update()
    return image


def inside(labels):
    """Prefer a point with a solid neighbourhood, then proximity to that part's projected centroid."""
    h,w=labels.shape
    y,x=np.nonzero(labels)
    if not len(y):
        return {}
    k=labels[y,x]
    counts=np.bincount(k)
    cx=np.bincount(k,weights=x)/np.maximum(1,counts)
    cy=np.bincount(k,weights=y)/np.maximum(1,counts)
    score=1-((cx[k]-x)**2+(cy[k]-y)**2)/(w*w+h*h)
    # Erode each ID in place simultaneously. No per-part image allocation.
    good=labels>0
    inner=np.zeros_like(labels,dtype=np.uint8)
    for _ in range(14):
        nxt=np.zeros_like(good)
        area=nxt[1:-1,1:-1]
        mid=labels[1:-1,1:-1]
        area[:]=good[1:-1,1:-1]
        for side in (np.s_[:-2,1:-1],np.s_[2:,1:-1],np.s_[1:-1,:-2],np.s_[1:-1,2:]):
            area&=good[side] & (labels[side]==mid)
        good=nxt
        if not good.any():
            break
        inner+=good
    score+=inner[y,x]
    best=np.zeros(len(counts))
    np.maximum.at(best,k,score)
    candidates=np.flatnonzero(best[k]==score)
    return {int(k[i])-1:((int(x[i])+.5)/w,1-(int(y[i])+.5)/h) for i in candidates if counts[k[i]]>=5}


def capture(view,path):
    if path.exists() or path.is_symlink():
        raise ValueError("请重新生成编号图。")
    if view.measuring:
        raise ValueError("请结束测量后再做编号图。")
    renderer=view.renderer
    w,h=view.window.GetSize()
    selected,ghost=view.selected,view.ghost
    background,gradient,fxaa=renderer.GetBackground(),renderer.GetGradientBackground(),renderer.GetUseFXAA()
    saved={}
    try:
        view.selected=set()
        view.ghost=False
        for k in view.visible:
            view.paint(k)
        view.window.Render()
        scale=2 if w*h<=2600000 and max(w,h)<2300 else 1
        shot=frame(view,scale)
        writer=vtkPNGWriter()
        writer.SetFileName(str(path))
        writer.SetInputData(shot.GetOutput())
        writer.Write()
        if not path.is_file():
            raise ValueError("无法保存装配视图。")
        renderer.GradientBackgroundOff()
        renderer.SetBackground(0.,0.,0.)
        renderer.SetUseFXAA(False)
        if view.lines:
            for line in view.lines.values():
                line.VisibilityOff()
        for k in view.visible:
            prop=view.actors[k].GetProperty()
            saved[k]=prop.GetLighting()
            prop.LightingOff()
            prop.SetOpacity(1)
            prop.SetColor(*(((k+1)>>s & 255)/255. for s in (0,8,16)))
        view.window.Render()
        mask=frame(view)
        rgb=vtk_to_numpy(mask.GetOutput().GetPointData().GetScalars()).reshape(h,w,3)
        # Enough resolution to label small parts while bounding memory on HiDPI monitors.
        step=max(1,int(np.ceil(np.sqrt(w*h/1800000))))
        reduced=rgb[::step,::step,:].astype(np.int32)
        ids=reduced[:,:,0]+256*reduced[:,:,1]+65536*reduced[:,:,2]
        ids[ids>len(view.actors)]=0
        points=inside(ids)
    finally:
        renderer.SetUseFXAA(fxaa)
        renderer.SetGradientBackground(gradient)
        renderer.SetBackground(*background)
        view.selected,view.ghost=selected,ghost
        for k in view.visible:
            if k in saved:
                view.actors[k].GetProperty().SetLighting(saved[k])
            view.paint(k)
        view.window.Render()
    return {k:points[k] for k in points if k in view.visible}
