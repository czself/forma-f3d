"""Screen-space STEP annotations projected anew for every camera pose."""
import math
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkRenderingCore import (vtkActor2D, vtkPolyDataMapper2D,
                                       vtkTextActor, vtkWindowToImageFilter)
from vtkmodules.vtkIOImage import vtkPNGWriter

from dim_draw import BLUE, ORANGE, layout


def rgb(color):
    return tuple(int(color[i:i+2],16)/255 for i in (1,3,5))


class Shape:
    def __init__(self,overlay,color,cells,count=2,width=2):
        self.overlay=overlay
        self.points=vtkPoints()
        self.points.SetNumberOfPoints(count)
        poly=vtkPolyData()
        poly.SetPoints(self.points)
        edges=vtkCellArray()
        for cell in cells:
            edges.InsertNextCell(len(cell),cell)
        if count==2:
            poly.SetLines(edges)
        else:
            poly.SetPolys(edges)
        mapper=vtkPolyDataMapper2D()
        mapper.SetInputData(poly)
        self.actor=vtkActor2D()
        self.actor.SetMapper(mapper)
        self.actor.GetProperty().SetLineWidth(max(1.,overlay.scale*width))
        self.actor.GetProperty().SetColor(*rgb(color))
        overlay.add(self.actor)

    def position(self,points,h):
        self.actor.SetVisibility(points is not None)
        if points:
            for n,(x,y) in enumerate(points):
                self.points.SetPoint(n,x,h-y,0.)
            self.points.Modified()


def circle(pos,radius):
    x,y=pos
    return [(x+radius*math.cos(i*math.pi/8),y+radius*math.sin(i*math.pi/8)) for i in range(16)]


class Overlay:
    def __init__(self,view):
        self.view=view
        self.scale=view.scale
        self.renderer=view.renderer
        self.lines=[]
        self.props=[]
        self.layers=[]
        self.capturing=False
        self.renderer.AddObserver("StartEvent",self.redraw)

    def add(self,prop):
        prop.PickableOff()
        prop.UseBoundsOff()
        self.props.append(prop)
        self.renderer.AddViewProp(prop)

    def replace(self,lines):
        for prop in self.props:
            self.renderer.RemoveViewProp(prop)
        self.lines=lines
        self.layers=[]
        self.props=[]
        for points,text,color in lines:
            if len(points)==2:
                rim=Shape(self,"#ffffff",[[0,1]],width=4)
                core=Shape(self,color,[[0,1]],width=2)
                leader=Shape(self,color,[[0,1]],width=1)
                strokes=[rim,core,leader]
            else:
                strokes=[]
            circles=[]
            for i in range(len(points)):
                ink=BLUE if color==ORANGE and i==0 else color
                circles.append([Shape(self,c,[list(range(16))],16) for c in ("#ffffff",ink)])
            self.layers.append((strokes,circles))
        self.labels={}
        for _,text,color in lines:
            actor=vtkTextActor()
            actor.SetTextScaleModeToNone()
            actor.SetInput(" "+text+" ")
            prop=actor.GetTextProperty()
            prop.SetColor(1.,1.,1.)
            prop.SetFontSize(round(15*self.scale))
            prop.BoldOn()
            prop.SetBackgroundColor(*rgb(color))
            prop.SetBackgroundOpacity(.96)
            prop.SetJustificationToCentered()
            prop.SetVerticalJustificationToCentered()
            self.add(actor)
            self.labels[text]=actor
        self.view.win.Render()

    def projected(self):
        h=self.view.win.GetSize()[1]
        def point(p):
            x,y,_=self.view.project(p)
            return x,h-y
        return [([point(p) for p in points],text,color) for points,text,color in self.lines]

    def redraw(self,*_):
        if self.capturing or not self.lines:
            return
        for p in self.props:
            p.VisibilityOff()
        w,h=self.view.win.GetSize()
        def measure(text):
            s=[0.,0.]
            self.labels[text].GetSize(self.renderer,s)
            return s
        index={text:i for i,(_,text,_) in enumerate(self.lines)}
        for pts,label,_,pos,lead in layout(self.projected(),(w,h),self.scale,measure):
            strokes,circles=self.layers[index[label]]
            if strokes:
                for stroke in strokes[:2]:
                    stroke.position(pts,h)
                strokes[2].position(lead,h)
            for pair,point in zip(circles,pts):
                for marker,r in zip(pair,(6.,4.5)):
                    marker.position(circle(point,r*self.scale),h)
            actor=self.labels[label]
            if pos:
                actor.SetDisplayPosition(round(pos[0]),round(h-pos[1]))
                actor.VisibilityOn()

    def capture(self,target):
        """Render the geometry without annotations, then composite at output resolution."""
        w,h=self.view.win.GetSize()
        factor=2 if w*h<=2600000 and max(w,h)<2300 else 1
        lines=self.projected()
        if not any(0<=p[0]<=w and 0<=p[1]<=h for points,_,_ in lines if len(points)==2 for p in points):
            raise ValueError("没有标注端点在视野内。请先调整视角。")
        self.capturing=True
        try:
            for p in self.props:
                p.VisibilityOff()
            frame=vtkWindowToImageFilter()
            frame.SetInput(self.view.win)
            frame.ReadFrontBufferOff()
            frame.SetInputBufferTypeToRGB()
            frame.SetScale(factor)
            writer=vtkPNGWriter()
            writer.SetInputConnection(frame.GetOutputPort())
            writer.SetFileName(str(target))
            writer.Write()
        finally:
            self.capturing=False
            self.view.win.Render()
        return [([(x*factor,y*factor) for x,y in points],text,color)
                for points,text,color in lines if len(points)==2],self.scale*factor
