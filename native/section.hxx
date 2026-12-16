// Cross sections are intersected with the B-Rep before curves are sampled.
// Measurements use OCCT integrals, never the display polylines.
#include <BRepTools_WireExplorer.hxx>
#include <TopoDS_Wire.hxx>
#include <gp_Pln.hxx>

static json section_loops(const TopoDS_Face& face,int u,int v,double tol,int& count) {
  json loops=json::array();
  for (TopExp_Explorer w(face,TopAbs_WIRE);w.More();w.Next()) {
    json loop=json::array();
    auto add=[&](gp_Pnt p) {
      if (!std::isfinite(p.Coord(u+1)) || !std::isfinite(p.Coord(v+1)) || ++count>160000)
        throw std::runtime_error("截面轮廓过于复杂，可先选择部分实体。");
      json pt={rounded(p.Coord(u+1)),rounded(p.Coord(v+1))};
      if (loop.empty() || pt!=loop.back()) loop.push_back(pt);
    };
    const auto& wire=TopoDS::Wire(w.Current());
    int visited=0;
    for (BRepTools_WireExplorer e(wire,face);e.More();e.Next()) {
      ++visited;
      const auto& edge=e.Current();
      if (BRep_Tool::Degenerated(edge)) continue;
      BRepAdaptor_Curve c(edge);
      bool reversed=(edge.Orientation()==TopAbs_REVERSED);
      if (c.GetType()==GeomAbs_Line) {
        add(c.Value(reversed?c.LastParameter():c.FirstParameter()));
        add(c.Value(reversed?c.FirstParameter():c.LastParameter()));
      } else {
        GCPnts_QuasiUniformDeflection pts(c,tol,GeomAbs_C0);
        if (!pts.IsDone() || pts.NbPoints()<2)
          throw std::runtime_error("截面曲线采样失败，请换一个剖切位置。");
        for (int k=1;k<=pts.NbPoints();++k) add(pts.Value(reversed?pts.NbPoints()+1-k:k));
      }
    }
    for (TopExp_Explorer it(wire,TopAbs_EDGE);it.More();it.Next()) --visited;
    if (visited!=0 || loop.size()<3)
      throw std::runtime_error("截面未形成完整轮廓，请避开相切位置。");
    if (loop.front()==loop.back()) loop.erase(loop.end()-1);
    if (loop.size()<3) throw std::runtime_error("截面局部过小，请调整剖切位置。");
    loops.push_back(std::move(loop));
  }
  if (loops.empty()) throw std::runtime_error("截面为空。");
  return loops;
}

static json section_at(const TopoDS_Shape& shape,const json& spec) {
  const auto bodies=bodies_of(shape);
  const auto& ids=spec.at("ids");
  const auto axis=spec.at("axis").get<std::string>();
  const int n=axis=="X"?0:axis=="Y"?1:axis=="Z"?2:-1;
  if (n<0 || !spec.contains("value") || !ids.is_array() || ids.empty() || ids.size()>2000)
    throw std::runtime_error("需要选择有效的实体、剖切轴和坐标。");
  const int u=n==0?1:0,v=n==2?1:2;
  const double value=number(spec,"value");
  const gp_Dir dirs[]={gp::DX(),gp::DY(),gp::DZ()};
  auto box=bounds(shape);
  auto coord=[&](const char* key,int i) {return box.at(key).at(i).get<double>();};
  const double span=std::max(coord("size",u),coord("size",v));
  if (value<coord("min",n)-1.e-6 || value>coord("max",n)+1.e-6 || span<=1.e-6 || span>1.e7)
    throw std::runtime_error("坐标不在模型的有效范围内。");
  const double margin=std::max(.1,span*.02);
  const double tol=std::clamp(span/35000.,.00001,.01);
  gp_Pnt origin(0,0,0);
  origin.SetCoord(n+1,value);
  auto normal=dirs[n];
  if (n==1) normal.Reverse();
  const gp_Pln plane(gp_Ax3(origin,normal,dirs[u]));
  auto cut=BRepBuilderAPI_MakeFace(plane,coord("min",u)-margin,coord("max",u)+margin,
                                  coord("min",v)-margin,coord("max",v)+margin).Face();
  json regions=json::array();
  std::set<int> seen;
  int count=0,matched=0;
  double surface=0,length=0;
  gp_XYZ weighted(0,0,0);
  Bnd_Box extent;
  for (const auto& raw:ids) {
    if (!raw.is_number_integer() || raw<1 || raw>bodies.Extent() || !seen.insert(raw.get<int>()).second)
      throw std::runtime_error("实体编号有误或重复。");
    const auto id=raw.get<int>();
    const auto& part=bodies(id);
    auto bounds3=bounds(part);
    if (value<bounds3["min"][n].get<double>()-1.e-6 || value>bounds3["max"][n].get<double>()+1.e-6)
      continue;
    if (++matched>200) throw std::runtime_error("剖面涉及超过 200 个实体，请减小选区。");
    if (!BRepCheck_Analyzer(part).IsValid()) throw std::runtime_error("存在无效实体，不能可靠地取得截面。");
    BRepAlgoAPI_Common op(part,cut);
    if (!op.IsDone() || op.HasErrors() || op.Shape().IsNull())
      throw std::runtime_error("截面求交失败，请尝试其他位置。");
    TopTools_IndexedMapOfShape faces;
    TopExp::MapShapes(op.Shape(),TopAbs_FACE,faces);
    for (int i=1;i<=faces.Extent();++i) {
      const auto& face=TopoDS::Face(faces(i));
      if (!BRepCheck_Analyzer(face).IsValid()) throw std::runtime_error("求交产生无效截面，请调整剖切位置。");
      GProp_GProps area,outline;
      BRepGProp::SurfaceProperties(face,area,1.e-8);
      BRepGProp::LinearProperties(face,outline);
      const double a=area.Mass(),l=outline.Mass();
      if (a<=1.e-10 || !std::isfinite(a) || l<=0 || !std::isfinite(l))
        throw std::runtime_error("截面局部退化，请避开相切位置。");
      BRepBndLib::AddOptimal(face,extent,false,false);
      regions.push_back({{"id",id},{"area",rounded(a)},{"length",rounded(l)},
                         {"center",point(area.CentreOfMass())},{"loops",section_loops(face,u,v,tol,count)}});
      surface+=a;
      length+=l;
      weighted+=area.CentreOfMass().XYZ()*a;
    }
  }
  if (regions.empty() || surface<=1.e-8) throw std::runtime_error("此位置没有截到实体。请移动剖面或切换方向。");
  const auto lo=extent.CornerMin(),hi=extent.CornerMax();
  return {{"axis",axis},{"value",rounded(value)},{"area",rounded(surface)},{"length",rounded(length)},
          {"center",point(gp_Pnt(weighted/surface))},{"u",u},{"v",v},{"tolerance",tol},
          {"min",{rounded(lo.Coord(u+1)),rounded(lo.Coord(v+1))}},
          {"max",{rounded(hi.Coord(u+1)),rounded(hi.Coord(v+1))}},
          {"regions",std::move(regions)}};
}
