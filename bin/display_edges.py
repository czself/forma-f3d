"""Extract only creases and open boundaries for interactive CAD views."""
from vtkmodules.vtkFiltersCore import vtkCleanPolyData, vtkFeatureEdges
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper


def feature_edges(mesh):
    clean = vtkCleanPolyData()
    clean.SetInputData(mesh)
    clean.SetTolerance(0.)
    clean.ConvertPolysToLinesOff()
    clean.ConvertLinesToPointsOff()
    edges = vtkFeatureEdges()
    edges.SetInputConnection(clean.GetOutputPort())
    edges.BoundaryEdgesOn()
    edges.FeatureEdgesOn()
    edges.NonManifoldEdgesOff()
    edges.ManifoldEdgesOff()
    edges.SetFeatureAngle(29.)
    edges.ColoringOff()
    edges.Update()
    return edges


def edge_lines(actors):
    """Share edge buffers across repeated parts. Return None when over budget."""
    cache = {}
    mapped = []
    remaining = 1_300_000
    for actor in actors:
        source = actor.GetMapper()
        if not source:
            return None
        key = source.GetAddressAsString("vtkMapper")
        if key not in cache:
            source.Update()
            mesh = source.GetInput()
            if not mesh or not mesh.IsA("vtkPolyData"):
                return None
            remaining -= mesh.GetNumberOfCells()
            if remaining < 0 or len(cache) > 2000:
                return None
            cache[key] = mesh
        mapped.append(key)

    for key, mesh in cache.items():
        edges = feature_edges(mesh)
        mapper = vtkPolyDataMapper()
        mapper.SetInputData(edges.GetOutput())
        mapper.ScalarVisibilityOff()
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-1., -1.)
        cache[key] = mapper

    lines = []
    for key in mapped:
        line = vtkActor()
        line.SetMapper(cache[key])
        line.PickableOff()
        prop = line.GetProperty()
        prop.LightingOff()
        prop.SetLineWidth(1.3)
        lines.append(line)
    return lines

