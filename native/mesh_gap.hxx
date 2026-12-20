// Minimum surface distance between two displayed occurrences. The GLB byte ranges
// are supplied by the checked local scene index. No external mesh URIs are opened.
#include <array>
#include <cstdint>
#include <limits>
#include <numeric>

namespace meshgap {
using Vec=std::array<double,3>;
static Vec operator-(const Vec& a,const Vec& b) {return {a[0]-b[0],a[1]-b[1],a[2]-b[2]};}
static Vec operator+(const Vec& a,const Vec& b) {return {a[0]+b[0],a[1]+b[1],a[2]+b[2]};}
static Vec operator*(const Vec& a,double f) {return {a[0]*f,a[1]*f,a[2]*f};}
static double dot(const Vec& a,const Vec& b) {return a[0]*b[0]+a[1]*b[1]+a[2]*b[2];}
static Vec cross(const Vec& a,const Vec& b) {
  return {a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]};
}
static double norm2(const Vec& a) {return dot(a,a);}
static double clamp(double x) {return std::clamp(x,0.,1.);}
using Triangle=std::array<Vec,3>;

struct Box {
  Vec lo{1e50,1e50,1e50},hi{-1e50,-1e50,-1e50};
  void extend(const Vec& p) {
    for (int k=0;k<3;k++) {
      lo[k]=std::min(lo[k],p[k]);
      hi[k]=std::max(hi[k],p[k]);
    }
  }
  double bound(const Box& b) const {
    double sum=0;
    for(int k=0;k<3;k++) {
      double dx=std::max({0.,lo[k]-b.hi[k],b.lo[k]-hi[k]});
      sum+=dx*dx;
    }
    return sum;
  }
};

struct Node {
  Box box;
  int begin,end,left=-1,right=-1;
  bool leaf() const {return left==-1;}
};

static std::size_t span(std::ifstream& s, const json& spec, std::size_t limit) {
  if(!spec.is_array() || spec.size()!=2 || !spec[0].is_number_unsigned() || !spec[1].is_number_unsigned())
    throw std::runtime_error("无法读取网格范围。");
  const auto start=spec[0].get<std::size_t>(),bytes=spec[1].get<std::size_t>();
  if (!bytes || bytes%12 || bytes/12>limit || start<28 || start>480*1024*1024)
    throw std::runtime_error("网格超出单次间距分析范围。");
  s.seekg(start);
  if(!s) throw std::runtime_error("无法定位网格。");
  return bytes/12;
}

struct Tree {
  std::vector<Triangle> faces;
  std::vector<Node> nodes;
  int build(int a,int b) {
    const int idx=static_cast<int>(nodes.size());
    Box box;
    for(int i=a;i<b;i++) for(const auto& pt:faces[i]) box.extend(pt);
    nodes.push_back({box,a,b});
    if(b-a>6) {
      auto width=box.hi-box.lo;
      const int k=std::max_element(width.begin(),width.end())-width.begin();
      int mid=a+(b-a)/2;
      std::nth_element(faces.begin()+a,faces.begin()+mid,faces.begin()+b,[k](const Triangle& f,const Triangle& g){
        return f[0][k]+f[1][k]+f[2][k] < g[0][k]+g[1][k]+g[2][k];
      });
      int left=build(a,mid),right=build(mid,b);
      nodes[idx].left=left;
      nodes[idx].right=right;
    }
    return idx;
  }
  Tree(std::ifstream& stream,const json& input) {
    auto mx=input.at("matrix").get<std::vector<double>>();
    if(mx.size()!=16) throw std::runtime_error("部件坐标无效。");
    const auto count=span(stream,input.at("points"),3500000);
    std::vector<Vec> points;
    points.reserve(count);
    for(std::size_t i=0;i<count;i++) {
      float xyz[3];
      if (!stream.read(reinterpret_cast<char*>(xyz),sizeof xyz))
        throw std::runtime_error("零件顶点数据不完整。");
      Vec p;
      for(int j=0;j<3;j++) {
        p[j]=1e3*(xyz[0]*mx[j]+xyz[1]*mx[4+j]+xyz[2]*mx[8+j]+mx[12+j]);
        if(!std::isfinite(p[j]) || std::abs(p[j])>1e8)
          throw std::runtime_error("零件顶点无效。");
      }
      points.push_back(p);
    }
    auto size=span(stream,input.at("faces"),1500000);
    faces.reserve(size);
    for(std::size_t i=0;i<size;i++) {
      std::uint32_t f[3];
      if(!stream.read(reinterpret_cast<char*>(f),sizeof f) || std::max({f[0],f[1],f[2]})>=count)
        throw std::runtime_error("三角面索引无效。");
      faces.push_back({points[f[0]],points[f[1]],points[f[2]]});
    }
    build(0,static_cast<int>(size));
  }
};

struct Nearest {
  const Tree &first,&second;
  Vec p{},q{};
  double best=std::numeric_limits<double>::infinity();
  unsigned long tested=0;
  void update(const Vec& a,const Vec& b) {
    double d=norm2(a-b);
    if(d<best) {p=a;q=b;best=d;}
  }
  void segments(const Vec& a,const Vec& b,const Vec& c,const Vec& d) {
    Vec u=b-a,v=d-c,w=a-c;
    double aa=norm2(u),bb=dot(u,v),cc=norm2(v),dd=dot(u,w),ee=dot(v,w);
    double s=0,t=0;
    if(aa<1e-25) {
      if(cc>=1e-25) t=clamp(ee/cc);
    } else if(cc<1e-25) {
      s=clamp(-dd/aa);
    } else {
      double det=aa*cc-bb*bb;
      if(det>1e-15*aa*cc) s=clamp((bb*ee-cc*dd)/det);
      t=(bb*s+ee)/cc;
      if(t<0) {t=0;s=clamp(-dd/aa);}
      if(t>1) {t=1;s=clamp((bb-dd)/aa);}
    }
    update(a+u*s,c+v*t);
  }
  static bool inside(const Vec& pt,const Triangle& f,const Vec& n) {
    const double epsilon=-1e-13*norm2(n);
    for(int j=0;j<3;j++) {
      if(dot(cross(f[(j+1)%3]-f[j],pt-f[j]),n)<epsilon) return false;
    }
    return true;
  }
  void face(const Triangle& a,const Triangle& b,bool reverse) {
    const Vec n=cross(b[1]-b[0],b[2]-b[0]);
    const double len=norm2(n);
    if(len<1e-28) return;
    for(int i=0;i<3;i++) {
      const Vec& start=a[i];
      const Vec& end=a[(i+1)%3];
      double ds=dot(start-b[0],n),de=dot(end-b[0],n);
      if((ds<0 && de>0) || (ds>0 && de<0)) {
        Vec pt=start+(end-start)*(ds/(ds-de));
        if(inside(pt,b,n)) {update(pt,pt);return;}
      }
      if(ds*ds<best*len) {
        Vec pt=start-n*(ds/len);
        if(inside(pt,b,n)) {
          if(reverse) update(pt,start);
          else update(start,pt);
        }
      }
    }
  }
  void visit(int a,int b) {
    const Node& x=first.nodes[a];
    const Node& y=second.nodes[b];
    if(best<=1e-20 || x.box.bound(y.box)>=best) return;
    if(x.leaf() && y.leaf()) {
      for(int i=x.begin;i<x.end;i++) for(int j=y.begin;j<y.end;j++) {
        if(++tested>40000000) throw std::runtime_error("重叠网格过于复杂，请换用较小的零件。");
        const auto &u=first.faces[i],&v=second.faces[j];
        face(u,v,false);
        face(v,u,true);
        for(int p=0;p<3;p++) for(int q=0;q<3;q++) segments(u[p],u[(p+1)%3],v[q],v[(q+1)%3]);
        if(best<=1e-20) return;
      }
    } else if(!x.leaf() && (y.leaf() || x.end-x.begin>=y.end-y.begin)) {
      int i=x.left,j=x.right;
      if(first.nodes[i].box.bound(y.box)>first.nodes[j].box.bound(y.box)) std::swap(i,j);
      visit(i,b);
      visit(j,b);
    } else {
      int i=y.left,j=y.right;
      if(x.box.bound(second.nodes[i].box)>x.box.bound(second.nodes[j].box)) std::swap(i,j);
      visit(a,i);
      visit(a,j);
    }
  }
};

static json measure(const std::string& file,const json& request) {
  std::ifstream stream(file,std::ios::binary);
  char header[4];
  if(!stream.read(header,4) || std::string(header,4)!="glTF" || !request.is_array() || request.size()!=2)
    throw std::runtime_error("请选择两个已显示的部件。");
  Tree first(stream,request[0]),second(stream,request[1]);
  Nearest result{first,second};
  result.visit(0,0);
  return {{"distance",std::sqrt(result.best)},{"points",{result.p,result.q}},{"unit","mm"},
          {"approximate",true},{"tested",result.tested}};
}
}
