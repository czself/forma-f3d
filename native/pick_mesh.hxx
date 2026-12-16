// Internal display payload for picking. The ordering is shared with inspect_shape
// and select_bodies. Exact queries always use the source solid, never this mesh.
#include <BRep_Tool.hxx>
#include <Poly_Triangulation.hxx>
#include <TopExp_Explorer.hxx>
#include <cstdint>

static json write_pick_mesh(const TopoDS_Shape& source, const std::string& path) {
  if (std::filesystem::exists(path) || std::filesystem::is_symlink(path))
    throw std::runtime_error("预览文件已被占用。");
  auto solids=bodies_of(source);
  BRepMesh_IncrementalMesh mesh(source,.06,false,.12,false);
  if (!mesh.IsDone()) throw std::runtime_error("无法生成可点选的网格。");
  std::ofstream out(path,std::ios::binary);
  out.exceptions(std::ios::failbit|std::ios::badbit);
  auto write=[&](const auto& v){out.write(reinterpret_cast<const char*>(&v),sizeof(v));};
  auto count=uint32_t(solids.Extent());
  std::uint64_t bytes=8;
  static_assert(sizeof(float)==4 && sizeof(uint32_t)==4);
  out.write("FFP1",4);
  write(count);
  for (int i=1;i<=solids.Extent();++i) {
    std::vector<float> positions,normals;
    std::vector<uint32_t> indices;
    for (TopExp_Explorer it(solids(i),TopAbs_FACE); it.More(); it.Next()) {
      const auto& face=TopoDS::Face(it.Current());
      TopLoc_Location loc;
      auto tri=BRep_Tool::Triangulation(face,loc);
      if (tri.IsNull() || !tri->NbTriangles())
        throw std::runtime_error("有曲面无法生成点选网格。");
      bytes+=uint64_t(tri->NbNodes())*24+uint64_t(tri->NbTriangles())*12;
      if (bytes>256ull*1024*1024) throw std::runtime_error("网格超过 256 MB。");
      auto base=uint32_t(positions.size()/3);
      if (!tri->HasNormals()) tri->ComputeNormals();
      const auto& tr=loc.Transformation();
      const bool rev=face.Orientation()==TopAbs_REVERSED;
      for (int j=1;j<=tri->NbNodes();++j) {
        const auto p=tri->Node(j).Transformed(tr);
        auto n=tri->Normal(j).Transformed(tr);
        if (rev) n.Reverse();
        positions.insert(positions.end(),{float(p.X()),float(p.Y()),float(p.Z())});
        normals.insert(normals.end(),{float(n.X()),float(n.Y()),float(n.Z())});
      }
      for (int j=1;j<=tri->NbTriangles();++j) {
        int a,b,c;
        tri->Triangle(j).Get(a,b,c);
        if (rev!=tr.IsNegative()) std::swap(b,c);
        indices.insert(indices.end(),{base+a-1,base+b-1,base+c-1});
      }
    }
    if (positions.empty() || indices.empty())
      throw std::runtime_error("空网格不能用于点选。");
    write(uint32_t(positions.size()/3));
    write(uint32_t(indices.size()/3));
    out.write(reinterpret_cast<const char*>(positions.data()),positions.size()*4);
    out.write(reinterpret_cast<const char*>(normals.data()),normals.size()*4);
    out.write(reinterpret_cast<const char*>(indices.data()),indices.size()*4);
  }
  out.close();
  return {{"bodies",count}};
}
