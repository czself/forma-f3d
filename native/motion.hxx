// Rigid motion study at user-selected sample positions. Reuse the same exact
// solid distance and interference checks as static STEP assembly inspection.
namespace motion {
static gp_XYZ coords(const json& obj,const char* key) {
  const auto& v=obj.at(key);
  if(!v.is_array() || v.size()!=3) throw std::runtime_error("请输入三个坐标。");
  for(const auto& part:v)
    if(!part.is_number() || !std::isfinite(part.get<double>()) || std::abs(part.get<double>())>1e6)
      throw std::runtime_error("坐标超出范围。");
  return {v[0].get<double>(),v[1].get<double>(),v[2].get<double>()};
}

static std::set<int> ids(const json& input,int n) {
  if(!input.is_array() || input.empty()) throw std::runtime_error("请选择运动件和参照件。");
  std::set<int> result;
  for(const auto& value:input) {
    if(!value.is_number_integer() || value<1 || value>n || !result.insert(value.get<int>()).second)
      throw std::runtime_error("实体编号重复或不存在。");
  }
  return result;
}

static gp_Trsf transform(const json& input,double t) {
  const auto axis=coords(input,"axis");
  if(axis.Modulus()<1.e-10) throw std::runtime_error("轴方向不能为零。");
  gp_Trsf rotation,slide;
  rotation.SetRotation(gp_Ax1(gp_Pnt(coords(input,"pivot")),gp_Dir(axis)),number(input,"angle")*M_PI/180.*t);
  slide.SetTranslation(gp_Vec(coords(input,"offset"))*t);
  return slide*rotation;
}

static json analyze(const TopoDS_Shape& model,const json& spec,const std::string& output) {
  const auto bodies=bodies_of(model);
  const int n=bodies.Extent();
  const auto moving=ids(spec.at("moving"),n);
  if(!output.empty()) {
    double t=number(spec,"fraction");
    if(t<0 || t>1) throw std::runtime_error("请选择有效行程。");
    const auto tr=transform(spec,t);
    TopoDS_Compound result;
    BRep_Builder builder;
    builder.MakeCompound(result);
    for(int i=1;i<=n;i++) {
      auto part=bodies(i);
      if(moving.count(i)) part=BRepBuilderAPI_Transform(part,tr,false).Shape();
      builder.Add(result,part);
    }
    save_step(result,output);
    auto check=read_step(output);
    if(bodies_of(check).Extent()!=n || !BRepCheck_Analyzer(check).IsValid())
      throw std::runtime_error("当前位置 STEP 回读未通过。");
    return {{"bodies",n},{"fraction",t},{"size",bounds(check).at("size")}};
  }
  const auto fixed=ids(spec.at("fixed"),n);
  const double threshold=number(spec,"gap");
  if(!spec.at("samples").is_number_integer() || spec.at("samples")<2 || spec.at("samples")>121 ||
     threshold<0 || threshold>1e4) throw std::runtime_error("采样数为 2–121，请检查间隙阈值。");
  const int count=spec.at("samples").get<int>();
  if(moving.size()*fixed.size()*count>1500000)
    throw std::runtime_error("检查范围过大。请先选择附近的参照件或减少采样数。");
  std::vector<Bnd_Box> boxes(n+1);
  for(int j:fixed) {
    if(moving.count(j)) throw std::runtime_error("运动件不能同时是参照件。");
    BRepBndLib::Add(bodies(j),boxes[j],false);
  }
  json frames=json::array();
  int tested=0,skipped=0;
  for(int frame=0;frame<count;frame++) {
    const double fraction=double(frame)/(count-1);
    const gp_Trsf tr=transform(spec,fraction);
    double best=std::numeric_limits<double>::infinity(),volume=0.;
    int first=0,second=0,hits=0,failures=0;
    for(int i:moving) {
      auto part=BRepBuilderAPI_Transform(bodies(i),tr,false).Shape();
      Bnd_Box box;
      BRepBndLib::Add(part,box,false);
      for(int j:fixed) {
        if(box.Distance(boxes[j])>threshold+1.e-6) {++skipped;continue;}
        try {
          ++tested;
          auto info=clearance_of(part,bodies(j));
          double d=info["distance"],v=info["overlap"];
          if(d>threshold+1.e-6 && v<=0) continue;
          ++hits;
          if(v>volume || (v==volume && d<best)) {
            first=i;
            second=j;
            best=d;
            volume=v;
          }
        } catch(const Standard_Failure&) {++failures;}
          catch(const std::exception&) {++failures;}
      }
    }
    json row={{"fraction",fraction},{"hits",hits},{"failed",failures}};
    if(hits) row.update(json{{"pair",{first,second}},{"distance",best},{"overlap",volume}});
    frames.push_back(row);
  }
  return {{"frames",frames},{"tested",tested},{"skipped",skipped},{"gap",threshold},{"unit","mm"}};
}
}
