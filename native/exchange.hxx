// Import and export isolated geometry in millimetres. No link or assembly metadata is copied.
#include <IGESControl_Reader.hxx>
#include <IGESControl_Writer.hxx>
#include <filesystem>
#include <cctype>

static std::string exchange_suffix(const std::string& name) {
  std::string ext=std::filesystem::path(name).extension().string();
  std::transform(ext.begin(),ext.end(),ext.begin(),[](unsigned char ch){return std::tolower(ch);});
  return ext;
}

static TopoDS_Shape read_exchange(const std::string& path) {
  const auto ext=exchange_suffix(path);
  if (ext==".step" || ext==".stp") return read_step(path);
  TopoDS_Shape shape;
  if (ext==".iges" || ext==".igs") {
    IGESControl_Reader reader;
    Interface_Static::SetCVal("xstep.cascade.unit","MM");
    if (reader.ReadFile(path.c_str())==IFSelect_RetDone && reader.TransferRoots()>0)
      shape=reader.OneShape();
  } else if (ext==".brep") {
    BRep_Builder builder;
    if (!BRepTools::Read(shape,path.c_str(),builder)) shape.Nullify();
  }
  if (shape.IsNull()) throw std::runtime_error("没有读到可转换的三维几何。");
  return shape;
}

static json exchange_file(const std::string& source,const std::string& path) {
  if (std::filesystem::exists(path) || std::filesystem::is_symlink(path))
    throw std::runtime_error("请使用新的转换目标。");
  auto shape=read_exchange(source);
  const auto ext=exchange_suffix(path);
  const auto before=inspect_shape(shape).at("metrics");
  if (!before.at("valid").get<bool>())
    throw std::runtime_error("原模型含无效实体，已停止转换。");
  if (ext==".step" || ext==".stp") {
    save_step(shape,path);
  } else if (ext==".iges" || ext==".igs") {
    IGESControl_Writer writer("MM",1);
    if (!writer.AddShape(shape) || !writer.Write(path.c_str()))
      throw std::runtime_error("无法导出 IGES 实体。");
  } else if (ext==".brep") {
    if (!BRepTools::Write(shape,path.c_str()))
      throw std::runtime_error("无法写入 BREP。");
  } else if (ext==".stl") {
    save_stl(shape,path);
    return before;
  } else {
    throw std::runtime_error("不支持这个目标格式。");
  }
  // Check that the file we offer the user can be read back as the same set of solids.
  const auto after=inspect_shape(read_exchange(path)).at("metrics");
  const double volume=before.at("volume");
  if (!after.at("valid").get<bool>() || before.at("bodies")!=after.at("bodies")
      || std::abs(after.at("volume").get<double>()-volume)>std::max(.001,volume*.0001))
    throw std::runtime_error("回读模型时实体数量、体积或有效性检查未通过，请选择其他格式。");
  for (const auto* key : {"min","max"})
    for (int i=0;i<3;++i)
      if (std::abs(after.at(key).at(i).get<double>()-before.at(key).at(i).get<double>())>.01)
        throw std::runtime_error("转换后模型的边界发生变化，已停止导出。");
  return after;
}
