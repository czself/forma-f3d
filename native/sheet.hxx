// Constant-width bent sheet. The profile contains tangent lines and true arcs,
// not a faceted approximation of a bend. Geometry in millimetres.
#include <BRepAlgoAPI_Check.hxx>
#include <BRepBuilderAPI_MakeEdge.hxx>
#include <BRepBuilderAPI_MakeFace.hxx>
#include <BRepBuilderAPI_MakeWire.hxx>
#include <BRepPrimAPI_MakePrism.hxx>
#include <GC_MakeArcOfCircle.hxx>
#include <TopExp_Explorer.hxx>

namespace folded {
static gp_Pnt point(const json& coords) {
  if(!coords.is_array() || coords.size()!=2)
    throw std::runtime_error("折弯截面坐标不完整。");
  double x=coords[0].get<double>(),z=coords[1].get<double>();
  if(!std::isfinite(x) || !std::isfinite(z) || std::max(std::abs(x),std::abs(z))>100000.)
    throw std::runtime_error("折弯截面坐标异常。");
  return {x,0,z};
}

static TopoDS_Shape cutter(const json& item,double t) {
  const double d=dimension(item,"diameter"), travel=number(item,"travel"),y=number(item,"y");
  if (d<.1 || d>3000 || travel<0 || travel>4000)
    throw std::runtime_error("请核对直孔及长圆孔尺寸。");
  gp_Pnt center=point(item.at("at"));
  center.SetY(y);
  double a=number(item,"direction");
  gp_Vec s(std::cos(a),0,std::sin(a)),w(0,1,0),n=s.Crossed(w);
  center.Translate(n*(-.5*t-.001));
  if(travel<1e-7)
    return BRepPrimAPI_MakeCylinder(gp_Ax2(center,gp_Dir(n)),d/2.,t+.002).Shape();
  if(item.at("alongWidth").get<bool>()) {
    std::swap(s,w);
    w.Reverse();
  }
  gp_Pnt left=center.Translated(s*(-travel*.5)),right=center.Translated(s*(travel*.5));
  const gp_Vec offset=w*(.5*d);
  gp_Pnt aa=left.Translated(offset),bb=right.Translated(offset);
  gp_Pnt cc=right.Translated(-offset),dd=left.Translated(-offset);
  BRepBuilderAPI_MakeWire ring;
  ring.Add(BRepBuilderAPI_MakeEdge(aa,bb).Edge());
  ring.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(bb,right.Translated(s*(.5*d)),cc).Value()).Edge());
  ring.Add(BRepBuilderAPI_MakeEdge(cc,dd).Edge());
  ring.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(dd,left.Translated(s*(-.5*d)),aa).Value()).Edge());
  return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(ring.Wire()).Face(),n*(t+.002)).Shape();
}

static TopoDS_Shape build(const json& data) {
  const json &edges=data.at("profile"),&holes=data.at("holes");
  const double t=dimension(data,"thickness"),w=dimension(data,"width");
  if(t<.1 || t>32 || w>5000 || !edges.is_array() || edges.size()>90 || edges.size()<4 ||
     !holes.is_array() || holes.size()>96)
    throw std::runtime_error("折弯截面或孔的数量超出限制。");
  BRepBuilderAPI_MakeWire wire;
  for (const auto &edge:edges) {
    if(!edge.is_array() || (edge.size()!=2 && edge.size()!=3))
      throw std::runtime_error("折弯截面缺少直线或圆弧。");
    gp_Pnt a=point(edge.front()),b=point(edge.back());
    if(edge.size()==2) wire.Add(BRepBuilderAPI_MakeEdge(a,b).Edge());
    else wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(a,point(edge[1]),b).Value()).Edge());
    if(!wire.IsDone()) throw std::runtime_error("折弯截面没有首尾连接。");
  }
  BRepBuilderAPI_MakeFace section(wire.Wire(),true);
  if(!section.IsDone() || !BRepCheck_Analyzer(section.Face()).IsValid())
    throw std::runtime_error("截面无法闭合。请检查直段、折弯方向或间距。");
  auto shape=BRepPrimAPI_MakePrism(section.Face(),gp_Vec(0,w,0)).Shape();
  if(!BRepAlgoAPI_Check(shape,true,true).IsValid())
    throw std::runtime_error("折弯后出现重叠或自交，请调整直段长度及折角。");
  if(!holes.empty()) {
    TopTools_ListOfShape bases,tools;
    bases.Append(shape);
    for(const auto& hole:holes) tools.Append(cutter(hole,t));
    BRepAlgoAPI_Cut cut;
    cut.SetArguments(bases);
    cut.SetTools(tools);
    cut.SetNonDestructive(true);
    cut.Build();
    if(!cut.IsDone() || cut.HasErrors()) throw std::runtime_error("开孔失败，请检查孔位与边距。");
    shape=cut.Shape();
  }
  const double expected=data.at("volume").get<double>();
  if(!std::isfinite(expected) || expected<=0.)
    throw std::runtime_error("截面体积无效。");
  if(shape.IsNull() || bodies_of(shape).Extent()!=1 || !BRepCheck_Analyzer(shape).IsValid() ||
     std::abs(std::abs(volume_of(shape))-expected)>std::max(1.e-5,expected*1.e-7))
    throw std::runtime_error("折弯实体或开孔体积与截面计算不一致。请检查孔是否重叠或碰到另一段。");
  return shape;
}
}
