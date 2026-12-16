#include <BRepAlgoAPI_Common.hxx>
#include <BRepExtrema_DistShapeShape.hxx>
#include <BRep_Builder.hxx>
#include <TopoDS_Compound.hxx>
#include <set>

static TopTools_IndexedMapOfShape bodies_of(const TopoDS_Shape& shape) {
  TopTools_IndexedMapOfShape bodies;
  TopExp::MapShapes(shape, TopAbs_SOLID, bodies);
  if (!bodies.Extent() || bodies.Extent()>2000) throw std::runtime_error("实体数量需要在 1 到 2000 之间。");
  return bodies;
}

static TopoDS_Shape select_bodies(const TopoDS_Shape& shape, const json& spec) {
  const auto bodies=bodies_of(shape);
  const auto& ids=spec.at("ids");
  if (!ids.is_array() || ids.empty() || ids.size()>static_cast<size_t>(bodies.Extent()))
    throw std::runtime_error("请至少选一个有效的实体。");
  const double amount=number(spec,"explode");
  if (amount<0 || amount>5) throw std::runtime_error("爆炸视图间距超出范围。");
  BRep_Builder builder;
  TopoDS_Compound result;
  builder.MakeCompound(result);
  const auto box=bounds(shape);
  std::set<int> seen;
  for (const auto& id : ids) {
    if (!id.is_number_integer()) throw std::runtime_error("实体编号须为整数。");
    int i=id.get<int>();
    if (i<1 || i>bodies.Extent() || !seen.insert(i).second)
      throw std::runtime_error("选中的实体编号有误。");
    auto source=bodies(i);
    if (amount>0) {
      auto part=bounds(source);
      auto offset=[&](int axis) {
        return .5*amount*(part["min"][axis].get<double>()+part["max"][axis].get<double>()
          -box["min"][axis].get<double>()-box["max"][axis].get<double>());
      };
      gp_Vec vector(offset(0),offset(1),offset(2));
      if (vector.Magnitude()<1e-6) {
        vector=gp_Vec(0,0,amount*box["size"][2].get<double>()*(i-1)/bodies.Extent());
      }
      gp_Trsf move;
      move.SetTranslation(vector);
      source=BRepBuilderAPI_Transform(source,move,false).Shape();
    }
    builder.Add(result,source);
  }
  return result;
}

static json clearance_of(const TopoDS_Shape& a,const TopoDS_Shape& b) {
  BRepExtrema_DistShapeShape measure(a,b);
  if (!measure.IsDone() || measure.NbSolution()<1)
    throw std::runtime_error("无法确定两个实体的最近距离。");
  double distance=measure.Value(), volume=0;
  if (distance<1e-6 || measure.InnerSolution()) {
    BRepAlgoAPI_Common common(a,b);
    if (!common.IsDone() || common.HasErrors() || common.Shape().IsNull())
      throw std::runtime_error("无法确定干涉体积，请检查实体有效性。");
    volume=std::abs(volume_of(common.Shape()));
    if (volume>1e-6) distance=0;
  }
  if(!std::isfinite(distance) || !std::isfinite(volume))
    throw std::runtime_error("无法计算可靠的间距或体积。");
  return {{"distance",rounded(distance)},{"overlap",rounded(volume)},
          {"nearest",{point(measure.PointOnShape1(1)),point(measure.PointOnShape2(1))}}};
}

static json clearance(const TopoDS_Shape& shape, const json& selection) {
  auto bodies=bodies_of(shape);
  if (!selection.is_array() || selection.size()!=2 || !selection[0].is_number_integer() ||
      !selection[1].is_number_integer()) throw std::runtime_error("请选择两个实体编号。");
  int i=selection.at(0).get<int>(), j=selection.at(1).get<int>();
  if (i<1 || j<1 || i>bodies.Extent() || j>bodies.Extent() || i==j)
    throw std::runtime_error("请选择两个不同的实体。");
  return clearance_of(bodies(i),bodies(j));
}

// Broad phase uses exact unrounded AABBs. A separated pair with a lower bound
// above the requested margin needs no expensive solid/solid computation.
#include <chrono>

static json scan_clearances(const TopoDS_Shape& shape, const json& request) {
  auto bodies=bodies_of(shape);
  auto ids=request.at("ids");
  const double limit=number(request,"limit");
  if(!ids.is_array() || ids.size()<2 || ids.size()>2000 || limit<0 || limit>10000)
    throw std::runtime_error("请选择至少两个实体，间隙须在 0 至 10000 mm 之间。");
  const auto start=std::chrono::steady_clock::now();
  std::set<int> seen;
  std::vector<int> order;
  std::vector<Bnd_Box> boxes;
  for(const auto& item:ids) {
    if(!item.is_number_integer() || item<1 || item>bodies.Extent())
      throw std::runtime_error("待检查的实体编号不正确。");
    const int k=item.get<int>();
    if(!seen.insert(k).second) throw std::runtime_error("待检查的实体编号不可重复。");
    order.push_back(k);
    Bnd_Box box;
    BRepBndLib::AddOptimal(bodies(k),box,false,false);
    if(box.IsVoid() || box.IsOpen()) throw std::runtime_error("实体边界不完整。");
    boxes.push_back(box);
  }
  json pairs=json::array();
  size_t possible=ids.size()*(ids.size()-1)/2, skipped=0, examined=0, failed=0;
  for(size_t a=0;a<order.size();a++) for(size_t b=a+1;b<order.size();b++) {
    if(boxes[a].Distance(boxes[b])>limit+1e-6) {
      ++skipped;
      continue;
    }
    if(examined>=4000 || std::chrono::steady_clock::now()-start>std::chrono::seconds(45))
      continue;
    int i=order[a], j=order[b];
    json row={{"i",i},{"j",j},{"status","unknown"}};
    ++examined;
    try {
      auto result=clearance_of(bodies(i),bodies(j));
      const double distance=result["distance"], overlap=result["overlap"];
      if(distance>limit && overlap<=0.) continue;
      row["status"]=overlap>0. ? "overlap" : distance<=1e-6 ? "touch" : "near";
      row["distance"]=distance;
      row["overlap"]=overlap;
    } catch(const Standard_Failure&) {
      ++failed;
    } catch(const std::runtime_error&) {
      ++failed;
    }
    pairs.push_back(row);
  }
  return {{"limit",limit},{"ids",ids},{"total",possible},{"skipped",skipped},{"examined",examined},
          {"failed",failed},{"pending",possible-skipped-examined},{"pairs",pairs},
          {"complete",possible==skipped+examined && !failed},{"unit","mm"},{"volumeUnit","mm³"}};
}
