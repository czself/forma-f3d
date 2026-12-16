// Orthographic STEP views with hidden-line removal on the B-rep. Curves are
// sampled only after visibility has been resolved, for the vector PDF output.
#include <BRepAdaptor_Curve.hxx>
#include <GCPnts_QuasiUniformDeflection.hxx>
#include <HLRAlgo_Projector.hxx>
#include <HLRBRep_Algo.hxx>
#include <HLRBRep_HLRToShape.hxx>
#include <TopExp_Explorer.hxx>
#include <gp_Ax2.hxx>

static void append_curves(const TopoDS_Shape& edges, double deflection, json& paths, int& count) {
  if (edges.IsNull()) return;
  for (TopExp_Explorer it(edges,TopAbs_EDGE);it.More();it.Next()) {
    const auto& edge=TopoDS::Edge(it.Current());
    if (BRep_Tool::Degenerated(edge)) continue;
    BRepAdaptor_Curve curve(edge);
    const double a=curve.FirstParameter(), b=curve.LastParameter();
    if (!std::isfinite(a) || !std::isfinite(b) || b<=a) continue;
    json path=json::array();
    auto push = [&](const gp_Pnt& p) {
      if (!std::isfinite(p.X()) || !std::isfinite(p.Y()) || ++count>220000)
        throw std::runtime_error("投影线太多，请单独选择一个零件。");
      json xy={rounded(p.X()),rounded(p.Y())};
      if (path.empty() || path.back()!=xy) path.push_back(xy);
    };
    if (curve.GetType()==GeomAbs_Line) {
      push(curve.Value(a)); push(curve.Value(b));
    } else {
      GCPnts_QuasiUniformDeflection pts(curve,deflection,GeomAbs_C0);
      if (!pts.IsDone() || pts.NbPoints()<2) throw std::runtime_error("无法离散投影曲线。");
      for (int i=1;i<=pts.NbPoints();++i) push(pts.Value(i));
    }
    if (path.size()>=2) paths.push_back(std::move(path));
  }
}

static json project_view(const TopoDS_Shape& solid, const gp_Ax2& frame, double deflection, int& count) {
  Handle(HLRBRep_Algo) hlr=new HLRBRep_Algo;
  hlr->Add(solid);
  hlr->Projector(HLRAlgo_Projector(frame));
  hlr->Update();
  hlr->Hide();
  HLRBRep_HLRToShape result(hlr);
  json visible=json::array(), hidden=json::array();
  append_curves(result.VCompound(),deflection,visible,count);
  append_curves(result.OutLineVCompound(),deflection,visible,count);
  append_curves(result.HCompound(),deflection,hidden,count);
  append_curves(result.OutLineHCompound(),deflection,hidden,count);
  if (visible.empty()) throw std::runtime_error("未能识别可见的外轮廓。");
  return {{"visible",std::move(visible)},{"hidden",std::move(hidden)}};
}

static json ortho_views(const TopoDS_Shape& solid) {
  TopTools_IndexedMapOfShape faces;
  TopExp::MapShapes(solid,TopAbs_FACE,faces);
  if (solid_count(solid)!=1 || faces.Extent()>900)
    throw std::runtime_error("三视图支持最多 900 个面的单个 STEP 实体，可先从装配中选出一个零件。");
  auto data=inspect_shape(solid);
  const auto& m=data.at("metrics");
  if (!m.at("valid").get<bool>()) throw std::runtime_error("实体无效，无法生成三视图。");
  const auto size=m.at("size").get<std::vector<double>>();
  const double span=*std::max_element(size.begin(),size.end());
  if (span<=0 || *std::min_element(size.begin(),size.end())<=0)
    throw std::runtime_error("三视图需要有厚度的实体。");
  const double deflection=std::max(1.e-6,span/9000.);
  const gp_Pnt origin(0,0,0);
  int count=0;
  // Third-angle projection. Top is X/Y, front is X/Z, right is Y/Z.
  data["views"]["top"]=project_view(solid,gp_Ax2(origin,gp::DZ(),gp::DX()),deflection,count);
  data["views"]["front"]=project_view(solid,gp_Ax2(origin,gp_Dir(0,-1,0),gp::DX()),deflection,count);
  data["views"]["right"]=project_view(solid,gp_Ax2(origin,gp::DX(),gp::DY()),deflection,count);
  return data;
}
