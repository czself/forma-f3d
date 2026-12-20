// Read an existing STEP file in mm and describe the actual B-Rep locally.
#include <BRepAdaptor_Surface.hxx>
#include <BRepBndLib.hxx>
#include <BRepCheck_Analyzer.hxx>
#include <BRepGProp.hxx>
#include <BRepTools.hxx>
#include <Bnd_Box.hxx>
#include <GProp_GProps.hxx>
#include <GeomAbs_SurfaceType.hxx>
#include <IFSelect_ReturnStatus.hxx>
#include <Interface_Static.hxx>
#include <Message.hxx>
#include <Message_Messenger.hxx>
#include <STEPControl_Reader.hxx>
#include <STEPControl_Writer.hxx>
#include <Standard_Failure.hxx>
#include <TopExp.hxx>
#include <TopTools_IndexedMapOfShape.hxx>
#include <TopoDS.hxx>
#include <TopoDS_Face.hxx>
#include <gp_Cylinder.hxx>
#include <gp_Pnt.hxx>

#include <nlohmann/json.hpp>
#include <algorithm>
#include <cmath>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

using json = nlohmann::json;

static double rounded(double value) { return std::round(value * 1e6) / 1e6; }

static json point(const gp_Pnt& p) {
  return {rounded(p.X()), rounded(p.Y()), rounded(p.Z())};
}

static json bounds(const TopoDS_Shape& shape) {
  Bnd_Box box;
  BRepBndLib::AddOptimal(shape, box, false, false);
  if (box.IsVoid() || box.IsOpen()) throw std::runtime_error("无法读取实体边界。");
  auto lo = box.CornerMin(), hi = box.CornerMax();
  return {{"min", point(lo)}, {"max", point(hi)}, {"size", point(gp_Pnt(hi.XYZ()-lo.XYZ()))}};
}

static TopoDS_Shape read_step(const std::string& path) {
  STEPControl_Reader reader;
  Interface_Static::SetCVal("xstep.cascade.unit", "MM");
  if (reader.ReadFile(path.c_str()) != IFSelect_RetDone || reader.TransferRoots() <= 0)
    throw std::runtime_error("无法打开 STEP 文件，请确认文件包含三维实体。");
  auto shape = reader.OneShape();
  if (shape.IsNull()) throw std::runtime_error("STEP 文件中没有可检查的形状。");
  return shape;
}

static json inertia_tensor(const GProp_GProps& properties) {
  auto matrix=properties.MatrixOfInertia();
  auto rows=json::array();
  for (int i=1;i<=3;++i) {
    auto row=json::array();
    for (int j=1;j<=3;++j) row.push_back(rounded(matrix.Value(i,j)));
    rows.push_back(row);
  }
  return rows;
}

static json inspect_shape(const TopoDS_Shape& shape) {
  TopTools_IndexedMapOfShape solids, faces;
  TopExp::MapShapes(shape, TopAbs_SOLID, solids);
  TopExp::MapShapes(shape, TopAbs_FACE, faces);
  if (!solids.Extent()) throw std::runtime_error("此文件只包含曲线或曲面，未找到实体。");
  if (faces.Extent() > 100000 || solids.Extent() > 2000)
    throw std::runtime_error("大型装配暂不支持实体检查，仍可用 F3D 浏览。");

  auto m = bounds(shape);
  json parts = json::object(), cylinders = json::array();
  double volume = 0., area = 0.;
  gp_XYZ weightedCenter(0,0,0);
  GProp_GProps total;
  bool valid = true;
  for (int i=1; i<=solids.Extent(); ++i) {
    const auto& solid = solids(i);
    GProp_GProps body, skin;
    BRepGProp::VolumeProperties(solid, body);
    BRepGProp::SurfaceProperties(solid, skin);
    bool ok = body.Mass()>0 && BRepCheck_Analyzer(solid).IsValid();
    valid &= ok;
    if (ok) total.Add(body);
    volume += body.Mass();
    weightedCenter += body.CentreOfMass().XYZ()*body.Mass();
    area += skin.Mass();
    auto info = bounds(solid);
    info["volume"] = rounded(body.Mass());
    info["surface_area"] = rounded(skin.Mass());
    info["center"] = point(body.CentreOfMass());
    info["valid"] = ok;
    if (ok) info["inertiaMm5"]=inertia_tensor(body);
    parts["实体 " + std::to_string(i)] = info;
  }
  int planar = 0;
  double outerWall = 0;
  json planes=json::array();
  for (int i=1; i<=faces.Extent(); ++i) {
    const auto& face = TopoDS::Face(faces(i));
    BRepAdaptor_Surface surf(face, true);
    if (surf.GetType() == GeomAbs_Plane) {
      ++planar;
      if (solids.Extent()==1 && faces.Extent()<=2000) {
        auto normal=surf.Plane().Axis().Direction();
        if (face.Orientation()==TopAbs_REVERSED) normal.Reverse();
        for (int axis=0;axis<3;++axis) {
          double along=normal.Coord(axis+1);
          if (std::abs(along)<0.99999999) continue;
          GProp_GProps surface;
          BRepGProp::SurfaceProperties(face,surface);
          if(surface.Mass()<1e-5) continue;
          auto dir=std::string(along>0?"+":"-")+"XYZ"[axis];
          planes.push_back({{"face",dir},{"plane",rounded(surf.Plane().Location().Coord(axis+1))},
                            {"area",rounded(surface.Mass())},{"center",point(surface.CentreOfMass())}});
        }
      }
      // A square-cornered plate has no outer cylinders. The height of a
      // vertical side still identifies a top chamfer. Verify via matches().
      if (solids.Extent()==1 && faces.Extent()<1000 &&
          std::abs(surf.Plane().Axis().Direction().Z())<1e-7) {
        auto wall=bounds(face);
        if (std::abs(wall["min"][2].get<double>()-m["min"][2].get<double>())<1e-5 &&
            (std::abs(wall["min"][0].get<double>()-m["min"][0].get<double>())<1e-5 ||
             std::abs(wall["min"][1].get<double>()-m["min"][1].get<double>())<1e-5))
          outerWall=std::max(outerWall,wall["size"][2].get<double>());
      }
      continue;
    }
    if (surf.GetType() != GeomAbs_Cylinder) continue;
    if (cylinders.size()>=512) { m["cylindersTruncated"]=true; continue; }
    auto cyl = surf.Cylinder();
    auto dir = cyl.Axis().Direction();
    double u0,u1,v0,v1;
    BRepTools::UVBounds(face,u0,u1,v0,v1);
    double length = v1-v0;
    if (!std::isfinite(length) || length < 1e-6) continue;
    std::string axis = "斜向";
    if (std::abs(dir.Z())>0.99999999) axis = "Z";
    else if (std::abs(dir.Y())>0.99999999) axis = "Y";
    else if (std::abs(dir.X())>0.99999999) axis = "X";
    auto centre = cyl.Location().Translated(gp_Vec(dir)*((v0+v1)/2));
    const bool bore = (face.Orientation()==TopAbs_REVERSED) == cyl.Direct();
    double arc = std::min(360., (u1-u0)*180./M_PI);
    auto pos = point(centre);
    bool merged = false;
    for (auto& prior : cylinders) {
      if (axis!="斜向" && prior["axis"]==axis && prior["center"]==pos &&
          prior["diameter"]==rounded(2*cyl.Radius()) && prior["height"]==rounded(length) &&
          prior["kind"]==(bore?"bore":"boss") && prior["arc"].get<double>()+arc<360.0001) {
        prior["arc"] = rounded(prior["arc"].get<double>()+arc);
        merged = true;
        break;
      }
    }
    if (!merged) cylinders.push_back({{"kind",bore?"bore":"boss"}, {"axis",axis},
      {"center",pos},{"diameter",rounded(2*cyl.Radius())},{"height",rounded(length)},{"arc",rounded(arc)}});
  }
  m["unit"]="mm";
  if (valid && volume>0) m["inertiaMm5"]=inertia_tensor(total);
  m["bodies"]=solids.Extent();
  m["volume"]=rounded(volume);
  if (volume>0) m["center"]=point(gp_Pnt(weightedCenter/volume));
  std::sort(planes.begin(),planes.end(),[](const json& a,const json& b){return a["area"]>b["area"];});
  if (planes.size()>80) m["planesTruncated"]=true;
  while (planes.size()>80) planes.erase(planes.end()-1);
  if (!planes.empty()) m["planes"]=planes;
  m["surfaceArea"]=rounded(area);
  m["watertight"]=valid;
  m["valid"]=valid;
  m["faceCount"]=faces.Extent();
  m["planarFaces"]=planar;
  if (outerWall>0) m["outerWall"]=outerWall;
  m["cylinders"]=cylinders;
  m["warnings"]=json::array();
  if (m.contains("cylindersTruncated")) m["warnings"].push_back("圆柱面较多，仅列出前 512 项，不能据此推断总数。");
  if (!valid) m["warnings"].push_back("STEP 实体有效性检查未通过，请核对原始文件。");
  return {{"metrics", m}, {"parts",parts}};
}

#include "operations.hxx"
#include "exchange.hxx"
#include "assembly.hxx"
#include "pick_mesh.hxx"
#include "mesh_gap.hxx"
#include "sheet.hxx"
#include "motion.hxx"
#include "layout.hxx"
#include "replace.hxx"
#include "compare.hxx"
#include "probe.hxx"
#include "projection.hxx"
#include "section.hxx"

int main(int argc, char** argv) {
  try {
    Message::DefaultMessenger()->ChangePrinters().Clear();
    const std::string cmd=argc>1?argv[1]:"";
    TopoDS_Shape shape;
    json original=nullptr;
    if (cmd=="pick-mesh" && argc==4) {
      std::cout << write_pick_mesh(read_step(argv[2]),argv[3]).dump() << '\n';
      return 0;
    } else if (cmd=="motion" && (argc==3 || argc==4)) {
      auto spec=json::parse(std::cin);
      std::cout << motion::analyze(read_step(argv[2]),spec,argc==4 ? argv[3] : "").dump() << '\n';
      return 0;
    } else if (cmd=="mesh-clearance" && argc==3) {
      std::cout << meshgap::measure(argv[2],json::parse(std::cin)).dump() << '\n';
      return 0;
    } else if (cmd=="replace-body" && argc==4) {
      std::cout << replace_body(argv[2],argv[3],json::parse(std::cin)).dump() << '\n';
      return 0;
    } else if (cmd=="feature-elements" && argc==3) {
      const auto source=read_step(argv[2]);
      const json edits=json::parse(std::cin);
      if (!edits.is_array()) throw std::runtime_error("请提供有序的特征列表。");
      std::cout << feature_elements(edits.empty()?source:machine(source,edits)).dump() << '\n';
      return 0;
    } else if (cmd=="mate-faces" && (argc==3 || argc==4)) {
      std::cout << mate_faces(read_step(argv[2]),argc==4 ? argv[3] : "").dump() << '\n';
      return 0;
    } else if (cmd=="assemble" && argc==3) {
      std::cout << arrange_components(json::parse(std::cin),argv[2]).dump() << '\n';
      return 0;
    } else if (cmd=="exchange" && argc==4) {
      std::cout << exchange_file(argv[2],argv[3]).dump() << '\n';
      return 0;
    } else if (cmd=="sheet" && argc==3) {
      shape=folded::build(json::parse(std::cin));
      save_step(shape,argv[2]);
    } else if (cmd=="part" && argc==3) {
      const json data=json::parse(std::cin);
      shape=from_part(data);
      save_step(shape,argv[2]);
    } else if (cmd=="match" && argc==3) {
      const auto source=read_step(argv[2]);
      const json data=json::parse(std::cin);
      std::cout << json{{"match",matches(source,data)}}.dump() << '\n';
      return 0;
    } else if (cmd=="edit" && argc==5) {
      const auto source=read_step(argv[2]);
      const json data=json::parse(std::cin);
      original=bounds(source);
      shape=machine(source,data);
      save_step(shape,argv[3]);
      save_stl(shape,argv[4]);
    } else if (cmd=="section" && argc==3) {
      std::cout << section_at(read_step(argv[2]),json::parse(std::cin)).dump() << '\n';
      return 0;
    } else if (cmd=="project" && argc==3) {
      std::cout << ortho_views(read_step(argv[2])).dump() << '\n';
      return 0;
    } else if (cmd=="probe" && argc==4) {
      probe(read_step(argv[2]),argv[3]);
      return 0;
    } else if (cmd=="mesh" && argc==4) {
      shape=read_step(argv[2]);
      save_stl(shape,argv[3]);
    } else if (cmd=="select" && argc==4) {
      const auto source=read_step(argv[2]);
      const auto selection=json::parse(std::cin);
      shape=select_bodies(source,selection);
      save_step(shape,argv[3]);
      std::cout << json{{"bodies",solid_count(shape)}}.dump() << '\n';
      return 0;
    } else if (cmd=="compare" && (argc==4 || argc==5)) {
      std::cout << compare_solids(argv[2],argv[3],argc==5?argv[4]:"").dump() << '\n';
      return 0;
    } else if (cmd=="collisions" && argc==3) {
      std::cout << scan_clearances(read_step(argv[2]),json::parse(std::cin)).dump() << '\n';
      return 0;
    } else if (cmd=="distance" && argc==3) {
      const auto source=read_step(argv[2]);
      const auto selection=json::parse(std::cin);
      std::cout << clearance(source,selection).dump() << '\n';
      return 0;
    } else if (cmd=="inspect" && argc==3) {
      shape=read_step(argv[2]);
    } else {
      throw std::runtime_error("用法  step-tool inspect 文件.step");
    }
    auto result=inspect_shape(shape);
    if (!original.is_null()) result["originalBounds"]=original;
    std::cout << result.dump() << '\n';
    return 0;
  } catch (const Standard_Failure&) {
    std::cerr << "STEP 几何检查失败，请确认模型有效。\n";
  } catch (const json::exception&) {
    std::cerr << "几何操作缺少参数或格式错误。\n";
  } catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
  }
  return 1;
}
