// Solid modelling from bounded, planar sketches. The local axes are WorkPlane's
// increasing U, V coordinates, with W positive out of the selected face.
#include <BRepAlgoAPI_Check.hxx>
#include <BRepBuilderAPI_MakePolygon.hxx>
#include <IntCurvesFace_ShapeIntersector.hxx>
#include <gp_Lin.hxx>
#include <BRepOffsetAPI_MakePipe.hxx>
#include <BRepOffsetAPI_ThruSections.hxx>
#include <BRepPrimAPI_MakeRevol.hxx>
#include <gp_Circ.hxx>

namespace ff_profile {
constexpr double tol=1.e-6;
using Error=std::runtime_error;

struct XY {
  double x,y;
  XY operator+(XY p) const {return {x+p.x,y+p.y};}
  XY operator-(XY p) const {return {x-p.x,y-p.y};}
  XY operator*(double s) const {return {x*s,y*s};}
  double cross(XY p) const {return x*p.y-y*p.x;}
  double dot(XY p) const {return x*p.x+y*p.y;}
  double length() const {return std::hypot(x,y);}
  XY unit() const {
    const auto d=length();
    if (d<=tol) throw Error("两个相邻点过近，请合并或移开。");
    return *this*(1/d);
  }
};
using Path=std::vector<XY>;

static double signed_area(const Path& path) {
  double a=0;
  for(size_t i=1;i+1<path.size();++i) a+=(path[i]-path[0]).cross(path[i+1]-path[0]);
  return a/2.;
}

static double segment_gap(XY a,XY b,XY c,XY d) {
  const auto u=b-a,v=d-c;
  const double det=u.cross(v);
  if(std::abs(det)>1.e-14) {
    const auto s=(c-a).cross(v)/det, t=(c-a).cross(u)/det;
    if(s>=0 && s<=1 && t>=0 && t<=1) return 0.;
  }
  const auto gap=[](XY x,XY p,XY dir) {
    const auto t=std::clamp((x-p).dot(dir)/dir.dot(dir),0.,1.);
    return (x-(p+dir*t)).length();
  };
  return std::min({gap(a,c,v),gap(b,c,v),gap(c,a,u),gap(d,a,u)});
}

static Path read(const json& data,bool open=false,double clearance=tol) {
  if(!data.is_array() || data.size()<(open?2u:3u) || data.size()>(open?24u:48u))
    throw Error(open?"扫描路径需要 2 至 24 个点。":"闭合轮廓需要 3 至 48 个点，无需重复起点。");
  Path pts;
  for(const auto& p:data) {
    if(!p.is_array() || p.size()!=2 || !p[0].is_number() || !p[1].is_number())
      throw Error("每个点需要两个毫米数。");
    const XY point{p[0].get<double>(),p[1].get<double>()};
    if(!std::isfinite(point.x) || !std::isfinite(point.y) ||
       std::max(std::abs(point.x),std::abs(point.y))>1.e6)
      throw Error("点坐标超出有效范围。");
    for(const auto other:pts)
      if((point-other).length()<=tol) throw Error("轮廓不接受重复点，请移除末尾重复的起点。");
    pts.push_back(point);
  }
  const auto n=pts.size(),edges=open?n-1:n;
  for(size_t i=0;i<edges;++i) {
    const auto a=pts[i], b=pts[(i+1)%n];
    if(i || !open) {
      const auto dir=(a-pts[(i+n-1)%n]).unit(),next=(b-a).unit();
      if(std::abs(dir.cross(next))<1.e-8) throw Error("折线中存在共线或折返的边，请删除多余点。");
    }
    for(size_t j=i+2;j<edges;++j) {
      if(!open && i==0 && j==n-1) continue;
      if(segment_gap(a,b,pts[j],pts[(j+1)%n])<=clearance)
        throw Error(open?"扫描路径交叉或间距小于截面直径。":"轮廓边之间交叉、相切或过近。");
    }
  }
  if(!open && std::abs(signed_area(pts))<tol) throw Error("截面面积过小。");
  return pts;
}

template<class Position>
static TopoDS_Wire closed(const Path& pts,Position point) {
  BRepBuilderAPI_MakePolygon loop;
  for(const auto& p:pts) loop.Add(point(p));
  loop.Close();
  if(!loop.IsDone()) throw Error("无法闭合截面。");
  return loop.Wire();
}

static TopoDS_Face cap(const TopoDS_Wire& wire) {
  BRepBuilderAPI_MakeFace make(wire,true);
  if(!make.IsDone() || !BRepCheck_Analyzer(make.Face()).IsValid())
    throw Error("截面不是有效的平面闭合轮廓。");
  return make.Face();
}

template<class Position>
static TopoDS_Wire bent_path(const Path& pts,double radius,Position point) {
  const size_t n=pts.size();
  if(pts[0].x!=0 || pts[0].y!=0 || pts[1].x!=0 || pts[1].y<=tol)
    throw Error("扫描从 (0,0) 开始，第二点须沿法线，例如 (0,16)。");
  for(const auto& p:pts) if(p.y<0) throw Error("扫描法向距离不可为负。");
  BRepBuilderAPI_MakeWire wire;
  auto prev=pts.front();
  for(size_t i=1;i<n;++i) {
    const auto vertex=pts[i],in=(vertex-pts[i-1]).unit();
    if(i==n-1) {
      if((vertex-prev).dot(in)<=tol) throw Error("末段长度不够容纳弯头。");
      wire.Add(BRepBuilderAPI_MakeEdge(point(prev),point(vertex)));
      break;
    }
    const auto out=(pts[i+1]-vertex).unit();
    const auto angle=std::acos(std::clamp(in.dot(out),-1.,1.));
    const auto reach=radius*std::tan(angle/2.);
    if(!std::isfinite(reach) || reach+tol>=(vertex-prev).dot(in))
      throw Error("直线段不够长，请减小弯曲半径或增大点间距。");
    const auto left=vertex-in*reach, right=vertex+out*reach;
    const auto centre=left+XY{-in.y,in.x}*(in.cross(out)>0?radius:-radius);
    const auto middle=centre+(vertex-centre).unit()*radius;
    wire.Add(BRepBuilderAPI_MakeEdge(point(prev),point(left)));
    GC_MakeArcOfCircle arc(point(left),point(middle),point(right));
    if(!arc.IsDone()) throw Error("无法生成路径圆弧，请检查转角。");
    wire.Add(BRepBuilderAPI_MakeEdge(arc.Value()));
    prev=right;
  }
  if(!wire.IsDone()) throw Error("无法连接扫描路径。");
  return wire.Wire();
}

static bool accepts(const std::string& type) {
  return type=="extrude" || type=="extrude_cut" || type=="loft" || type=="loft_cut" ||
         type=="revolve" || type=="revolve_cut" || type=="sweep" || type=="sweep_cut" ||
         type=="countersink" || type=="rib";
}

// A tall boss elsewhere must not lift the cone into empty space. Probe the lip
// outside the pilot bore so an already drilled hole can also be countersunk.
static double seat_at(const TopoDS_Shape& shape,const WorkPlane& plane,double x,double y,double lip,
                      double start,double floor,bool fixed) {
  IntCurvesFace_ShapeIntersector probe;
  probe.Load(shape,1.e-7);
  gp_XYZ inward(0,0,0);
  inward.SetCoord(plane.n+1,-plane.sign);
  double top=start;
  for (int i=0;i<8;++i) {
    gp_XYZ pos;
    const auto a=i*M_PI/4;
    pos.SetCoord(plane.u+1,x+lip*std::cos(a));
    pos.SetCoord(plane.v+1,y+lip*std::sin(a));
    pos.SetCoord(plane.n+1,plane.sign*(start+1.e-4));
    probe.PerformNearest(gp_Lin(gp_Pnt(pos),gp_Dir(inward)),0.,start-floor+.001);
    if (!probe.IsDone() || !probe.NbPnt()) throw Error("沉头孔口超出材料，请移动孔位或减小大径。");
    const auto face=probe.Face(1);
    const BRepAdaptor_Surface surface(face,true);
    if (surface.GetType()!=GeomAbs_Plane)
      throw Error("沉头孔口需要落在平面上，请调整孔位。");
    double normal=surface.Plane().Axis().Direction().Coord(plane.n+1);
    if (face.Orientation()==TopAbs_REVERSED) normal=-normal;
    const auto hit=probe.Pnt(1).Coord(plane.n+1)*plane.sign;
    if (!fixed && i==0) top=hit;
    if (normal*plane.sign<1.-1.e-9 || std::abs(hit-top)>2.e-5)
      throw Error("沉头孔口未落在同一平面，请调整孔位或基准面。");
  }
  return top;
}

// A centred web starts at the high end. A zero tip gives a triangular gusset;
// equal heights form a straight stiffening wall.
static TopoDS_Shape rib(const TopoDS_Shape& shape,const WorkPlane& plane,const json& feature,double top) {
  const auto u=plane.uName,v=plane.vName;
  for (const auto& item:feature.items()) {
    const auto& key=item.key();
    if (key!="type" && key!="face" && key!="plane" && key!=u && key!=v && key!="depth" &&
        key!="length" && key!="thickness" && key!="angle" && key!="tip")
      throw Error("加强筋参数包含无效字段。");
  }
  if (!feature.contains(u) || !feature.contains(v)) throw Error("请填写筋板起点的两个坐标。");
  const auto x=number(feature,u),y=number(feature,v),angle=number(feature,"angle")*M_PI/180.;
  const auto width=dimension(feature,"thickness"),len=dimension(feature,"length");
  const auto height=dimension(feature,"depth"),tip=number(feature,"tip");
  if (tip<0. || (tip!=0. && tip<=tol) || tip>height)
    throw Error("末端高度请填 0 或不高于起点的正数。");
  const auto c=std::cos(angle),s=std::sin(angle);
  const auto side=[&](XY p){
    return gp_Pnt(x+c*p.x+s*width/2,y+s*p.x-c*width/2,top+p.y);
  };
  Path path={{0,0},{len,0}};
  if (tip>0.) path.push_back({len,tip});
  path.push_back({0,height});
  BRepPrimAPI_MakePrism tool(cap(closed(path,side)),gp_Vec(-s*width,c*width,0.));
  if (!tool.IsDone()) throw Error("加强筋生成失败，请核对尺寸。");
  const auto result=boolean_op(shape,plane.place(tool.Shape()),true);
  if (!(volume_of(result)-volume_of(shape)>tol))
    throw Error("加强筋没有增加材料，请核对位置和高度。");
  return result;
}

static TopoDS_Shape build(const TopoDS_Shape& shape,const WorkPlane& plane,
                          const json& feature,double top,double floor) {
  const auto type=feature.at("type").get<std::string>();
  if (type=="rib") return rib(shape,plane,feature,top);
  const bool add=type=="extrude" || type=="loft" || type=="revolve" || type=="sweep";
  const bool sink=type=="countersink", turn=type=="revolve" || type=="revolve_cut";
  const bool loft=type=="loft" || type=="loft_cut", sweep=type=="sweep" || type=="sweep_cut";
  const bool needDepth=!turn && !sweep;
  const auto u=plane.uName,v=plane.vName;
  for(const auto& item:feature.items()) {
    const auto& k=item.key();
    if(k=="type" || k=="face" || k=="plane" || k==u || k==v ||
       (needDepth && k=="depth") || (!sink && (k=="points" || k=="angle")) ||
       (loft && k=="top_points") || (turn && k=="start") || (sweep && k=="corner") ||
       ((sweep || sink) && k=="diameter") || (sink && (k=="sink_angle" || k=="sink_diameter"))) continue;
    throw Error("轮廓特征包含无效参数。");
  }
  if(!feature.contains(u) || !feature.contains(v) || (needDepth && !feature.contains("depth")) ||
     (!sink && !feature.contains("points")) || (loft && !feature.contains("top_points")))
    throw Error("请填写位置、截面和所需尺寸。");
  const auto depth=number(feature,"depth");
  if(needDepth && (depth<0 || ((add || loft) && depth<=tol)))
    throw Error("拉伸凸台和放样需要正距离，贯穿切除填 0。");
  if(!add) {
    auto box=bounds(shape);
    floor=plane.sign*box[plane.sign>0?"min":"max"][plane.n].get<double>();
    if((!depth || sink) && needDepth && !feature.contains("plane"))
      top=plane.sign*box[plane.sign>0?"max":"min"][plane.n].get<double>();
    if(top-floor<=tol || (depth>0 && depth>=top-floor-tol))
      throw Error("切除超出材料厚度。可用贯穿切除或减小深度。");
  }
  const auto x=number(feature,u),y=number(feature,v),dir=add?1.:-1.;
  if (sink) {
    const auto head=dimension(feature,"sink_diameter")/2.;
    top=seat_at(shape,plane,x,y,head*.999,top,floor,feature.contains("plane"));
    if (top-floor<=tol || (depth>0 && depth>=top-floor-tol))
      throw Error("孔深超出可用材料，请减小深度或用 0 贯穿。");
  }
  const auto a=number(feature,turn?"start":"angle")*M_PI/180.;
  const auto c=std::cos(a),s=std::sin(a);
  const auto radial=[&](XY p) {return gp_Pnt(x+c*p.x,y+s*p.x,top+dir*p.y);};
  const gp_Ax1 axis(gp_Pnt(x,y,top),gp::DZ());
  TopoDS_Shape tool;
  if(sink) {
    const auto r=dimension(feature,"diameter")/2.,head=dimension(feature,"sink_diameter")/2.;
    const double angle=dimension(feature,"sink_angle");
    if(angle<10. || angle>170. || head-r<=tol) throw Error("沉头夹角需为 10° 到 170°，大径需大于直孔径。");
    const auto neck=(head-r)/std::tan(angle*M_PI/360.);
    const auto bottom=depth>0?depth:top-floor;
    if(neck<=tol || neck>=bottom-tol) throw Error("锥面超过孔底，请减小大径或增加孔深。");
    // A single revolved tool avoids internal faces at the cone/cylinder joint.
    const auto section=closed({{0,0},{head,0},{r,neck},{r,bottom},{0,bottom}},radial);
    tool=BRepPrimAPI_MakeRevol(cap(section),axis).Shape();
  } else if(turn) {
    const auto angle=dimension(feature,"angle");
    if(angle>360.) throw Error("旋转量不能超过 360°。");
    const auto pts=read(feature.at("points"));
    bool touches=false;
    for(size_t i=0;i<pts.size();++i) {
      if(pts[i].x<0 || pts[i].y<0) throw Error("半径和距基准面的距离均不能小于零。");
      if(pts[i].y==0 && pts[(i+1)%pts.size()].y==0) touches=true;
    }
    if(!touches) throw Error("旋转截面需有一条边落在基准面上。");
    const auto section=cap(closed(pts,radial));
    if(angle==360.) tool=BRepPrimAPI_MakeRevol(section,axis).Shape();
    else tool=BRepPrimAPI_MakeRevol(section,axis,angle*M_PI/180.).Shape();
  } else if(sweep) {
    const auto r=dimension(feature,"diameter")/2.,radius=number(feature,"corner");
    const auto pts=read(feature.at("points"),true,2*r+tol);
    if(radius<0 || (pts.size()>2 && radius<=r+tol))
      throw Error("弯曲半径需大于圆截面的半径。");
    const auto path=bent_path(pts,radius,radial);
    const auto circle=gp_Circ(gp_Ax2(gp_Pnt(x,y,top),gp::DZ()),r);
    const auto section=cap(BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circle).Edge()).Wire());
    BRepOffsetAPI_MakePipe pipe(path,section);
    if(!pipe.IsDone()) throw Error("扫描没有生成实体。");
    tool=pipe.Shape();
  } else {
    const auto pts=read(feature.at("points"));
    const auto section=[&](const Path& poly,double z){
      return closed(poly,[&](XY p){return gp_Pnt(x+c*p.x-s*p.y,y+s*p.x+c*p.y,z);});
    };
    auto first=section(pts,top);
    if(loft) {
      const auto last=read(feature.at("top_points"));
      if(pts.size()!=last.size() || signed_area(pts)*signed_area(last)<=0)
        throw Error("放样的两个截面需要相同的顶点数和绕行方向。");
      for(size_t i=0;i<pts.size();++i) {
        const auto next=(i+1)%pts.size();
        if((pts[next]-pts[i]).dot(last[next]-last[i])<=0)
          throw Error("放样对应边方向相反，请核对两边的起点及顶点顺序。");
      }
      BRepOffsetAPI_ThruSections join(true,true,1.e-7);
      join.SetMutableInput(false);
      join.CheckCompatibility(false);
      join.AddWire(first);
      join.AddWire(section(last,top+dir*depth));
      join.Build();
      if(!join.IsDone()) throw Error("无法连接放样截面。");
      tool=join.Shape();
    } else {
      tool=BRepPrimAPI_MakePrism(cap(first),gp_Vec(0,0,dir*(depth>0?depth:top-floor))).Shape();
    }
  }
  if(tool.IsNull() || solid_count(tool)!=1 || !BRepCheck_Analyzer(tool).IsValid() || !(volume_of(tool)>tol))
    throw Error("截面未能生成有效的单实体，请检查轮廓顺序与尺寸。");
  if ((sweep || loft) && !BRepAlgoAPI_Check(tool).IsValid())
    throw Error("扫描或放样出现相交，请调整截面、路径或半径。");
  const auto result=boolean_op(shape,plane.place(tool),add);
  const auto change=dir*(volume_of(result)-volume_of(shape));
  if(!(change>tol)) throw Error("特征未改变实体，请检查截面和基准面位置。");
  return result;
}
} // namespace ff_profile
