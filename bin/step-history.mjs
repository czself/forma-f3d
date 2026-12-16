// A follow-up is a small patch to numbered features plus optional new features.
// Keep unmodified operations on disk, including those currently suppressed.
import { lstat, readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { isDeepStrictEqual } from "node:util";

const DIMENSIONS = new Map([
  ["chamfer", ["distance"]], ["fillet", ["radius"]], ["shell", ["thickness"]],
  ["hole", ["diameter","counterbore","counter_depth"]], ["slot", ["diameter","length","angle"]],
  ["pad", ["width","height","corner"]], ["pocket", ["width","height","corner"]], ["boss", ["diameter"]],
]);
const FIELDS = new Set(["x","y","z","depth","plane","counterbore","counter_depth","diameter",
  "width","height","length","corner","angle","radius","distance","thickness"]);

export function checkOperation(op, offline) {
  if (!op || typeof op !== "object" || Array.isArray(op) || !DIMENSIONS.has(op.type)) return false;
  const face = op.face === undefined ? "+Z" : op.face;
  if (typeof face !== "string" || !/^[+-][XYZ]$/.test(face)) return false;
  const coords = { X:"yz", Y:"xz", Z:"xy" }[face[1]];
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
  if (!(op.diameter>0)) return false;
  if (op.type==="slot") return op.length>op.diameter;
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
