"""An interactive Shift-drag box in the local VTK render window."""
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkDataObject, vtkPolyData, vtkSelectionNode
from vtkmodules.vtkRenderingCore import vtkActor2D, vtkPolyDataMapper2D
from vtkmodules.vtkRenderingOpenGL2 import vtkOpenGLHardwareSelector


class SelectionBox:
    def __init__(self,owner,send):
        self.owner=owner
        self.send=send
        self.origin=None
        self.right=None
        self.pen=None
        self.armed=False
        style=owner.style
        style.AddObserver("MouseMoveEvent",self.move)
        style.AddObserver("RightButtonPressEvent",self.right_down)
        style.AddObserver("RightButtonReleaseEvent",self.right_up)

    def start(self):
        it=self.owner.interactor
        if self.owner.measuring or not (it.GetShiftKey() or self.armed):
            return False
        self.origin=it.GetEventPosition()
        self.add=bool(it.GetControlKey())
        self.owner.last=(None,0.)
        return True

    def mode(self,armed):
        self.armed=armed
        if not armed and self.origin:
            self.reset()

    def reset(self):
        self.origin=None
        if self.pen:
            self.pen.VisibilityOff()
            self.owner.window.Render()

    def draw(self,x,y):
        if not self.pen:
            self.points=vtkPoints()
            self.points.SetNumberOfPoints(4)
            poly=vtkPolyData()
            poly.SetPoints(self.points)
            cells=vtkCellArray()
            cells.InsertNextCell(5,[0,1,2,3,0])
            poly.SetLines(cells)
            mapper=vtkPolyDataMapper2D()
            mapper.SetInputData(poly)
            self.pen=vtkActor2D()
            self.pen.SetMapper(mapper)
            self.pen.PickableOff()
            self.pen.GetProperty().SetLineWidth(max(2.,2*self.owner.scale))
            self.owner.renderer.AddViewProp(self.pen)
        self.pen.GetProperty().SetColor(*((.06,.62,.41) if self.add else (.055,.39,.94)))
        x0,y0=self.origin
        for i,(u,v) in enumerate([(x0,y0),(x,y0),(x,y),(x0,y)]):
            self.points.SetPoint(i,u,v,0)
        self.points.Modified()
        self.pen.VisibilityOn()
        self.owner.window.Render()

    def move(self,*_):
        if self.origin:
            self.draw(*self.owner.interactor.GetEventPosition())
        else:
            self.owner.style.OnMouseMove()

    def end(self):
        if self.origin is None:
            return False
        start=self.origin
        stop=self.owner.interactor.GetEventPosition()
        self.reset()
        if self.armed:
            self.armed=False
            self.send(boxMode=False)
        if max(abs(start[0]-stop[0]),abs(start[1]-stop[1]))<4*self.owner.scale:
            self.send(warning="框选时按住左键拖过多个部件。")
            return True
        try:
            hits=self.under(start,stop)
            self.send(boxIds=sorted(hits),add=self.add)
        except (RuntimeError,ValueError,AttributeError,TypeError):
            self.send(warning="显卡暂时无法框选，请按 Ctrl 逐个点选。")
        self.owner.window.Render()
        return True

    def under(self,a,b):
        # The ID pass respects depth, clipping planes and hidden objects.
        w,h=self.owner.window.GetSize()
        x1,x2=sorted(max(0,min(w-1,x)) for x in (a[0],b[0]))
        y1,y2=sorted(max(0,min(h-1,y)) for y in (a[1],b[1]))
        if (x2-x1+1)*(y2-y1+1)>18_000_000:
            raise ValueError
        selector=vtkOpenGLHardwareSelector()
        selector.SetRenderer(self.owner.renderer)
        selector.SetArea(x1,y1,x2,y2)
        selector.SetActorPassOnly(True)
        selector.SetFieldAssociation(vtkDataObject.FIELD_ASSOCIATION_CELLS)
        group=selector.Select()
        if group is None:
            raise ValueError
        result=set()
        for i in range(group.GetNumberOfNodes()):
            prop=group.GetNode(i).GetProperties().Get(vtkSelectionNode.PROP())
            if prop:
                key=self.owner.ids.get(prop.GetAddressAsString("vtkActor"))
                if key in self.owner.visible:
                    result.add(key)
        return result

    def right_down(self,*_):
        self.right=self.owner.interactor.GetEventPosition()
        self.owner.style.OnRightButtonDown()

    def right_up(self,*_):
        self.owner.style.OnRightButtonUp()
        start,self.right=self.right,None
        if not start or self.owner.measuring:
            return
        x,y=self.owner.interactor.GetEventPosition()
        if max(abs(x-start[0]),abs(y-start[1]))>4*self.owner.scale:
            return
        picker=self.owner.picker
        hit=picker.Pick(x,y,0,self.owner.renderer)
        prop=picker.GetActor() if hit else None
        key=self.owner.ids.get(prop.GetAddressAsString("vtkActor")) if prop else None
        self.send(context=key,x=x,y=self.owner.window.GetSize()[1]-1-y)

