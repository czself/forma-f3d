// Store geometric references rather than unstable STEP entity numbers. A replay
// must match exactly one B-rep element. Triangles are for display and picking only.
#include <BRepAdaptor_Curve.hxx>
#include <BRepOffsetAPI_DraftAngle.hxx>
#include <Poly_Triangulation.hxx>
#include <gp_Pln.hxx>

namespace ff_elements {
static bool accepts(const std::string& type) {
  return type=="edge_fillet" || type=="edge_chamfer" || type=="face_shell" || type=="draft" || type=="face_pull";
}

static json reference(const TopoDS_Shape& object) {
  const bool edge=object.ShapeType()==TopAbs_EDGE;
  GProp_GProps props;
  int kind;
  gp_XYZ normal(0,0,0);
  if (edge) {
    const auto e=TopoDS::Edge(object);
    kind=int(BRepAdaptor_Curve(e).GetType());
    BRepGProp::LinearProperties(e,props);
  } else {
    const auto f=TopoDS::Face(object);
    const auto s=BRepAdaptor_Surface(f,true);
    kind=int(s.GetType());
    if (s.GetType()==GeomAbs_Plane) {
      normal=s.Plane().Axis().Direction().XYZ();
      if (f.Orientation()==TopAbs_REVERSED) normal.Reverse();
    }
    BRepGProp::SurfaceProperties(f,props);
  }
  const auto box=bounds(object);
  json result={kind,rounded(props.Mass())};
  for (const auto& group:{point(props.CentreOfMass()),box.at("min"),box.at("max"),point(gp_Pnt(normal))})
    for (const auto& n:group) result.push_back(n);
  return result;
}

static TopTools_IndexedMapOfShape elements(const TopoDS_Shape& shape,bool edge) {
  TopTools_IndexedMapOfShape map;
  TopExp::MapShapes(shape,edge?TopAbs_EDGE:TopAbs_FACE,map);
  if (map.Extent()>(edge?2400:800)) throw std::runtime_error("零件过于复杂，请先简化再选边或选面。");
  return map;
}
} // namespace ff_elements

static json feature_elements(const TopoDS_Shape& shape) {
  if (solid_count(shape)!=1) throw std::runtime_error("请先打开单实体零件。");
  const auto faces=ff_elements::elements(shape,false);
  const auto edges=ff_elements::elements(shape,true);
  auto result=bounds(shape);
  result["edges"]=json::array();
  result["faces"]=json::array();
  BRepMesh_IncrementalMesh mesh(shape,.08,false,.24,false);
  if (!mesh.IsDone()) throw std::runtime_error("无法生成选边预览。");
  int count=0;
  for (int i=1;i<=faces.Extent();++i) {
    const auto face=TopoDS::Face(faces(i));
    TopLoc_Location loc;
    const auto tri=BRep_Tool::Triangulation(face,loc);
    if (tri.IsNull() || !tri->NbTriangles() || (count+=tri->NbTriangles())>40000)
      throw std::runtime_error("面网格过于复杂，请先简化零件。");
    json vertices=json::array(),triangles=json::array();
    for (int j=1;j<=tri->NbNodes();++j)
      vertices.push_back(point(tri->Node(j).Transformed(loc.Transformation())));
    for (int j=1;j<=tri->NbTriangles();++j) {
      int a,b,c;
      tri->Triangle(j).Get(a,b,c);
      if (face.Orientation()==TopAbs_REVERSED) std::swap(b,c);
      triangles.push_back({a-1,b-1,c-1});
    }
    result["faces"].push_back({{"ref",ff_elements::reference(face)},{"points",vertices},{"tri",triangles}});
  }
  for (int i=1;i<=edges.Extent();++i) {
    const auto edge=TopoDS::Edge(edges(i));
    if (BRep_Tool::Degenerated(edge)) continue;
    const BRepAdaptor_Curve curve(edge);
    const auto lo=curve.FirstParameter(),hi=curve.LastParameter();
    const int n=curve.GetType()==GeomAbs_Line ? 1 : 48;
    json samples=json::array();
    for (int j=0;j<=n;++j) samples.push_back(point(curve.Value(lo+(hi-lo)*j/n)));
    result["edges"].push_back({{"ref",ff_elements::reference(edge)},{"points",samples}});
  }
  return result;
}

namespace ff_elements {
static std::vector<TopoDS_Shape> locate(const TopoDS_Shape& shape,bool edge,const json& refs) {
  if (!refs.is_array() || refs.empty() || refs.size()>24)
    throw std::runtime_error("请在零件上选择 1 到 24 处。");
  const auto map=elements(shape,edge);
  std::vector<int> matches(refs.size(),0);
  for (const auto& ref:refs) {
    if (!ref.is_array() || ref.size()!=14)
      throw std::runtime_error("几何引用无效，请重新点选。");
    if (!ref[0].is_number_integer() || ref[0]<0 || ref[0]>32 || !ref[1].is_number() || ref[1]<=0)
      throw std::runtime_error("几何引用的类型或尺寸无效，请重新点选。");
    for (const auto& n:ref)
      if (!n.is_number() || !(std::abs(n.get<double>())<=1.e13))
        throw std::runtime_error("几何引用包含错误的尺寸，请重新点选。");
  }
  for (int i=1;i<=map.Extent();++i) {
    if (edge && BRep_Tool::Degenerated(TopoDS::Edge(map(i)))) continue;
    const auto candidate=reference(map(i));
    for (size_t j=0;j<refs.size();++j) {
      const auto& target=refs[j];
      bool same=true;
      for (size_t m=0;m<target.size();++m) {
        if (std::abs(candidate[m].get<double>()-target[m].get<double>())>(m ? 2.e-5 : 0.)) {
          same=false;
          break;
        }
      }
      if (!same) continue;
      if (matches[j]) throw std::runtime_error("无法区分重合的边或面，请先简化零件。");
      matches[j]=i;
    }
  }
  std::vector<TopoDS_Shape> result;
  TopTools_IndexedMapOfShape seen;
  for (const auto id:matches) {
    if (!id) throw std::runtime_error(edge?"所选边已改变。请打开这项特征重新选边。":"所选面已改变。请打开这项特征重新选面。");
    if (seen.Contains(map(id))) throw std::runtime_error("不能重复选择同一处。");
    seen.Add(map(id));
    result.push_back(map(id));
  }
  return result;
}

template<class Builder>
static TopoDS_Shape finish(Builder& builder,const std::vector<TopoDS_Shape>& edges,double value) {
  for (const auto& item:edges) {
    const auto edge=TopoDS::Edge(item);
    if (!builder.Contour(edge)) builder.Add(value,edge);
    if (!builder.Contour(edge)) throw std::runtime_error("此边不能倒圆或倒角，请避开接缝和相切面。");
  }
  builder.Build();
  if (!builder.IsDone()) throw std::runtime_error("所选边处理失败。请减小尺寸或分步添加。");
  return builder.Shape();
}

static TopoDS_Shape build(const TopoDS_Shape& shape,const WorkPlane& plane,const json& feature,const std::string& type) {
  const bool draft=type=="draft",shell=type=="face_shell",pull=type=="face_pull";
  const bool edge=!draft && !shell && !pull;
  const auto key=edge?"edges":"faces";
  const auto size=draft?"angle":(shell?"thickness":(type=="edge_fillet"?"radius":"distance"));
  for (const auto& item:feature.items()) {
    const auto& k=item.key();
    if (k!="type" && k!=size && k!=key && !(draft && (k=="face" || k=="plane")))
      throw std::runtime_error("选边或选面参数包含无效字段。");
  }
  if (!feature.contains(key)) throw std::runtime_error("请先在零件上点选。");
  auto choices=locate(shape,edge,feature.at(key));
  const double value=(draft || pull)?number(feature,size):dimension(feature,size);
  TopoDS_Shape result;
  if (pull) {
    if (choices.size()!=1 || std::abs(value)<=1.e-6)
      throw std::runtime_error("面推拉每次选择一个平面，位移不能为零。");
    const auto face=TopoDS::Face(choices.front());
    const BRepAdaptor_Surface surface(face,true);
    if (surface.GetType()!=GeomAbs_Plane)
      throw std::runtime_error("面推拉请选择平面，包括斜平面。");
    auto dir=surface.Plane().Axis().Direction();
    if (face.Orientation()==TopAbs_REVERSED) dir.Reverse();
    BRepPrimAPI_MakePrism prism(face,gp_Vec(dir)*value,true);
    if (!prism.IsDone() || solid_count(prism.Shape())!=1)
      throw std::runtime_error("无法沿法线拉伸这个面，请检查轮廓。");
    result=boolean_op(shape,prism.Shape(),value>0.);
    if ((volume_of(result)-volume_of(shape))*(value>0.?1.:-1.)<=1.e-6)
      throw std::runtime_error("面推拉没有产生有效变化，请检查距离和方向。");
  } else if (draft) {
    if (std::abs(value)<.01 || std::abs(value)>45.) throw std::runtime_error("拔模角绝对值应为 0.01° 到 45°。");
    const auto box=bounds(shape);
    const double base=box.at(plane.sign>0?"min":"max").at(plane.n);
    const auto offset=number(feature,"plane",base);
    gp_XYZ dir(0,0,0),p(0,0,0);
    dir.SetCoord(plane.n+1,plane.sign);
    p.SetCoord(plane.n+1,offset);
    const gp_Dir direction(dir);
    const gp_Pln neutral(gp_Pnt(p),direction);
    BRepOffsetAPI_DraftAngle builder(shape);
    for (const auto& item:choices) {
      const auto face=TopoDS::Face(item);
      BRepAdaptor_Surface s(face,true);
      if (s.GetType()==GeomAbs_Plane) {
        if (std::abs(s.Plane().Axis().Direction().Dot(direction))>1.e-7)
          throw std::runtime_error("请选择平行于拔模方向的侧壁，或更改拔模方向。");
      } else if (s.GetType()!=GeomAbs_Cylinder ||
                 std::abs(s.Cylinder().Axis().Direction().Dot(direction))<1.-1.e-8)
        throw std::runtime_error("拔模请选与方向平行的平面或同轴向圆柱面。");
      if (builder.ModifiedFaces().Contains(face)) continue;
      builder.Add(face,direction,value*M_PI/180.,neutral);
      if (!builder.AddDone()) throw std::runtime_error("无法对该面拔模。请检查中性面和拔模方向。");
    }
    builder.Build();
    if (!builder.IsDone()) throw std::runtime_error("拔模失败。请减小角度，或先拔模再加工孔槽。");
    result=builder.Shape();
  } else if (shell) {
    TopTools_ListOfShape openings;
    for (const auto& face:choices) openings.Append(face);
    BRepOffsetAPI_MakeThickSolid builder;
    builder.MakeThickSolidByJoin(shape,openings,-value,1.e-5,BRepOffset_Skin,false,false,GeomAbs_Intersection);
    if (!builder.IsDone()) throw std::runtime_error("抽壳失败。请减少开口面或减小壁厚。");
    result=builder.Shape();
  } else if (type=="edge_fillet") {
    BRepFilletAPI_MakeFillet fillet(shape);
    result=finish(fillet,choices,value);
  } else {
    BRepFilletAPI_MakeChamfer chamfer(shape);
    result=finish(chamfer,choices,value);
  }
  if (result.IsNull() || solid_count(result)!=1 || !BRepCheck_Analyzer(result).IsValid())
    throw std::runtime_error("没有得到有效单实体。请减小尺寸或检查相邻特征。");
  const auto before=volume_of(shape),after=volume_of(result);
  if (!std::isfinite(after) || after<=1.e-6 || (!draft && std::abs(before-after)<1.e-6) || (shell && after>=before))
    throw std::runtime_error("所选位置没有产生有效几何变化。");
  return result;
}
} // namespace ff_elements
