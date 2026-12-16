// Keep one parsed B-Rep for the life of the measurement view.
#include <IntCurvesFace_ShapeIntersector.hxx>
#include <gp_Lin.hxx>

static gp_Pnt read_point(const json& values) {
  if (!values.is_array() || values.size()!=3) throw std::runtime_error("坐标有误。");
  for (const auto& x:values)
    if (!x.is_number() || !std::isfinite(x.get<double>())) throw std::runtime_error("坐标有误。");
  return gp_Pnt(values[0].get<double>(),values[1].get<double>(),values[2].get<double>());
}

static json face_at(IntCurvesFace_ShapeIntersector& query, const json& line) {
  gp_Pnt start=read_point(line.at(0)), end=read_point(line.at(1));
  const gp_Vec ray(start,end);
  if(ray.Magnitude()<1e-9) return nullptr;
  query.PerformNearest(gp_Lin(start,gp_Dir(ray)),0,ray.Magnitude());
  if (!query.IsDone() || query.NbPnt()<1) return nullptr;
  auto face=query.Face(1);
  auto hit=query.Pnt(1);
  BRepAdaptor_Surface surf(face,true);
  GProp_GProps props;
  BRepGProp::SurfaceProperties(face,props);
  json data={{"point",point(hit)},{"area",rounded(props.Mass())},{"kind","surface"}};
  if (surf.GetType()==GeomAbs_Plane) {
    auto dir=surf.Plane().Axis().Direction();
    if (face.Orientation()==TopAbs_REVERSED) dir.Reverse();
    data["normal"]=point(gp_Pnt(dir.XYZ()));
    data["kind"]="plane";
    for(int i=1;i<=3;++i) if (std::abs(dir.Coord(i))>.99999999) {
      data["face"]=std::string(dir.Coord(i)>0?"+":"-")+"XYZ"[i-1];
      data["plane"]=rounded(hit.Coord(i));
    }
  } else if (surf.GetType()==GeomAbs_Cylinder) {
    const auto cylinder=surf.Cylinder();
    data["kind"]="cylinder";
    data["diameter"]=rounded(2*cylinder.Radius());
    data["axis"]=point(gp_Pnt(cylinder.Axis().Direction().XYZ()));
  }
  return data;
}

static void probe(const TopoDS_Shape& shape,const std::string& mesh) {
  auto info=inspect_shape(shape)["metrics"];
  if(info["faceCount"].get<int>()>20000)
    throw std::runtime_error("此模型面数较多，请先用部件列表单独导出需要测量的实体。");
  save_stl(shape,mesh);
  TopTools_IndexedMapOfShape points;
  TopExp::MapShapes(shape,TopAbs_VERTEX,points);
  auto vertices=json::array();
  if(points.Extent()<=10000) {
    for (int i=1;i<=points.Extent();++i)
      vertices.push_back(point(BRep_Tool::Pnt(TopoDS::Vertex(points(i)))));
  }
  IntCurvesFace_ShapeIntersector query;
  query.Load(shape,1e-7);
  std::cout << json{{"metrics",info},{"vertices",vertices}}.dump() << std::endl;
  std::string line;
  while(std::getline(std::cin,line)) {
    try {
      if (line.size()>2048) throw std::runtime_error("请求过长。");
      std::cout << face_at(query,json::parse(line)).dump() << std::endl;
    } catch (const Standard_Failure&) {
      std::cout << "null" << std::endl;
    } catch (const std::exception&) {
      std::cout << "null" << std::endl;
    }
  }
}
