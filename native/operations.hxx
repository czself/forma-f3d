// Native geometry for round holes, counterbores, slots, rectangular pockets and bosses.
// Input is data only. No design can direct file access or supply executable instructions.
#include <BRepAlgoAPI_Cut.hxx>
#include <BRepAlgoAPI_Fuse.hxx>
#include <BRepBuilderAPI_MakeEdge.hxx>
#include <BRepBuilderAPI_MakeFace.hxx>
#include <BRepBuilderAPI_MakeWire.hxx>
#include <BRepBuilderAPI_Transform.hxx>
#include <BRepFilletAPI_MakeChamfer.hxx>
#include <BRepFilletAPI_MakeFillet.hxx>
#include <BRepMesh_IncrementalMesh.hxx>
#include <BRepPrimAPI_MakeBox.hxx>
#include <BRepPrimAPI_MakeCylinder.hxx>
#include <BRepPrimAPI_MakePrism.hxx>
#include <BRep_Tool.hxx>
#include <GC_MakeArcOfCircle.hxx>
#include <Geom_TrimmedCurve.hxx>
#include <StlAPI_Writer.hxx>
#include <TopoDS_Edge.hxx>
#include <TopoDS_Vertex.hxx>
#include <gp_Ax2.hxx>
#include <gp_Trsf.hxx>

static double number(const json& object, const char* key, double fallback = 0.) {
  if (!object.contains(key)) return fallback;
  const auto& v = object.at(key);
  if (!v.is_number() || !std::isfinite(v.get<double>()) || std::abs(v.get<double>())>1e6)
    throw std::runtime_error("尺寸必须是有效的毫米数。");
  return v.get<double>();
}

static double dimension(const json& object, const char* key) {
  double value = number(object,key);
  if (value <= 1e-6) throw std::runtime_error(std::string("缺少正数尺寸 ")+key);
  return value;
}

static double volume_of(const TopoDS_Shape& shape) {
  GProp_GProps properties;
  BRepGProp::VolumeProperties(shape, properties);
  return properties.Mass();
}

static int solid_count(const TopoDS_Shape& shape) {
  TopTools_IndexedMapOfShape solids;
  TopExp::MapShapes(shape, TopAbs_SOLID, solids);
  return solids.Extent();
}

static TopoDS_Shape plate(double x, double y, double z0, double width, double height,
                         double depth, double radius=0, double chamfer=0, bool circle=false) {
  if (depth<=0 || width<=0 || height<=0 || radius<0 || chamfer<0 || chamfer>=depth ||
      radius>=std::min(width,height)/2) throw std::runtime_error("板件尺寸或圆角、倒角超出范围。");
  TopoDS_Shape solid;
  if (circle) {
    solid = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x,y,z0),gp::DZ()),width/2,depth).Shape();
  } else {
    solid = BRepPrimAPI_MakeBox(gp_Pnt(x-width/2,y-height/2,z0),width,height,depth).Shape();
    if (radius>0) {
      BRepFilletAPI_MakeFillet fillet(solid);
      TopTools_IndexedMapOfShape edges;
      TopExp::MapShapes(solid,TopAbs_EDGE,edges);
      for (int i=1;i<=edges.Extent();++i) {
        auto e = TopoDS::Edge(edges(i));
        if (std::abs(BRep_Tool::Pnt(TopExp::FirstVertex(e)).Z()-
                     BRep_Tool::Pnt(TopExp::LastVertex(e)).Z()) > depth*.9) fillet.Add(radius,e);
      }
      fillet.Build();
      if (!fillet.IsDone()) throw std::runtime_error("四角圆角生成失败。");
      solid=fillet.Shape();
    }
  }
  if (chamfer>0) {
    BRepFilletAPI_MakeChamfer cut(solid);
    TopTools_IndexedMapOfShape edges;
    TopExp::MapShapes(solid,TopAbs_EDGE,edges);
    for (int i=1;i<=edges.Extent();++i) {
      auto e=TopoDS::Edge(edges(i));
      auto top = [=](const TopoDS_Vertex& v) {return std::abs(BRep_Tool::Pnt(v).Z()-(z0+depth))<1e-6;};
      if (top(TopExp::FirstVertex(e)) && top(TopExp::LastVertex(e))) {
        cut.Add(chamfer,e);
        if (radius || circle) break;  // Tangent edges share the chamfer.
      }
    }
    cut.Build();
    if (!cut.IsDone()) throw std::runtime_error("顶边倒角生成失败。");
    solid=cut.Shape();
  }
  return solid;
}

static TopoDS_Shape capsule(double x,double y,double z,double diameter,double length,double angle,double height) {
  const double r=diameter/2, half=(length-diameter)/2;
  if (half<=0 || r<=0 || height<=0) throw std::runtime_error("槽总长必须大于槽宽。");
  const double a=angle*M_PI/180.;
  const auto pos=[&](double u,double v) {return gp_Pnt(x+u*std::cos(a)-v*std::sin(a),
                                                        y+u*std::sin(a)+v*std::cos(a),z);};
  const auto a1=pos(-half,-r), b1=pos(half,-r), c1=pos(half,r), d1=pos(-half,r);
  BRepBuilderAPI_MakeWire loop;
  loop.Add(BRepBuilderAPI_MakeEdge(a1,b1));
  loop.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(b1,pos(half+r,0),c1).Value()));
  loop.Add(BRepBuilderAPI_MakeEdge(c1,d1));
  loop.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(d1,pos(-half-r,0),a1).Value()));
  const auto face=BRepBuilderAPI_MakeFace(loop.Wire());
  return BRepPrimAPI_MakePrism(face.Face(),gp_Vec(0,0,height)).Shape();
}

static TopoDS_Shape boolean_op(const TopoDS_Shape& source, const TopoDS_Shape& tool, bool add) {
  TopoDS_Shape result;
  if (add) {
    BRepAlgoAPI_Fuse fuse(source,tool);
    if (!fuse.IsDone() || fuse.HasErrors()) throw std::runtime_error("凸台合并失败。");
    result=fuse.Shape();
  } else {
    BRepAlgoAPI_Cut cut(source,tool);
    if (!cut.IsDone() || cut.HasErrors()) throw std::runtime_error("切除运算失败。");
    result=cut.Shape();
  }
  if (result.IsNull() || solid_count(result)!=1)
    throw std::runtime_error("操作后需要保留一个连通实体，请检查特征位置。");
  return result;
}

// The two in-plane coordinates are always world coordinates. The face specifies
// the outward axis. Reflections let x/y/z retain their positive world directions.
struct WorkPlane {
  int u, v, n, sign;
  const char *uName, *vName;
  static WorkPlane from(const std::string& key) {
    if (key == "+Z" || key == "-Z") return {0,1,2,key[0]=='+'?1:-1,"x","y"};
    if (key == "+X" || key == "-X") return {1,2,0,key[0]=='+'?1:-1,"y","z"};
    if (key == "+Y" || key == "-Y") return {0,2,1,key[0]=='+'?1:-1,"x","z"};
    throw std::runtime_error("基准面请选择 +X、-X、+Y、-Y、+Z 或 -Z。");
  }
  TopoDS_Shape place(const TopoDS_Shape& shape) const {
    if(n==2 && sign==1) return shape;
    double m[3][3]={};
    m[u][0]=1; m[v][1]=1; m[n][2]=sign;
    gp_Trsf t;
    t.SetValues(m[0][0],m[0][1],m[0][2],0,m[1][0],m[1][1],m[1][2],0,m[2][0],m[2][1],m[2][2],0);
    return BRepBuilderAPI_Transform(shape,t,true).Shape();
  }
};

#include "finish.hxx"
#include "feature_profiles.hxx"
#include "feature_elements.hxx"

static TopoDS_Shape machine(const TopoDS_Shape& original, const json& features, bool native_part=false) {
  if (!features.is_array() || features.size()>(native_part?256u:64u))
    throw std::runtime_error("特征数量过多。");
  if (!native_part && (features.empty() || solid_count(original)!=1))
    throw std::runtime_error("请指定至少一个操作，并选择单实体 STEP。");
  auto shape=original;
  const auto box=bounds(original);
  double volume=native_part?0:volume_of(shape);
  for (const auto& feature : features) {
    if (!feature.is_object()) throw std::runtime_error("特征数据有误。");
    const auto plane=WorkPlane::from(native_part?"+Z":feature.value("face","+Z"));
    const auto u=plane.uName, v=plane.vName;
    const double x=number(feature,u),y=number(feature,v),d=number(feature,"depth");
    const double outerLimit=plane.sign*box[plane.sign>0?"max":"min"][plane.n].get<double>();
    const double base=plane.sign*box[plane.sign>0?"min":"max"][plane.n].get<double>();
    const bool explicitPlane=!native_part && feature.contains("plane");
    double top=explicitPlane?plane.sign*number(feature,"plane"):outerLimit;
    std::string type=native_part?(number(feature,"length") ? "slot" : "hole"):feature.at("type").get<std::string>();
    if (!native_part && (type=="fillet" || type=="chamfer" || type=="shell")) {
      shape=finish_solid(shape,plane,feature,type);
      volume=volume_of(shape);
      continue;
    }
    if (!native_part && ff_elements::accepts(type)) {
      try {
        shape=ff_elements::build(shape,plane,feature,type);
      } catch (const Standard_Failure&) {
        throw std::runtime_error("边或面处理失败，请检查选择并减小尺寸。");
      }
      volume=volume_of(shape);
      continue;
    }
    if (!native_part && ff_profile::accepts(type)) {
      try {
        shape=ff_profile::build(shape,plane,feature,top,base);
      } catch(const Standard_Failure&) {
        throw std::runtime_error("轮廓计算失败，请检查截面、位置和转角。");
      }
      volume=volume_of(shape);
      continue;
    }
    const bool add=type=="boss" || type=="pad";
    auto current=box;
    if (!native_part) {
      if (!feature.contains(u) || !feature.contains(v) || !feature.contains("depth"))
        throw std::runtime_error(std::string("此方向操作需指定坐标 ")+u+"、"+v+" 和深度 depth。");
      for (auto& item : feature.items()) {
        const auto& k=item.key();
        if (k=="type" || k==u || k==v || k=="depth" || k=="face" || k=="plane" ||
            (k=="diameter" && (type=="hole" || type=="slot" || type=="boss")) ||
            (type=="slot" && (k=="length" || k=="angle")) ||
            (type=="hole" && (k=="counterbore" || k=="counter_depth")) ||
            ((type=="pocket" || type=="pad") && (k=="width" || k=="height" || k=="corner"))) continue;
        throw std::runtime_error("操作包含不支持的字段，请按规定的操作格式返回。");
      }
      // A through cut must also cross any bosses created earlier in the same request.
      if (!add && !d) {
        current=bounds(shape);
        if (!explicitPlane) top=plane.sign*current[plane.sign>0?"max":"min"][plane.n].get<double>();
      }
    }
    const double depth=top-base;
    if (depth<=1e-6 || d<0 || (add && d<=0) || (!add && d>=depth))
      throw std::runtime_error("凸台高度须为正，切除深度须小于剩余厚度，贯穿请填 0。");
    if (type!="hole" && type!="slot" && type!="pocket" && type!="boss" && type!="pad")
      throw std::runtime_error("未知的 STEP 加工操作。");
    const double eps=std::min(1.,.05*depth);
    double z0=add?top:(d>0?top-d:base-eps);
    if (!native_part && !add && !d) {
      z0=plane.sign*current[plane.sign>0?"min":"max"][plane.n].get<double>()-eps;
    }
    const double height=add?d:top+eps-z0;
    TopoDS_Shape tool;
    if (type=="pocket" || type=="pad") {
      tool=plate(x,y,z0,dimension(feature,"width"),dimension(feature,"height"),height,number(feature,"corner"));
    } else if (type=="slot") {
      tool=capsule(x,y,z0,dimension(feature,"diameter"),dimension(feature,"length"),number(feature,"angle"),height);
    } else {
      const double diameter=dimension(feature,"diameter");
      tool=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x,y,z0),gp::DZ()),diameter/2,height).Shape();
    }
    shape=boolean_op(shape,plane.place(tool),add);
    if (type=="hole" && (number(feature,"counterbore") || number(feature,"counter_depth"))) {
      double outer=dimension(feature,"counterbore"), cd=dimension(feature,"counter_depth");
      if (outer<=dimension(feature,"diameter") || cd>=(d>0?d:depth))
        throw std::runtime_error("沉孔直径和深度不合适。");
      auto head=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x,y,top-cd),gp::DZ()),outer/2,cd+eps).Shape();
      const auto initial=volume_of(shape);
      shape=boolean_op(shape,plane.place(head),false);
      if (!native_part && initial-volume_of(shape)<1e-6)
        throw std::runtime_error("沉孔没有切到实体，请检查基准面和深度。");
    }
    if (!native_part) {
      double next=volume_of(shape);
      if ((add?next-volume:volume-next)<1e-6) throw std::runtime_error("操作没有改变实体，请检查位置和尺寸。");
      volume=next;
    }
  }
  if (!BRepCheck_Analyzer(shape).IsValid()) throw std::runtime_error("加工结果不是有效实体。");
  return shape;
}

static TopoDS_Shape from_part(const json& part) {
  bool circle=part.at("profile")=="circle";
  if (!circle && part.at("profile")!="rectangle") throw std::runtime_error("不支持的轮廓。");
  const auto width=dimension(part,"width");
  auto body=plate(0,0,0,width,circle?width:dimension(part,"height"),dimension(part,"depth"),
    circle?0.:number(part,"corner"),number(part,"edge"),circle);
  return machine(body,part.at("holes"),true);
}

static void save_step(const TopoDS_Shape& shape, const std::string& path) {
  STEPControl_Writer writer;
  Interface_Static::SetCVal("write.step.unit","MM");
  if (writer.Transfer(shape,STEPControl_AsIs)!=IFSelect_RetDone || writer.Write(path.c_str())!=IFSelect_RetDone)
    throw std::runtime_error("STEP 写入失败。");
}

static void save_stl(const TopoDS_Shape& shape, const std::string& path) {
  BRepMesh_IncrementalMesh mesh(shape,.025,false,.075,false);
  if (!mesh.IsDone()) throw std::runtime_error("预览网格生成失败。");
  StlAPI_Writer writer;
  writer.ASCIIMode()=false;
  if (!writer.Write(shape,path.c_str())) throw std::runtime_error("预览 STL 写入失败。");
}

static bool matches(const TopoDS_Shape& source, const json& data) {
  if (solid_count(source)!=1) return false;
  auto other=from_part(data);
  auto box=bounds(source);
  auto lo=box["min"],hi=box["max"];
  gp_Trsf transform;
  transform.SetTranslation(gp_Vec((lo[0].get<double>()+hi[0].get<double>())/2.,
                                 (lo[1].get<double>()+hi[1].get<double>())/2.,lo[2].get<double>()));
  other=BRepBuilderAPI_Transform(other,transform,true).Shape();
  double limit=std::max(.00001,volume_of(source)*.000001);
  if (std::abs(volume_of(source)-volume_of(other))>limit) return false;
  for (int side=0;side<2;++side) {
    BRepAlgoAPI_Cut diff(side?source:other,side?other:source);
    if (!diff.IsDone() || diff.HasErrors() || diff.Shape().IsNull() || std::abs(volume_of(diff.Shape()))>limit)
      return false;
  }
  return true;
}
