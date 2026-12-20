"""二阶四面体表面的点选和位移／应力显示。在独立 VTK 窗口运行。"""
import math
from pathlib import Path
import sys

from feature_element_view import ElementView,send

import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk
from vtkmodules.vtkCommonCore import vtkPoints,vtkLookupTable
from vtkmodules.vtkCommonDataModel import vtkCellArray,vtkPolyData
from vtkmodules.vtkIOImage import vtkPNGWriter
from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
from vtkmodules.vtkRenderingCore import vtkActor,vtkCellPicker,vtkPolyDataMapper,vtkWindowToImageFilter
import vtkmodules.vtkRenderingFreeType


class FieldView(ElementView):
    def __init__(self,parent,width,height,scale,path,folder):
        self.folder=folder
        with np.load(path,allow_pickle=False) as d:
            self.xyz=d["xyz"]
            self.tri=d["tri"][:,[[0,3,5],[3,1,4],[5,4,2],[3,4,5]]].reshape(-1,3)
            self.groups=np.repeat(d["groups"],4)
        super().__init__(parent,width,height,scale,{"size":np.ptp(self.xyz,axis=0)})

    def ready_data(self):
        return {}

    def build_scene(self):
        self.window.SetWindowName("Forma Static")
        self.poly=vtkPolyData()
        self.points=vtkPoints()
        self.points.SetData(numpy_to_vtk(self.xyz,deep=True))
        self.poly.SetPoints(self.points)
        cells=vtkCellArray()
        cells.SetData(numpy_to_vtk(np.arange(0,self.tri.size+1,3,dtype=np.int64),deep=True),
                      numpy_to_vtk(self.tri.ravel(),deep=True))
        self.poly.SetPolys(cells)
        self.mapper=vtkPolyDataMapper()
        self.mapper.SetInputData(self.poly)
        self.actor=vtkActor()
        self.actor.SetMapper(self.mapper)
        p=self.actor.GetProperty()
        p.SetAmbient(.44)
        p.SetDiffuse(.63)
        p.SetEdgeColor(.24,.33,.43)
        self.renderer.AddActor(self.actor)
        self.lut=vtkLookupTable()
        self.lut.SetNumberOfTableValues(256)
        self.lut.Build()
        colors=np.array([[28,52,144],[22,116,220],[0,193,217],[67,205,139],[238,218,79],[245,121,43],[185,30,30]])
        for i in range(256):
            rgb=[np.interp(i,np.linspace(0,255,len(colors)),a)/255 for a in colors.T]
            self.lut.SetTableValue(i,*rgb,1.)
        bar=self.bar=vtkScalarBarActor()
        bar.SetLookupTable(self.lut)
        bar.SetOrientationToHorizontal()
        bar.SetPosition(.17,.025)
        bar.SetWidth(.66)
        bar.SetHeight(.112)
        bar.SetNumberOfLabels(5)
        bar.SetLabelFormat("%.4g")
        self.font=Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
        for text in [bar.GetTitleTextProperty(),bar.GetLabelTextProperty()]:
            text.SetColor(.06,.14,.24)
            text.ShadowOff()
            text.ItalicOff()
            text.BoldOff()
            if self.font.is_file():
                text.SetFontFamily(4)
                text.SetFontFile(str(self.font))
        self.renderer.AddViewProp(bar)
        self.field=None
        self.display("faces",1,[],[],False)

    def display(self,mode,factor,fixed,loaded,edges):
        self.mode=mode
        prop=self.actor.GetProperty()
        prop.SetEdgeVisibility(edges)
        prop.SetLighting(mode=="faces")
        self.bar.SetVisibility(mode!="faces")
        if mode=="faces":
            positions=self.xyz
            colors=np.tile(np.array([166,189,211],dtype=np.uint8),(len(self.groups),1))
            colors[np.isin(self.groups,fixed)]=[37,114,232]
            colors[np.isin(self.groups,loaded)]=[250,116,29]
            self.poly.GetCellData().SetScalars(numpy_to_vtk(colors,deep=True))
            self.mapper.SetScalarModeToUseCellData()
            self.mapper.SetColorModeToDirectScalars()
            self.mapper.InterpolateScalarsBeforeMappingOff()
        else:
            v=self.field[mode]
            positions=self.xyz+self.field["u"]*factor
            limit=max(float(v.max()),1e-30)
            self.poly.GetPointData().SetScalars(numpy_to_vtk(v,deep=True))
            self.mapper.SetScalarModeToUsePointData()
            self.mapper.SetColorModeToMapScalars()
            self.mapper.SetLookupTable(self.lut)
            self.mapper.SetScalarRange(0,limit)
            self.lut.SetRange(0,limit)
            self.mapper.InterpolateScalarsBeforeMappingOn()
            text="von Mises (MPa)" if mode=="mises" else "U (mm)"
            if self.font.is_file():
                text="等效应力 (MPa)" if mode=="mises" else "合位移 (mm)"
                self.bar.SetTitle(f"{text}    |    变形显示 {factor:.4g} 倍")
            else:
                self.bar.SetTitle(f"{text}    |    deformation x{factor:.4g}")
        self.points.SetData(numpy_to_vtk(positions,deep=True))
        self.poly.Modified()
        self.renderer.ResetCameraClippingRange()

    def up(self,*_):
        x,y=self.interactor.GetEventPosition()
        self.style.OnLeftButtonUp()
        start,self.press=self.press,None
        if start is None or math.dist(start,(x,y))>4*self.scale:
            return
        picker=vtkCellPicker()
        picker.SetTolerance(.0002)
        if not picker.Pick(x,y,0,self.renderer) or picker.GetCellId()<0:
            return
        c=picker.GetCellId()
        if self.mode=="faces":
            send(face=int(self.groups[c]))
        else:
            ids=self.tri[c]
            pt=np.array(picker.GetPickPosition())
            nearest=min(ids,key=lambda n:np.linalg.norm(np.asarray(self.points.GetPoint(n))-pt))
            self.marker.SetCenter(*self.points.GetPoint(nearest))
            self.pin.VisibilityOn()
            self.window.Render()
            send(node=int(nearest)+1,point=self.xyz[nearest].tolist(),u=self.field["u"][nearest].tolist(),
                 displacement=float(self.field["displacement"][nearest]),mises=float(self.field["mises"][nearest]))

    def command(self,command,args):
        if command in ("results","display"):
            try:
                if command=="results":
                    with np.load(self.folder/"field.npz",allow_pickle=False) as d:
                        self.field=dict(d)
                self.pin.VisibilityOff()
                self.display(*args)
            except (OSError,ValueError,TypeError,KeyError):
                send(error="无法显示当前分析结果。请重新求解。")
        elif command=="capture":
            self.window.Render()
            capture=vtkWindowToImageFilter()
            capture.SetInput(self.window)
            capture.ReadFrontBufferOff()
            capture.Update()
            writer=vtkPNGWriter()
            writer.SetInputConnection(capture.GetOutputPort())
            writer.SetFileName(str(self.folder/"field.png"))
            writer.Write()
            send(captured=not writer.GetErrorCode())


if __name__=="__main__":
    parent,width,height,scale,path,folder=sys.argv[1:]
    FieldView(int(parent),int(width),int(height),float(scale),Path(path),Path(folder)).run()
