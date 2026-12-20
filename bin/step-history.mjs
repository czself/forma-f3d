// A follow-up is a small patch to numbered features plus optional new features.
// Keep unmodified operations on disk, including those currently suppressed.
import { lstat, readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { isDeepStrictEqual } from "node:util";

export const EXTRA_FEATURES = String.raw`Additional profile operations use the same face, plane and two in-plane coordinates. All points are RELATIVE to that in-plane origin, in mm. No filenames or code. For closed polygons list 3-48 ordered distinct vertices with no self-intersection, no duplicated closing point. Never put a single operation inside another.
{"type":"extrude","x":0,"y":0,"points":[[-8,-5],[8,-5],[0,7]],"depth":4,"angle":0} raises a polygon. extrude_cut cuts it inward, depth 0 means through. Optional angle rotates the polygon in degrees, from the first positive in-plane axis toward the second.
{"type":"loft","x":0,"y":0,"points":[[-8,-6],[8,-6],[8,6],[-8,6]],"top_points":[[-4,-3],[4,-3],[4,3],[-4,3]],"depth":5} joins two parallel sections with ruled faces. Use equal vertex counts, same winding, matching corners and no twist. loft_cut cuts inward. Both need positive depth. Optional angle rotates both sections.
{"type":"revolve","x":0,"y":0,"points":[[0,0],[9,0],[9,3],[5,3],[5,8],[0,8]],"angle":360,"start":0} revolves around the perpendicular axis through x,y. Each point is [nonnegative radius,nonnegative axial distance from plane], NOT a diameter. Use an edge at axial distance 0. Axial distance is outward for revolve, inward for revolve_cut. Use angle in (0,360], optional start in degrees from the first positive in-plane axis, NO depth.
{"type":"sweep","x":0,"y":0,"points":[[0,0],[0,18],[28,18],[28,0]],"diameter":4,"corner":6,"angle":0} sweeps a circular section on an OPEN path of 2-24 points. Each point is [signed lateral offset,nonnegative normal travel] outward for sweep or inward for sweep_cut. Start at [0,0], then [0,positive travel]. Optional angle turns the lateral direction in plane. For bends use a centerline corner radius greater than half the diameter and leave enough straight length. NO depth.
{"type":"rib","x":0,"y":0,"length":20,"thickness":3,"depth":10,"tip":0,"angle":0} is a centred stiffener. The root is at x,y on the reference plane, height depth. It extends length in direction angle, from first in-plane coordinate towards second. Optional tip is the end height, 0 for triangular, depth for a straight wall. Must be within [0,depth].
{"type":"countersink","x":0,"y":0,"diameter":4.5,"sink_diameter":9,"sink_angle":90,"depth":0} is a straight bore with a conical mouth. Specify the full INCLUDED angle in degrees. Straight hole depth is measured from the starting plane, 0 for through. Unlike hole with counterbore this is not a flat recess.`;

const PROFILES=new Set(["extrude","extrude_cut","loft","loft_cut","revolve","revolve_cut","sweep","sweep_cut"]);
const DIMENSIONS = new Map([
  ["rib",["length","thickness","angle","tip"]],
  ["countersink",["diameter","sink_diameter","sink_angle"]],
  ["chamfer", ["distance"]], ["fillet", ["radius"]], ["shell", ["thickness"]],
  ["hole", ["diameter","counterbore","counter_depth"]], ["slot", ["diameter","length","angle"]],
  ["pad", ["width","height","corner"]], ["pocket", ["width","height","corner"]], ["boss", ["diameter"]],
]);
const FIELDS = new Set(["x","y","z","depth","plane","counterbore","counter_depth","diameter",
  "width","height","length","corner","angle","radius","distance","thickness",
  "start","points","top_points","sink_diameter","sink_angle","tip"]);

const bounded=n=>Number.isFinite(n) && Math.abs(n)<=1e6;
const minus=([x,y],[u,v])=>[x-u,y-v];
const cross=([x,y],[u,v])=>x*v-y*u;
const dot=([x,y],[u,v])=>x*u+y*v;
const norm=p=>Math.hypot(...p);
const segmentGap=(a,b,c,d)=>{
  const u=minus(b,a),v=minus(d,c),delta=minus(c,a);
  const det=cross(u,v);
  if (Math.abs(det)>1e-14) {
    const i=cross(delta,v)/det, j=cross(delta,u)/det;
    if (i>=0 && i<=1 && j>=0 && j<=1) return 0;
  }
  function distance(point,base,edge) {
    const w=minus(point,base), t=Math.max(0,Math.min(1,dot(w,edge)/dot(edge,edge)));
    return Math.hypot(w[0]-t*edge[0],w[1]-t*edge[1]);
  }
  return Math.min(distance(a,c,v),distance(b,c,v),distance(c,a,u),distance(d,a,u));
};
const area=pts=>pts.reduce((sum,p,i)=>
  sum+cross(minus(p,pts[0]),minus(pts[(i+1)%pts.length],pts[0])),0)/2;

function validPoints(pts,open=false,clearance=1e-6) {
  if (!Array.isArray(pts) || pts.length<(open?2:3) || pts.length>(open?24:48) ||
      !pts.every(p=>Array.isArray(p) && p.length===2 && p.every(bounded))) return false;
  const n=pts.length, edges=open?n-1:n;
  for (let i=0;i<n;i++) {
    const a=pts[i], b=pts[(i+1)%n];
    if (pts.slice(0,i).some(p=>norm(minus(p,a))<=1e-6)) return false;
    if (i===edges) break;
    if (i>0 || !open) {
      const prev=minus(a,pts[(i+n-1)%n]), next=minus(b,a);
      if (Math.abs(cross(prev,next))<1e-8*norm(prev)*norm(next)) return false;
    }
    for (let j=i+2;j<edges;j++) {
      if (!open && i===0 && j===n-1) continue;
      if (segmentGap(a,b,pts[j],pts[(j+1)%n])<=clearance) return false;
    }
  }
  return open || Math.abs(area(pts))>=1e-6;
}

function checkProfile(op,coords,offline) {
  const mode=op.type.split("_")[0];
  const allowed=new Set([...coords,"plane","angle",...{
    revolve:["start"],extrude:["depth"],loft:["depth"],sweep:["corner","diameter"]
  }[mode]]);
  for (const [key,value] of Object.entries(op)) {
    if (["type","face","points"].includes(key) || (mode==="loft" && key==="top_points")) continue;
    if (key==="suppressed" && offline && typeof value==="boolean") continue;
    if (!allowed.has(key) || !bounded(value)) return false;
  }
  if (![...coords].every(k=>bounded(op[k]))) return false;
  const p=op.points;
  if (mode==="sweep") {
    const r=op.diameter/2, radius=op.corner??0;
    if (!(op.diameter>1e-6) || !validPoints(p,true,op.diameter+1e-6) || p[0][0]!==0 ||
        p[0][1]!==0 || p[1][0]!==0 || p[1][1]<=1e-6 || p.some(([,y])=>y<0) ||
        radius<0 || (p.length>2 && radius<=r+1e-6)) return false;
    let last=0;
    for (let i=1;i<p.length;i++) {
      const u=minus(p[i],p[i-1]);
      let reach=0;
      if (i+1<p.length) {
        const v=minus(p[i+1],p[i]);
        const turn=Math.atan2(Math.abs(cross(u,v)),dot(u,v));
        reach=radius*Math.tan(turn/2);
      }
      if (last+reach+1e-6>=norm(u)) return false;
      last=reach;
    }
    return true;
  }
  if (!validPoints(p)) return false;
  if (mode==="revolve") {
    return op.angle>1e-6 && op.angle<=360 && p.every(([r,z])=>r>=0 && z>=0) &&
      p.some(([,z],i)=>z===0 && p[(i+1)%p.length][1]===0);
  }
  if (!(op.depth>1e-6 || (op.type==="extrude_cut" && op.depth===0))) return false;
  if (mode==="loft") {
    const t=op.top_points;
    return validPoints(t) && t.length===p.length && area(p)*area(t)>0 &&
      p.every((pt,i)=>dot(minus(p[(i+1)%p.length],pt),minus(t[(i+1)%t.length],t[i]))>0);
  }
  return true;
}

// Only permit geometric references supplied by a local pick. AI patches can change a size
// or suppression while retaining the original geometry. Native replay resolves every reference.
const ELEMENTS = new Map([
  ["edge_fillet",["edges","radius"]],["edge_chamfer",["edges","distance"]],
  ["face_shell",["faces","thickness"]],["draft",["faces","angle"]],["face_pull",["faces","distance"]]
]);
function checkElements(op) {
  const [group,field]=ELEMENTS.get(op.type);
  const refs=op[group], size=op[field];
  if (!Array.isArray(refs) || !refs.length || refs.length>24 || !bounded(size) ||
      !refs.every(ref=>Array.isArray(ref) && ref.length===14 &&
        ref.every(n=>Number.isFinite(n) && Math.abs(n)<=1e13) && Number.isInteger(ref[0]) &&
        ref[0]>=0 && ref[0]<=32 && ref[1]>0) ||
      new Set(refs.map(r=>JSON.stringify(r))).size!==refs.length) return false;
  const draft=op.type==="draft";
  if (draft) {
    if (Math.abs(size)<.01 || Math.abs(size)>45) return false;
  } else if (op.type==="face_pull") {
    if (Math.abs(size)<=1e-6 || refs.length!==1 || refs[0][0]!==0) return false;
  } else if (size<=1e-6) return false;
  return Object.entries(op).every(([key,value])=>["type",group,field].includes(key) ||
    (draft && (key==="face" || (key==="plane" && bounded(value)))) ||
    (key==="suppressed" && typeof value==="boolean"));
}

export function checkOperation(op, offline) {
  if (!op || typeof op !== "object" || Array.isArray(op) || (!DIMENSIONS.has(op.type) && !PROFILES.has(op.type) && !ELEMENTS.has(op.type))) return false;
  const face = op.face === undefined ? "+Z" : op.face;
  if (typeof face !== "string" || !/^[+-][XYZ]$/.test(face)) return false;
  if (ELEMENTS.has(op.type)) return !!offline && checkElements(op);
  const coords = { X:"yz", Y:"xz", Z:"xy" }[face[1]];
  if (PROFILES.has(op.type)) return checkProfile(op,coords,offline);
  if (["fillet","chamfer","shell"].includes(op.type)) {
    const [size] = DIMENSIONS.get(op.type);
    return Number.isFinite(op[size]) && op[size]>1e-6 && op[size]<=1e6 &&
      Object.entries(op).every(([key,value])=>["type","face",size].includes(key) ||
        (key==="plane" && Number.isFinite(value) && Math.abs(value)<=1e6) ||
        (key==="suppressed" && offline && typeof value==="boolean"));
  }
  const fieldNames = new Set([...coords,"depth","plane",...DIMENSIONS.get(op.type)]);
  if (![...coords, "depth"].every(k => Number.isFinite(op[k]))) return false;
  for (const [k,v] of Object.entries(op)) {
    if (k === "type" || k === "face") continue;
    if (k === "suppressed" && offline && typeof v === "boolean") continue;
    if (!fieldNames.has(k) || !Number.isFinite(v) || Math.abs(v)>1e6) return false;
  }
  if (op.depth<0 || (op.depth===0 && ["boss","pad"].includes(op.type))) return false;
  if (op.type==="pocket" || op.type==="pad") {
    const r = op.corner ?? 0;
    return r>=0 && op.width>2*r && op.height>2*r;
  }
  if (op.type==="rib") {
    const tip=op.tip??0;
    return op.depth>1e-6 && op.thickness>1e-6 && op.length>1e-6 &&
      (tip===0 || (tip>1e-6 && tip<=op.depth));
  }
  if (!(op.diameter>0)) return false;
  if (op.type==="slot") return op.length>op.diameter;
  if (op.type==="countersink") {
    const h=(op.sink_diameter-op.diameter)/(2*Math.tan(op.sink_angle*Math.PI/360));
    return op.diameter>1e-6 && op.sink_diameter>op.diameter+2e-6 &&
      op.sink_angle>=10 && op.sink_angle<=170 && h>1e-6 && (!op.depth || h<op.depth-1e-6);
  }
  if (op.type==="hole" && (op.counterbore || op.counter_depth)) {
    return op.counterbore>op.diameter && op.counter_depth>0 && (op.depth===0 || op.counter_depth<op.depth);
  }
  return true;
}

export const REVISE = [
  "You can change previously added numbered features AND add new features. Never recreate an existing feature.",
  'Return ONE JSON object {"updates":[{"index":1,"set":{"diameter":12}}],"operations":[]}.',
  "updates is a sparse patch. Use 1-based indexes from existingFeatures, and set only the requested fields.",
  "To delete or disable set suppressed=true; to restore set suppressed=false. Retain disabled features.",
  "To remove a counterbore set counterbore and counter_depth to 0. Null removes a field only if optional.",
  "operations is ONLY for extra features to append. Do not repeat unchanged entries. Either array may be empty.",
  "For selected geometry (edge_fillet, edge_chamfer, face_shell, draft, face_pull), only revise the existing size (radius, distance, thickness, angle, signed distance respectively), or suppressed. Do not write or change edges/faces, or append picked operations.",
  "The last feature is the last item in existingFeatures. Units mm. Use exact diameter, depth, and coordinates.",
  "For a blind cut or boss on a raised or recessed surface set plane explicitly. Otherwise the original stock plane applies.",

].join("\n");

export function reviseOperations(previous, reply, stockChanged = false) {
  if (!Array.isArray(previous) || previous.length===0 || !reply || typeof reply!=="object" ||
      Object.keys(reply).some(key => !["operations","updates"].includes(key))) {
    throw new Error("请返回 updates 和 operations 两个特征列表。");
  }
  const updates = reply.updates ?? [], extra = reply.operations ?? [];
  if (!Array.isArray(updates) || updates.length>previous.length || !Array.isArray(extra) ||
      previous.length+extra.length>64 || !extra.every(op => checkOperation(op,false))) {
    throw new Error("新增或修改的特征格式有误，特征总数不能超过 64。");
  }
  const changed = new Set();
  const operations = previous.map(op => ({...op}));
  for (const patch of updates) {
    const { index, set } = patch ?? {};
    if (!Number.isInteger(index) || index<1 || index>previous.length || changed.has(index) ||
        !set || typeof set!=="object" || Array.isArray(set) ||
        Object.keys(patch).some(key => !["index","set"].includes(key))) {
      throw new Error("请给每个修改指定不重复的特征编号和 set。");
    }
    changed.add(index);
    const op = operations[index-1];
    for (const [key,value] of Object.entries(set)) {
      if (ELEMENTS.has(op.type) && ![ELEMENTS.get(op.type)[1],"suppressed"].includes(key))
        throw new Error("点选特征可由 AI 调尺寸或停用。更换边或面请在特征窗口中点选。");
      if (!FIELDS.has(key) && !["type","face","suppressed"].includes(key)) {
        throw new Error("特征中有不支持的参数。");
      }
      if (value===null) delete op[key];
      else op[key] = value;
    }
    if (!checkOperation(op,true)) throw new Error("特征尺寸、方向或停用状态不正确。");
  }
  if (!stockChanged && !extra.length && isDeepStrictEqual(operations,previous)) throw new Error("返回的操作没有变化，请核对要修改的特征。");
  return operations.concat(extra);
}

export async function loadHistory(currentFile, historyFile, parse, sourceBytes) {
  const folder = dirname(resolve(currentFile));
  const sourceFile = resolve(folder, "source.step");
  if (resolve(historyFile)!==resolve(folder,"operations.json") ||
      resolve(currentFile)!==resolve(folder,"model.step")) {
    throw new Error("请在同一个设计目录内选择 model.step 和 operations.json。");
  }
  const files = await Promise.all([historyFile, sourceFile, currentFile].map(f => lstat(f)));
  if (!files.every(file => file.isFile()) || files[0].size>256*1024) {
    throw new Error("特征文件不是本地设计记录。");
  }
  const text = await readFile(historyFile,"utf8");
  const {operations:items,stock} = JSON.parse(text);
  const operations = parse(JSON.stringify({operations:items}),true);
  const source = await sourceBytes(sourceFile);
  return { operations, source, stock };
}

// OCCT may produce a non-empty Boolean difference even for two identical
// STEP cylinders with coincident faces. Our own writer has deterministic DATA
// sections. Compare them byte for byte, ignoring only the dated file header.
export function sameStep(a,b) {
  if (a.equals(b)) return true;
  const start = Buffer.from("\nDATA;\n");
  const i=a.indexOf(start), j=b.indexOf(start);
  return i>0 && j>0 && a.subarray(i).equals(b.subarray(j));
}
