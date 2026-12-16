// A single position in a flat, millimetre STEP assembly is changed at a time.
// Never merge solids. Fail if the STEP round trip loses or reorders a body.
#include <filesystem>
#include <TopExp_Explorer.hxx>

static void solids_only(const TopoDS_Shape& shape) {
  const TopAbs_ShapeEnum lower[] = {TopAbs_FACE,TopAbs_EDGE,TopAbs_VERTEX};
  for (auto kind:lower) {
    TopExp_Explorer free(shape,kind,TopAbs_SOLID);
    if (free.More())
      throw std::runtime_error("文件包含独立曲面、曲线或点，不能只写回实体。请先整理为实体装配。");
  }
}

static json body_facts(const TopoDS_Shape& body) {
  GProp_GProps mass, area;
  BRepGProp::VolumeProperties(body,mass);
  BRepGProp::SurfaceProperties(body,area);
  if (!BRepCheck_Analyzer(body).IsValid() || !std::isfinite(mass.Mass()) || mass.Mass()<=1.e-6)
    throw std::runtime_error("存在不可用的实体，未生成新装配。");
  json item=bounds(body);
  item["volume"]=rounded(mass.Mass());
  item["area"]=rounded(area.Mass());
  item["center"]=point(mass.CentreOfMass());
  return item;
}

static void verify_body(const json& expected,const json& actual,int id) {
  const auto fail=[&]() {
    throw std::runtime_error("回读时第 "+std::to_string(id)+" 个实体的位置、外形或体积发生变化，未接受结果。");
  };
  for (auto field:{"min","max","center"})
    for (int k=0;k<3;++k)
      if (std::abs(expected.at(field).at(k).get<double>()-actual.at(field).at(k).get<double>())>.0002)
        fail();
  for (auto field:{"volume","area"}) {
    double value=expected.at(field).get<double>();
    if (std::abs(value-actual.at(field).get<double>())>std::max(.0001,.00001*value)) fail();
  }
}

static json neighbor_check(const TopTools_IndexedMapOfShape& objects,int id) {
  auto collisions=json::array();
  int failed=0, evaluated=0;
  Bnd_Box box;
  BRepBndLib::AddOptimal(objects(id),box,false,false);
  const auto start=std::chrono::steady_clock::now();
  for (int i=1;i<=objects.Extent();++i) {
    if (i==id) continue;
    Bnd_Box other;
    BRepBndLib::AddOptimal(objects(i),other,false,false);
    if (box.IsOut(other)) continue;
    if (evaluated>=120 || std::chrono::steady_clock::now()-start>std::chrono::seconds(20)) {
      ++failed;
      continue;
    }
    ++evaluated;
    try {
      auto pair=clearance_of(objects(id),objects(i));
      if (pair["overlap"].get<double>()>1.e-6)
        collisions.push_back({{"id",i},{"volume",pair["overlap"]}});
    } catch (const Standard_Failure&) {++failed;}
      catch (const std::runtime_error&) {++failed;}
  }
  return {{"overlaps",collisions},{"uncertain",failed},{"neighbors",objects.Extent()-1}};
}

static json replace_body(const std::string& source,const std::string& output,const json& spec) {
  if (std::filesystem::exists(output) || std::filesystem::is_symlink(output))
    throw std::runtime_error("目标已存在，请使用新的临时文件名。");
  auto shape=read_step(source);
  solids_only(shape);
  const auto originals=bodies_of(shape);
  const int n=originals.Extent();
  const auto& index=spec.at("id");
  if (!index.is_number_integer() || index<1 || index>n)
    throw std::runtime_error("选择的实体编号无效。");
  const int id=index.get<int>();
  auto part=originals(id);
  const json old=body_facts(part);
  const auto mode=spec.at("mode").get<std::string>();
  json pose;
  if (mode=="edit") {
    part=machine(part,spec.at("operations"));
    pose["shift"]={0.,0.,0.};
  } else if (mode=="move" || mode=="replace") {
    if (mode=="replace") {
      part=read_step(spec.at("part").get<std::string>());
      solids_only(part);
      const auto incoming=bodies_of(part);
      if (incoming.Extent()!=1)
        throw std::runtime_error("替换文件需恰好包含一个实体。");
      part=incoming(1);
    }
    part=axis_place(part,spec,json::array({old}),pose);
  } else throw std::runtime_error("未知的装配编辑方式。");
  const auto replacement=bodies_of(part);
  if (replacement.Extent()!=1)
    throw std::runtime_error("操作会改变实体个数，未生成新装配。");
  part=replacement(1);
  BRep_Builder builder;
  TopoDS_Compound assembly;
  builder.MakeCompound(assembly);
  std::vector<json> reference;
  for (int i=1;i<=n;++i) {
    const auto& item=(i==id)?part:originals(i);
    reference.push_back(body_facts(item));
    builder.Add(assembly,item);
  }
  save_step(assembly,output);
  auto back=read_step(output);
  const auto loaded=bodies_of(back);
  if (loaded.Extent()!=n) throw std::runtime_error("回读后实体数量发生变化。");
  auto manifest=json::array();
  double volume=0;
  for (int i=1;i<=n;++i) {
    auto facts=body_facts(loaded(i));
    verify_body(reference[i-1],facts,i);
    volume+=facts.at("volume").get<double>();
    manifest.push_back({{"min",facts["min"]},{"max",facts["max"]}});
  }
  auto report=neighbor_check(loaded,id);
  report["id"]=id;
  report["bodies"]=n;
  report["before"]=old;
  report["after"]=reference[id-1];
  report["shift"]=pose.at("shift");
  report["volume"]=rounded(volume);
  report["manifest"]=manifest;
  return report;
}
