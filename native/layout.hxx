// Place user-supplied local STEP models. Every referenced input is a numbered
// private copy. Neither the layout file nor an AI reply can supply a path.
#include <gp_Ax1.hxx>
#include <map>
#include "mate.hxx"

static TopoDS_Shape axis_place(const TopoDS_Shape& source,const json& spec,const json& reports,json& pose,
                               gp_Trsf* matrix=nullptr) {
  auto solid=source;
  const auto object=bounds(source);
  auto center=[&](int i) {return .5*(object["min"][i].get<double>()+object["max"][i].get<double>());};
  const gp_Pnt pivot(center(0),center(1),center(2));
  const gp_Dir axes[]={gp::DX(),gp::DY(),gp::DZ()};
  const auto rotation=spec.at("rotation"),translation=spec.at("offset"),mates=spec.at("align");
  if (!rotation.is_array() || !translation.is_array() || !mates.is_array() ||
      rotation.size()!=3 || translation.size()!=3 || mates.size()!=3)
    throw std::runtime_error("位置、旋转和对齐条件需要三个分量。");
  auto scalar=[](const json& n) {
    if (!n.is_number() || !std::isfinite(n.get<double>()) || std::abs(n.get<double>())>1e6)
      throw std::runtime_error("位置或角度超出范围。");
    return n.get<double>();
  };
  for (int i=0;i<3;++i) {
    auto angle=std::remainder(scalar(rotation[i]),360.);
    if (std::abs(angle)<1e-10) continue;
    gp_Trsf transform;
    transform.SetRotation(gp_Ax1(pivot,axes[i]),angle*std::acos(-1.)/180.);
    solid=BRepBuilderAPI_Transform(solid,transform,true).Shape();
    if (matrix) matrix->PreMultiply(transform);
  }
  const auto rotated=bounds(solid);
  double shift[]={0,0,0};
  for (int j=0;j<3;++j) {
    shift[j]=scalar(translation[j]);
    const auto& mate=mates[j];
    if (!mate.is_null()) {
      if (!mate.at("index").is_number_integer())
        throw std::runtime_error("对齐参照应为前方已有的零件。");
      int ref=mate.at("index").get<int>();
      if (ref<1 || ref>int(reports.size())) throw std::runtime_error("对齐参照应为前方已有的零件。");
      const auto& prior=reports.at(ref-1);
      auto datum=[&](const json& record,const std::string& side){
        if (side=="min" || side=="max") return record.at(side).at(j).get<double>();
        if (side=="center") return .5*(record.at("min").at(j).get<double>()+record.at("max").at(j).get<double>());
        throw std::runtime_error("请使用最小、最大或中心基准。");
      };
      shift[j]+=datum(prior,mate.at("other"))-datum(rotated,mate.at("own"));
    }
    if (!std::isfinite(shift[j]) || std::abs(shift[j])>1.e7)
      throw std::runtime_error("装配位置超出范围。");
  }
  gp_Trsf move;
  move.SetTranslation(gp_Vec(shift[0],shift[1],shift[2]));
  auto result=BRepBuilderAPI_Transform(solid,move,true).Shape();
  if (matrix) matrix->PreMultiply(move);
  pose=bounds(result);
  if (matrix) ff_mate::report_transform(pose,pivot,*matrix);
  pose["shift"]={rounded(shift[0]),rounded(shift[1]),rounded(shift[2])};
  return result;
}

static json arrange_components(const json& layout,const std::string& target) {
  if (!layout.is_array() || layout.empty() || layout.size()>128)
    throw std::runtime_error("装配需要 1 到 128 个零件或子装配。");
  if (std::filesystem::exists(target) || std::filesystem::is_symlink(target))
    throw std::runtime_error("请使用新的装配输出路径。");
  std::map<int,TopoDS_Shape> inputs;
  std::vector<gp_Trsf> placed;
  ff_mate::Catalogs indices;
  json reports=json::array();
  BRep_Builder builder;
  TopoDS_Compound assembly;
  builder.MakeCompound(assembly);
  int total=0;
  double initial=0;
  for (const auto& instance:layout) {
    if(!instance.at("asset").is_number_integer()) throw std::runtime_error("零件编号不是整数。");
    int id=instance.at("asset");
    if(id<1 || id>128) throw std::runtime_error("没有找到原件。");
    if(!inputs.count(id)) {
      const auto path="source-"+std::to_string(id)+".step";
      if(std::filesystem::is_symlink(path) || !std::filesystem::is_regular_file(path))
        throw std::runtime_error("装配工程的原始实体缺失。");
      const auto input=read_step(path);
      const auto facts=inspect_shape(input).at("metrics");
      if (!facts.at("valid").get<bool>()) throw std::runtime_error("原件包含无效实体。");
      inputs[id]=input;
    }
    json pose;
    const auto& source=inputs.at(id);
    total+=solid_count(source);
    if(total>2000) throw std::runtime_error("装配中的实体总数不能超过 2000。");
    initial+=volume_of(source);
    gp_Trsf transform;
    const auto part=instance.contains("mates")
      ? ff_mate::place(source,instance,layout,inputs,indices,placed,pose,transform)
      : axis_place(source,instance,reports,pose,&transform);
    placed.push_back(transform);
    pose["bodies"]=solid_count(part);
    builder.Add(assembly,part);
    reports.push_back(pose);
  }
  if (solid_count(assembly)!=total) throw std::runtime_error("装配实例数量发生变化。");
  save_step(assembly,target);
  const auto after=inspect_shape(read_step(target)).at("metrics");
  if(!after.at("valid").get<bool>() || after.at("bodies").get<int>()!=total ||
       std::abs(after.at("volume").get<double>()-initial)>std::max(.001,initial*.0001))
    throw std::runtime_error("装配回读的实体数、体积或有效性未通过检查。");
  return {{"components",reports},{"bodies",total},{"size",after.at("size")},{"volume",after.at("volume")}};
}
