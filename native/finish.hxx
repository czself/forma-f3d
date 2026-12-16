// Face-based operations use the current B-rep. Never extend a user's selection to inner wires.
#include <BRepOffsetAPI_MakeThickSolid.hxx>
#include <TopTools_ListOfShape.hxx>
#include <TopoDS_Wire.hxx>
#include <BRepTools_WireExplorer.hxx>

static TopoDS_Face end_face(const TopoDS_Shape& shape,const WorkPlane& plane,const json& feature) {
  const auto box=bounds(shape);
  const double position=feature.contains("plane") ? number(feature,"plane") :
    box.at(plane.sign>0 ? "max" : "min").at(plane.n).get<double>();
  TopTools_IndexedMapOfShape faces;
  TopExp::MapShapes(shape,TopAbs_FACE,faces);
  if (faces.Extent()>1500) throw std::runtime_error("面数量太多，请先简化模型。");
  TopoDS_Face selected;
  for (int i=1;i<=faces.Extent();++i) {
    const auto face=TopoDS::Face(faces(i));
    BRepAdaptor_Surface surface(face,true);
    if (surface.GetType()!=GeomAbs_Plane) continue;
    const auto frame=surface.Plane();
    double axis=frame.Axis().Direction().Coord(plane.n+1);
    if (face.Orientation()==TopAbs_REVERSED) axis=-axis;
    if (axis*plane.sign<1.-1e-10 || std::abs(frame.Location().Coord(plane.n+1)-position)>2e-5) continue;
    if (!selected.IsNull())
      throw std::runtime_error("这个位置有多个同向平面。请改用唯一的端面，或调整特征顺序。");
    selected=face;
  }
  if (selected.IsNull()) throw std::runtime_error("未找到指定方向的端面，请核对方向和基准面坐标。");
  return selected;
}

template<class Builder>
static TopoDS_Shape finish_edges(Builder& builder,const TopoDS_Face& target,double value) {
  const auto wire=BRepTools::OuterWire(target);
  if (wire.IsNull()) throw std::runtime_error("选定平面没有外轮廓。");
  TopTools_IndexedMapOfShape edges;
  TopExp::MapShapes(wire,TopAbs_EDGE,edges);
  if (edges.Extent()<1 || edges.Extent()>256) throw std::runtime_error("外轮廓过于复杂。");
  for (int i=1;i<=edges.Extent();++i) {
    const auto edge=TopoDS::Edge(edges(i));
    if (BRep_Tool::Degenerated(edge))
      throw std::runtime_error("外轮廓包含退化边。");
    if (!builder.Contour(edge)) builder.Add(value,edge);
    if (!builder.Contour(edge)) throw std::runtime_error("这条外缘无法倒角或倒圆。");
  }
  builder.Build();
  if (!builder.IsDone()) throw std::runtime_error("外缘处理没有成功，请减小尺寸或更换端面。");
  return builder.Shape();
}

static TopoDS_Shape finish_solid(const TopoDS_Shape& shape,const WorkPlane& plane,const json& feature,
                                  const std::string& type) {
  const std::string param=type=="shell"?"thickness":(type=="fillet"?"radius":"distance");
  for (const auto& item : feature.items()) {
    const auto& k=item.key();
    if (k!="type" && k!="face" && k!="plane" && k!=param)
      throw std::runtime_error("端面特征不接受额外参数。");
  }
  const auto value=dimension(feature,param.c_str());
  const auto target=end_face(shape,plane,feature);
  TopoDS_Shape result;
  if (type=="shell") {
    const auto size=bounds(shape).at("size");
    for (int i=0;i<3;++i)
      if (size.at(i).get<double>()<=value*(i==plane.n?1:2))
        throw std::runtime_error("壁厚超过剩余空间。");
    TopTools_ListOfShape remove;
    remove.Append(target);
    BRepOffsetAPI_MakeThickSolid shell;
    shell.MakeThickSolidByJoin(shape,remove,-value,1.e-5,BRepOffset_Skin,false,false,GeomAbs_Intersection);
    if (!shell.IsDone()) throw std::runtime_error("抽壳失败。请减小壁厚，或将抽壳移到添加孔槽之前。");
    result=shell.Shape();
  } else if (type=="chamfer") {
    BRepFilletAPI_MakeChamfer cut(shape);
    result=finish_edges(cut,target,value);
  } else {
    BRepFilletAPI_MakeFillet fillet(shape);
    result=finish_edges(fillet,target,value);
  }
  if (result.IsNull() || solid_count(result)!=1 || !BRepCheck_Analyzer(result).IsValid())
    throw std::runtime_error("端面特征导致无效实体，请减小尺寸并检查相邻特征。");
  const auto before=volume_of(shape), after=volume_of(result);
  // A concave outside boundary can add volume when rounded, unlike a simple box.
  if (!std::isfinite(after) || after<=1e-6 || std::abs(before-after)<1e-6 ||
      (type=="shell" && after>=before))
    throw std::runtime_error("未得到有效的壁厚或边缘变化。");
  return result;
}
