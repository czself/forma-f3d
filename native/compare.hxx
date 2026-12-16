// Geometric comparison in world coordinates. Never align or rescale either revision.
#include <TopTools_ListOfShape.hxx>
#include <filesystem>
#include <sstream>

// Re-importing coincident trimmed curves can confuse the Boolean solver.
// When either file is a recorded edit, replay its own stock and use the
// in-memory result only if serialization reproduces the selected STEP DATA.
static bool same_data(std::istream& left, std::istream& right, bool writerSerial=false) {
  auto find=[](std::istream& in) {
    std::string line;
    while(std::getline(in,line)) if(line=="DATA;") return true;
    return false;
  };
  if (!find(left) || !find(right)) return false;
  std::string a,b;
  bool product=false;
  while(std::getline(left,a)) {
    if(!std::getline(right,b)) return false;
    // OCCT embeds the process-local export counter in the two PRODUCT labels.
    const bool label=writerSerial && (a.rfind("#7 = PRODUCT('Open CASCADE STEP translator ",0)==0 ||
                            (product && a.rfind("  'Open CASCADE STEP translator ",0)==0));
    product=label && a.rfind("#7 = PRODUCT(",0)==0;
    if(a==b) continue;
    if(!label) return false;
    auto normalize=[](std::string line) {
      const auto pos=line.find("translator ");
      if(pos==std::string::npos) return line;
      auto start=line.find(' ',pos+11);
      if(start==std::string::npos) return line;
      auto end=line.find_first_not_of("0123456789",start+1);
      if(end==std::string::npos || line[end]!=39 || end==start+1) return line;
      return line.erase(start+1,end-start-1);
    };
    if (normalize(a)!=normalize(b)) return false;
  }
  return left.eof() && !std::getline(right,b) && right.eof();
}

static TopoDS_Shape recorded_revision(const std::string& path) {
  namespace fs=std::filesystem;
  const auto directory=fs::path(path).parent_path();
  const auto source=directory/"source.step", list=directory/"operations.json";
  if(fs::path(path).filename()!="model.step" || fs::is_symlink(path) || fs::is_symlink(list) ||
     fs::is_symlink(source) || !fs::is_regular_file(source) || !fs::is_regular_file(list) ||
     fs::file_size(list)>64000 || fs::file_size(source)>100*1024*1024) return {};
  auto history=json::parse(std::ifstream(list)).at("operations");
  if(!history.is_array() || history.size()>64 || history.empty()) return {};
  auto active=json::array();
  for(auto op:history) {
    if(op.value("suppressed",false)) continue;
    op.erase("suppressed");
    active.push_back(op);
  }
  if(active.empty()) return {};
  auto rebuilt=machine(read_step(source.string()),active);
  STEPControl_Writer writer;
  Interface_Static::SetCVal("write.step.unit","MM");
  std::stringstream reproduced;
  if (writer.Transfer(rebuilt,STEPControl_AsIs)!=IFSelect_RetDone ||
      writer.WriteStream(reproduced)!=IFSelect_RetDone) return {};
  std::ifstream original(path);
  if (same_data(original,reproduced,true)) return rebuilt;
  return {};
}

static TopoDS_Shape compare_boolean(const TopoDS_Shape& first, const TopoDS_Shape& second,
                                   BOPAlgo_Operation operation) {
  TopTools_ListOfShape args, tools;
  args.Append(first);
  tools.Append(second);
  BRepAlgoAPI_BooleanOperation op;
  op.SetNonDestructive(true);
  op.SetArguments(args);
  op.SetTools(tools);
  op.SetOperation(operation);
  op.Build();
  if (!op.IsDone() || op.HasErrors() || op.Shape().IsNull())
    throw std::runtime_error("实体比较失败，请检查是否存在重合面或损坏的几何。");
  return op.Shape();
}

static TopoDS_Shape comparison_source(const std::string& path,bool& replayed) {
  TopoDS_Shape shape;
  try { shape=recorded_revision(path); }
  catch (const Standard_Failure&) {}
  catch (const std::exception&) {}
  if (shape.IsNull()) shape=read_step(path);
  else replayed=true;
  auto bodies=bodies_of(shape);
  if (bodies.Extent()!=1)
    throw std::runtime_error("请分别选择单实体的 STEP 文件。装配可先在“部件”里导出单件。");
  TopTools_IndexedMapOfShape faces;
  TopExp::MapShapes(bodies(1),TopAbs_FACE,faces);
  if (faces.Extent()>6000)
    throw std::runtime_error("单件面数较多，暂不支持实体对比。");
  if (!BRepCheck_Analyzer(bodies(1)).IsValid() || volume_of(bodies(1))<=0)
    throw std::runtime_error("请使用有效且有体积的实体进行对比。");
  return bodies(1);
}

static json describe_difference(const TopoDS_Shape& shape, double volume) {
  auto info=bounds(shape);
  info["volume"]=rounded(volume);
  return info;
}

static json compare_region(const TopoDS_Shape& shape, const std::string& name,
                           const std::string& folder, double& volume) {
  TopTools_IndexedMapOfShape bodies;
  TopExp::MapShapes(shape,TopAbs_SOLID,bodies);
  BRep_Builder builder;
  TopoDS_Compound result;
  builder.MakeCompound(result);
  auto parts=json::array();
  volume=0;
  int count=0;
  for(int i=1;i<=bodies.Extent();++i) {
    const auto& body=bodies(i);
    const double amount=volume_of(body);
    if (!std::isfinite(amount) || amount < -1.e-6 || !BRepCheck_Analyzer(body).IsValid())
      throw std::runtime_error("差异实体几何检查失败，无法可靠对比。");
    if (amount<=1.e-6) continue;
    ++count;
    volume+=amount;
    builder.Add(result,body);
    if (parts.size()<100) parts.push_back(describe_difference(body,amount));
  }
  if(count && !folder.empty()) {
    const auto mesh=std::filesystem::path(folder)/(name+".stl");
    if (std::filesystem::exists(mesh) || std::filesystem::is_symlink(mesh))
      throw std::runtime_error("请在新的临时目录生成对比视图。");
    save_stl(result,mesh.string());
  }
  return {{"bodies",count},{"volume",rounded(volume)},{"regions",parts}};
}

static json compare_solids(const std::string& oldName, const std::string& newName,
                           const std::string& folder) {
  bool replayed=false;
  auto before=comparison_source(oldName,replayed);
  auto after=comparison_source(newName,replayed);
  const double previous=volume_of(before), current=volume_of(after);
  double gain=0,loss=0,shared=0;
  std::ifstream oldStep(oldName), newStep(newName);
  const bool equal=same_data(oldStep,newStep);
  auto empty=json{{"bodies",0},{"volume",0},{"regions",json::array()}};
  auto plus=equal?empty:compare_region(compare_boolean(after,before,BOPAlgo_CUT),"added",folder,gain);
  auto minus=equal?empty:compare_region(compare_boolean(before,after,BOPAlgo_CUT),"removed",folder,loss);
  auto common=compare_region(equal?before:compare_boolean(before,after,BOPAlgo_COMMON),"common",folder,shared);
  const double tolerance=std::max(.00001,std::max(previous,current)*1.e-7);
  if (!std::isfinite(gain+loss+shared) || std::abs(previous-shared-loss)>tolerance ||
      std::abs(current-shared-gain)>tolerance)
    throw std::runtime_error("差异体积与原件未能相互核对，无法给出可靠结果。请检查几何公差和坐标系。");
  return {{"unit","mm"},{"volumeUnit","mm³"},{"before",describe_difference(before,previous)},
          {"after",describe_difference(after,current)},{"added",plus},{"removed",minus},{"common",common},
          {"replayed",replayed},{"net",rounded(current-previous)},{"unchanged",gain+loss<=1.e-6}};
}
