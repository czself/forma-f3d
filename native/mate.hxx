// Analytical datums always come from the numbered STEP copy. Rendering uses a
// triangle-to-face map only to select an index, never to compute a transform.
#pragma once
#include <array>
#include <gp_Pln.hxx>
#include <gp_Vec.hxx>

namespace ff_mate {
constexpr double angular=1.e-7,linear=1.e-5;
const int max_faces=8000;

struct Datum {
  gp_Pnt center;
  gp_Vec axis;
  bool plane;
};

static Datum datum(const TopoDS_Face& face,json* info=nullptr) {
  BRepAdaptor_Surface s(face,true);
  bool plane=s.GetType()==GeomAbs_Plane;
  if (!plane && s.GetType()!=GeomAbs_Cylinder)
    throw std::runtime_error("配合需要选用平面或圆柱面。");
  GProp_GProps props;
  BRepGProp::SurfaceProperties(face,props);
  const double area=props.Mass();
  if (!std::isfinite(area) || area<1.e-8)
    throw std::runtime_error("该面过小，请选择其他面。");
  gp_Pnt p;
  gp_Vec n;
  if (plane) {
    const auto surf=s.Plane();
    n=gp_Vec(surf.Axis().Direction());
    if ((face.Orientation()==TopAbs_REVERSED)==surf.Direct()) n.Reverse();
    p=props.CentreOfMass();
  } else {
    const auto cyl=s.Cylinder();
    double a,b,c,d;
    BRepTools::UVBounds(face,a,b,c,d);
    n=gp_Vec(cyl.Axis().Direction());
    p=cyl.Location().Translated(n*((c+d)*.5));
    // Canonical axis sign for through bores. Split cylinders on the same
    // spindle should not flip the part when selecting the opposite half.
    int k=1;
    for (int i=2;i<=3;++i) if (std::abs(n.Coord(i))>std::abs(n.Coord(k))+1.e-12) k=i;
    if (n.Coord(k)<0) n.Reverse();
    if (info) {
      (*info)["diameter"]=rounded(2*cyl.Radius());
      (*info)["arc"]=rounded(std::min(360.,(b-a)*180./M_PI));
      (*info)["length"]=rounded(d-c);
      (*info)["inner"]=(face.Orientation()==TopAbs_REVERSED)==cyl.Direct();
    }
  }
  for (int i=1;i<=3;++i)
    if (!std::isfinite(p.Coord(i)) || !std::isfinite(n.Coord(i)))
      throw std::runtime_error("配合面坐标无效。");
  if (info) {
    (*info)["kind"]=plane?"plane":"cylinder";
    (*info)["center"]=point(p);
    (*info)["axis"]=point(gp_Pnt(n.XYZ()));
    (*info)["area"]=rounded(area);
  }
  return {p,n,plane};
}

static TopTools_IndexedMapOfShape catalog(const TopoDS_Shape& source) {
  TopTools_IndexedMapOfShape result;
  const auto solids=bodies_of(source);
  for (int i=1;i<=solids.Extent();++i) {
    TopExp::MapShapes(solids(i),TopAbs_FACE,result);
    if (result.Extent()>max_faces)
      throw std::runtime_error("配合面超过 8000 个，请先独立导出所需零件。");
  }
  return result;
}

static const TopoDS_Face& face_at(const TopTools_IndexedMapOfShape& faces,const json& id) {
  if (!id.is_number_integer() || id<1 || id>faces.Extent())
    throw std::runtime_error("找不到配合面，请核对参照件并重新选面。");
  return TopoDS::Face(faces(id.get<int>()));
}

static gp_Vec perpendicular(const gp_Vec& unit) {
  int k=1;
  for (int i=2;i<=3;++i) if (std::abs(unit.Coord(i))<std::abs(unit.Coord(k))-1.e-12) k=i;
  gp_Vec v(0,0,0);
  v.SetCoord(k,1.);
  return (v-unit*(v*unit)).Normalized();
}

struct Pair {
  Datum own,other;
  std::string kind;
  double gap;
  bool flip;
  gp_Pnt anchor() const { return other.center.Translated(other.axis*gap); }
  gp_Vec desired() const {
    return ((kind=="plane" || (kind=="center" && own.plane))!=flip) ? -other.axis : other.axis;
  }
};

static void conflict() {
  throw std::runtime_error("配合条件冲突。请核对选面、方向或距离，原装配未变。");
}

// Match an oriented line and then, if available, a second nonparallel
// direction. Remaining constraints must agree to within the angular tolerance.
struct Orientation {
  gp_Trsf pose;
  gp_Vec first;
  int rank=0;
  void align(gp_Vec from,gp_Vec to) {
    if (std::abs(from.Magnitude()-to.Magnitude())>linear) conflict();
    if (from.Magnitude()<linear || to.Magnitude()<linear) return;
    from.Normalize();to.Normalize();
    const auto current=from.Transformed(pose);
    gp_Trsf turn;
    if (rank==0) {
      first=to;
      const auto cross=current.Crossed(to);
      if (cross.Magnitude()>1.e-13)
        turn.SetRotation(gp_Ax1(gp::Origin(),gp_Dir(cross)),std::atan2(cross.Magnitude(),current*to));
      else if (current*to<0)
        turn.SetRotation(gp_Ax1(gp::Origin(),gp_Dir(perpendicular(from).Transformed(pose))),M_PI);
      rank=1;
    } else if (rank==1) {
      const auto u=current-first*(first*current), v=to-first*(first*to);
      if (u.Magnitude()>angular && v.Magnitude()>angular) {
        turn.SetRotation(gp_Ax1(gp::Origin(),gp_Dir(first)),std::atan2(first*u.Crossed(v),u*v));
        rank=2;
      }
    }
    pose.PreMultiply(turn);
    if ((from.Transformed(pose)-to).Magnitude()>angular) conflict();
  }
};

// Normal equations in orthonormal form: add only independent directions and
// choose the closest feasible displacement to the saved seed pose.
struct Translation {
  std::array<gp_Vec,3> fixed;
  gp_Vec shift{0.,0.,0.};
  int rank=0;
  void solve(const gp_Vec& unit,const gp_Vec& delta) {
    auto free=unit;
    for (int i=0;i<rank;++i) free-=fixed[i]*(fixed[i]*free);
    const double length=free.Magnitude();
    if (rank<3 && length>angular) {
      fixed[rank++]=free/length;
      shift+=fixed[rank-1]*((unit*(delta-shift))/length);
    } else if (std::abs(unit*(delta-shift))>linear) conflict();
  }
};

static gp_Pnt pivot(const TopoDS_Shape& source) {
  const auto box=bounds(source);
  auto c=[&](int i){return .5*(box.at("min")[i].get<double>()+box.at("max")[i].get<double>());};
  return gp_Pnt(c(0),c(1),c(2));
}

static gp_Trsf rotation(const json& spec) {
  gp_Trsf pose;
  const gp_Dir axes[]={gp::DX(),gp::DY(),gp::DZ()};
  for (int i=0;i<3;++i) {
    auto val=spec.at("rotation").at(i);
    if (!val.is_number() || std::abs(val.get<double>())>1e6)
      throw std::runtime_error("转角超出范围。");
    gp_Trsf turn;
    turn.SetRotation(gp_Ax1(gp::Origin(),axes[i]),std::remainder(val.get<double>(),360.)*M_PI/180.);
    pose.PreMultiply(turn);
  }
  return pose;
}

static json rotation_rows(const gp_Trsf& pose) {
  auto rows=json::array();
  for(int i=1;i<=3;++i)
    rows.push_back({pose.Value(i,1),pose.Value(i,2),pose.Value(i,3)});
  return rows;
}

static void report_transform(json& out,const gp_Pnt& pivot,const gp_Trsf& pose) {
  out["matrix"]=rotation_rows(pose);
  out["origin"]=point(pivot);
}

using Catalogs=std::map<int,TopTools_IndexedMapOfShape>;

static TopoDS_Shape place(const TopoDS_Shape& source,const json& spec,const json& layout,
    const std::map<int,TopoDS_Shape>& inputs,Catalogs& indices,const std::vector<gp_Trsf>& placed,
    json& report,gp_Trsf& pose) {
  const auto& rules=spec.at("mates");
  if (!rules.is_array() || rules.empty() || rules.size()>6 || spec.at("align")!=json::array({nullptr,nullptr,nullptr}))
    throw std::runtime_error("请用 1 至 6 项面配合，不能同时使用外形对齐。");
  auto read=[&](int asset,const json& id){
    if (!indices.count(asset)) indices.emplace(asset,catalog(inputs.at(asset)));
    return datum(face_at(indices.at(asset),id));
  };
  std::vector<Pair> pairs;
  gp_Trsf base;
  for (const auto& rule:rules) {
    const auto& ref=rule.at("index");
    if (!ref.is_number_integer() || ref<1 || ref>placed.size())
      throw std::runtime_error("配合只能参照前面的零件。");
    int k=ref.get<int>()-1;
    const auto& transform=placed.at(k);
    if (pairs.empty()) base=transform;
    auto own=read(spec.at("asset"),rule.at("own"));
    auto other=read(layout.at(k).at("asset"),rule.at("other"));
    other.center.Transform(transform);
    other.axis.Transform(transform);
    Pair pair{own,other,rule.at("type").get<std::string>(),number(rule,"distance"),rule.at("flip").get<bool>()};
    if (!((pair.kind=="plane" && own.plane && other.plane) ||
          (pair.kind=="axis" && !own.plane && !other.plane && !pair.gap) ||
          (pair.kind=="parallel" && !pair.gap) ||
          (pair.kind=="center" && own.plane==other.plane)))
      throw std::runtime_error("配合类型与所选面不符，请重新选择平面或圆柱面。");
    pairs.push_back(pair);
  }

  const auto P=pivot(source);
  const auto& off=spec.at("offset");
  if (!off.is_array() || off.size()!=3 || !spec.at("rotation").is_array() || spec.at("rotation").size()!=3)
    throw std::runtime_error("面配合初始位置参数错误。");
  for (const auto& x:off)
    if (!x.is_number() || std::abs(x.get<double>())>1e6) throw std::runtime_error("偏移超出范围。");
  const auto origin=P.Translated(gp_Vec(off[0],off[1],off[2])).Transformed(base);
  Orientation orient;
  orient.pose=base*rotation(spec);
  orient.pose.SetTranslationPart(gp_Vec(0,0,0));
  for (const auto& rule:pairs) orient.align(rule.own.axis,rule.desired());
  // Parallel cylindrical pairs or two point constraints can remove the last
  // free angular DOF even though their axes alone cannot determine a rotation.
  for (size_t i=0;i<pairs.size();++i) for (size_t j=0;j<i;++j) {
    const auto& a=pairs[i];const auto& b=pairs[j];
    auto constrains=[](const Pair& p){return p.kind=="axis" || p.kind=="center";};
    if (!constrains(a) || !constrains(b)) continue;
    auto from=gp_Vec(a.own.center,b.own.center),to=gp_Vec(a.anchor(),b.anchor());
    if (a.kind=="axis" || b.kind=="axis") {
      if (a.kind==b.kind && a.own.axis.Crossed(b.own.axis).Magnitude()>angular) continue;
      const auto& line=a.kind=="axis"?a:b;
      from-=line.own.axis*(line.own.axis*from);
      to-=line.other.axis*(line.other.axis*to);
    }
    orient.align(from,to);
  }
  auto& R=orient.pose;
  const double spin=number(spec,"spin");
  const auto before_spin=R;
  if (spin) {
    if (orient.rank>1) throw std::runtime_error("多项配合已固定朝向，请将绕轴角设为 0°。");
    gp_Trsf turn;
    turn.SetRotation(gp_Ax1(gp::Origin(),gp_Dir(pairs[0].other.axis)),std::remainder(spin,360.)*M_PI/180.);
    R.PreMultiply(turn);
  }
  R.SetTranslationPart(gp_Vec(P.Transformed(R),origin));
  Translation translation;
  for (const auto& rule:pairs) {
    const auto delta=gp_Vec(rule.own.center.Transformed(R),rule.anchor());
    const auto n=rule.other.axis;
    if (rule.kind=="plane") translation.solve(n,delta);
    if (rule.kind=="axis" || rule.kind=="center") {
      auto t=perpendicular(n);
      translation.solve(t,delta);
      translation.solve(n.Crossed(t),delta);
      if (rule.kind=="center") translation.solve(n,delta);
    }
  }
  pose=R;
  pose.SetTranslationPart(gp_Vec(R.TranslationPart())+translation.shift);
  gp_Vec shift(P,P.Transformed(pose));
  if (!std::isfinite(shift.Magnitude()) || shift.Magnitude()>1.e7)
    throw std::runtime_error("配合位置超出范围，请检查基准和距离。");
  auto residuals=json::array();
  for (const auto& rule:pairs) {
    if ((rule.own.axis.Transformed(pose)-rule.desired()).Magnitude()>angular) conflict();
    const auto delta=gp_Vec(rule.own.center.Transformed(pose),rule.anchor());
    const auto n=rule.other.axis;
    double error=rule.kind=="axis" ? n.Crossed(delta).Magnitude() :
                 rule.kind=="plane" ? std::abs(n*delta) :
                 rule.kind=="center" ? delta.Magnitude() : 0.;
    if (!std::isfinite(error) || error>linear) conflict();
    residuals.push_back(rounded(error));
  }
  auto result=BRepBuilderAPI_Transform(source,pose,true).Shape();
  report=bounds(result);
  report_transform(report,P,pose);
  // When a different datum is chosen in the editor, preserve the resolved
  // orientation without applying the previous spin a second time.
  if (spin) report["unspun"]=rotation_rows(before_spin);
  report["shift"]={rounded(shift.X()),rounded(shift.Y()),rounded(shift.Z())};
  report["constraints"]={{"errors",residuals},{"freeTranslation",3-translation.rank},
                         {"freeSpin",orient.rank==1}};
  return result;
}
} // ff_mate

static json mate_faces(const TopoDS_Shape& source,const std::string& mesh) {
  using namespace ff_mate;
  auto faces=catalog(source);
  json list=json::array(),spans=json::array();
  std::set<int> available;
  for (int i=1;i<=faces.Extent();++i) {
    const auto& face=TopoDS::Face(faces(i));
    BRepAdaptor_Surface s(face,true);
    if (s.GetType()!=GeomAbs_Plane && s.GetType()!=GeomAbs_Cylinder) continue;
    json data={{"id",i}};
    // Tiny slivers in imported STEP files should not disable all other faces.
    try { datum(face,&data); }
    catch (const std::runtime_error&) { continue; }
    list.push_back(data);
    available.insert(i);
  }
  if (!mesh.empty()) {
    write_pick_mesh(source,mesh);
    const auto bodies=bodies_of(source);
    for (int i=1;i<=bodies.Extent();++i) {
      json body=json::array();
      for (TopExp_Explorer it(bodies(i),TopAbs_FACE);it.More();it.Next()) {
        const auto& face=TopoDS::Face(it.Current());
        int id=faces.FindIndex(face);
        TopLoc_Location loc;
        auto tri=BRep_Tool::Triangulation(face,loc);
        if (tri.IsNull() || !id) throw std::runtime_error("三角面与实体无法对应。");
        body.push_back({available.count(id)?id:0,tri->NbTriangles()});
      }
      spans.push_back(body);
    }
  }
  return {{"faces",list},{"spans",spans},{"unit","mm"},{"faceCount",faces.Extent()}};
}
