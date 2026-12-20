import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdtemp, readFile, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";
import { amendStock, compilePart } from "./stock.mjs";
import { requestModel } from "./ai-provider.mjs";
import { buildScene } from "./scene.mjs";
import { checkOperation, EXTRA_FEATURES, loadHistory, reviseOperations, REVISE, sameStep } from "./step-history.mjs";

const TOOL = fileURLToPath(new URL("./step-tool", import.meta.url));
const LOAD = 'units("mm")\npart = load("model.stl", yup=false) | mat("steel", color=(0.55,0.68,0.82), metallic=0.2, roughness=0.4)\n';

function invoke(args, data = null) {
  if (!existsSync(TOOL)) throw new Error("缺少 STEP 实体工具，请先编译 native/step-tool.cpp。");
  return new Promise((resolveResult, reject) => {
    const env = { ...process.env };
    delete env.OPENAI_API_KEY;
    delete env.FORMA_AI_COMMAND;
    const child = execFile(TOOL, args, { env, timeout: 65000, killSignal: "SIGKILL", maxBuffer: 8*1024*1024 },
      (error, stdout, stderr) => {
        if (error) {
          if (error.killed) return reject(new Error("STEP 实体处理超时，请简化模型。"));
          return reject(new Error(error.code === 1 && stderr.trim() ? stderr.trim().slice(0, 240) : "STEP 几何处理失败。"));
        }
        try { resolveResult(JSON.parse(stdout)); }
        catch { reject(new Error("STEP 检查结果无法读取。")); }
      });
    child.stdin.on("error", () => {});
    child.stdin.end(data === null ? "" : JSON.stringify(data));
  });
}

async function withScratch(fn) {
  const folder = await mkdtemp(join(tmpdir(), "forma-step-"));
  try { return await fn(folder); }
  finally { await rm(folder, { recursive: true, force: true }); }
}

export function inspectStep(file) {
  return invoke(["inspect", resolve(file)]);
}

export async function exactPart(scene) {
  if (!scene.part || !existsSync(TOOL)) return;
  await withScratch(async folder => {
    const target = join(folder, "model.step");
    const { metrics } = await invoke(["part", target], scene.part);
    if (!metrics.valid || metrics.bodies !== 1 ||
        metrics.size.some((d, i) => Math.abs(d - scene.metrics.size[i]) > .001) ||
        Math.abs(metrics.volume - scene.metrics.volume) > .01 * metrics.volume) {
      throw new Error("STEP 实体与预览尺寸不一致，未保存本次修改。");
    }
    scene.step = await readFile(target);
    scene.metrics.stepVolume = metrics.volume;
    scene.metrics.stepArea = metrics.surfaceArea;
    scene.metrics.center = metrics.center;
    scene.metrics.cylinders = metrics.cylinders;
    scene.metrics.planes = metrics.planes;
  });
}

const STEP_INTRO = String.raw`You are adding machining features to a single existing STEP solid. Return ONLY JSON {"operations":[...]} with a nonempty list (max 64), no Markdown. Output ONLY requested new features. Do NOT recreate existing features. The CAD kernel will apply the operations directly to the original solid with exact millimetre dimensions.`;
export const FEATURE_INSTRUCTIONS = String.raw`The optional "face" is the OUTWARD direction of the original work face. Choose +Z (top, default), -Z (bottom), +X (right), -X (left), -Y (front), +Y (rear). All coordinates are absolute in mm. Use ONLY the two in-plane coordinates: x,y on ±Z, y,z on ±X, x,z on ±Y. Use midpoint of bounds for "centered". Width and height are along the first and second in-plane coordinates respectively. For cuts, depth=0 cuts through, positive depth cuts inward from the face and must be smaller than the stock. For bosses, depth is positive height added outward. The optional "plane" gives the absolute starting coordinate along the face axis in world space. Omit for features on the original stock face. Through cuts without a plane automatically span all earlier bosses. Set plane explicitly for blind cuts or bosses starting on a raised or recessed surface. Examples: a blind hole from the right {"type":"hole","face":"+X","y":0,"z":6,"diameter":5,"depth":12}, a hole from the bottom {"type":"hole","face":"-Z","x":0,"y":0,"diameter":6,"depth":4}. Keep every feature connected, never cut away all material. For regular arrays compute and list all coordinates. No scripts. Only the following operations exist:
{"type":"hole","x":0,"y":0,"diameter":8,"depth":0} (optional flat counterbore "counterbore":14,"counter_depth":4)
{"type":"slot","x":0,"y":0,"diameter":8,"length":30,"angle":0,"depth":0} (overall length including end caps, angle in degrees from first towards second in-plane positive axis)
{"type":"pocket","x":0,"y":0,"width":32,"height":20,"corner":2,"depth":4} (width and height in the two in-plane directions)
{"type":"boss","x":0,"y":0,"diameter":18,"depth":5} (round raised boss)
{"type":"pad","x":0,"y":0,"width":24,"height":14,"corner":2,"depth":5} (rectangular raised boss)
{"type":"fillet","face":"+Z","radius":2} (round the entire outer boundary of one planar end face)
{"type":"chamfer","face":"-Z","distance":1} (equal distance chamfer on the outer boundary)
{"type":"shell","face":"+Z","thickness":2} (remove the selected planar face and hollow inward with constant wall thickness)
For fillet, chamfer and shell only: specify a positive size, face and optionally plane. No x,y,z,depth. Choose a single outward planar face at the current extreme in that direction, or use plane for an explicit coordinate. Inner hole edges are excluded. Put shell before details such as holes whenever possible. Do not apply an all-around treatment for a request to modify just one edge.
${EXTRA_FEATURES}`;
const STEP_INSTRUCTIONS = [STEP_INTRO, FEATURE_INSTRUCTIONS,
`If the request is impossible with these operations or requires changing existing dimensions, return {"unsupported":true}.`].join("\n");

function operationData(text) {
  if (Buffer.byteLength(text) > 256 * 1024) throw new Error("操作列表过长，请减少特征数量。");
  const body = text.trim().replace(/^```(?:json)?\s*/i, "").replace(/```$/, "");
  let data;
  try { data = JSON.parse(body); }
  catch { throw new Error("请只返回 JSON 操作列表。"); }
  if (data?.unsupported) {
    const error = new Error("此操作无法直接用于 STEP。可尝试“提取草图”改尺寸，或新建 AI 模型。");
    error.unsupported = true;
    throw error;
  }
  return data;
}

export function stepOperations(text, offline = false, previous = null) {
  const data = operationData(text);
  if (previous) return reviseOperations(previous,data);
  if (!Array.isArray(data?.operations) || data.operations.length < 1 || data.operations.length > 64) {
    throw new Error("请指定 1 到 64 项操作。");
  }
  if (!data.operations.every(op => checkOperation(op,offline))) {
    throw new Error("特征格式有误，请检查方向、坐标、直径和深度。新增的 AI 特征不能含停用状态。");
  }
  return data.operations;
}

async function sourceBytes(path) {
  const info = await stat(path);
  if (!info.isFile() || info.size > 100*1024*1024) throw new Error("请选择 100 MB 以内的 STEP 实体。");
  return readFile(path);
}

function enabledOperations(operations) {
  return operations.filter(op => !op.suppressed).map(({suppressed, ...op}) => op);
}

export async function modifyStep(basePath, operations, source = null) {
  const original = source ?? await sourceBytes(basePath);
  return withScratch(async folder => {
    const output = join(folder, "model.step"), mesh = join(folder, "model.stl"), input = join(folder, "source.step");
    await writeFile(input, original);
    const active = enabledOperations(operations);
    const { metrics, parts, originalBounds } = active.length
      ? await invoke(["edit", input, output, mesh], active)
      : await invoke(["mesh", input, mesh]);
    if (!metrics.valid || metrics.bodies !== 1) throw new Error("修改后未能得到单个有效实体。");
    if ((await stat(mesh)).size > 32 * 1024 * 1024) throw new Error("实体网格较大，超出预览上限。");
    const stl = await readFile(mesh);
    const scene = await buildScene(LOAD, stl);
    if (Math.abs(scene.metrics.volume - metrics.volume) > metrics.volume * .01) {
      throw new Error("三维预览与实体体积不一致，请简化特征。");
    }
    return { ...scene, script: LOAD, metrics, parts, step: active.length ? await readFile(output) : original, stl, operations, original, originalBounds:originalBounds ?? {min:metrics.min,max:metrics.max} };
  });
}

async function stockBytes(stock) {
  return withScratch(async folder => {
    const target = join(folder, "stock.step");
    const { metrics } = await invoke(["part", target], stock);
    if (!metrics.valid || metrics.bodies !== 1) throw new Error("基体不是有效的单个实体。");
    return readFile(target);
  });
}

export async function buildStock(stock, operations) {
  const original = await stockBytes(stock);
  return { ...await modifyStep(null, operations, original), stock };
}

export async function generateStep({basePath, historyPath, requirements, imagePath, progress}) {
  progress("正在本机读取 STEP 尺寸、基准面和孔位");
  const source = await sourceBytes(basePath);
  const { metrics } = await withScratch(async folder => {
    const copy = join(folder,"source.step");
    await writeFile(copy, source);
    return inspectStep(copy);
  });
  if (metrics.bodies !== 1 || !metrics.valid) throw new Error("AI 加工需要一个有效的 STEP 实体，请检查原件。");
  let original = source, previous = null, stock;
  let instructions = STEP_INSTRUCTIONS;
  if (historyPath) {
    progress("正在从原件重建并核对历史特征");
    const history = await loadHistory(basePath,historyPath,stepOperations,sourceBytes);
    previous = history.operations;
    original = history.source;
    if (history.stock !== undefined) {
      stock = (await compilePart(JSON.stringify(history.stock))).part;
      if (!sameStep(await stockBytes(stock),original)) {
        throw new Error("基体尺寸和保存的原始实体不一致，已保留原件。请重新选择正确的版本。");
      }
    }
    const active = enabledOperations(previous);
    const originalBounds = await withScratch(async folder => {
      const input = join(folder,"source.step"), output = join(folder,"rebuilt.step");
      await writeFile(input,original);
      const baseline = (await inspectStep(input)).metrics;
      if (active.length) await invoke(["edit",input,output,join(folder,"rebuilt.stl")],active);
      const rebuilt = active.length ? await readFile(output) : original;
      if (!sameStep(rebuilt,source)) {
        throw new Error("历史特征和当前 STEP 不一致，已保留原件。请直接打开 STEP 作为新零件。");
      }
      return {min:baseline.min,max:baseline.max,size:baseline.size};
    });
    instructions = [
      "Edit the following machining history on a STEP solid. Return JSON only.",
      FEATURE_INSTRUCTIONS, REVISE,
      stock ? [
        'To resize stock also include a sparse "stockSet" object, e.g. {"stockSet":{"depth":16}}.',
        "Only width (X), height (Y), depth (Z), corner and edge may change. For circle use width for diameter, omit height and corner. Never change the profile or existing stock bores.",
        "Stock bottom centre stays at (0,0,0). Keep other coordinates absolute unless asked to change. Through cuts automatically span the new thickness.",
        "Original editable stock:",JSON.stringify({...stock,active:undefined,configurations:undefined}),
      ].join("\n") : "Changes to original stock geometry are not available.",
      'If impossible return {"unsupported":true}.',
      "Original stock bounds:", JSON.stringify(originalBounds), "existingFeatures:",
      JSON.stringify(previous.map((op,i) => ({index:i+1,...op}))),
    ].join("\n");
  }
  const prompt = [instructions, "Current geometry:", JSON.stringify(metrics), "Request:", requirements].join("\n");
  let request = prompt;
  for (let attempt = 1; attempt <= 2; attempt++) {
    progress(attempt === 1 ? "AI 正在设计加工步骤" : "首次操作未通过校验，AI 正在修正");
    const text = await requestModel({ prompt: request, imagePath });
    progress("正在本机加工和检查 STEP 实体");
    try {
      if (stock) {
        const {stockSet = {}, ...data} = operationData(text) ?? {};
        const changed = await amendStock(stock,stockSet);
        const resized = !isDeepStrictEqual(stock,changed);
        const ops = reviseOperations(previous,data,resized);
        if (resized) return { ...await buildStock(changed,ops), attempts:attempt };
        return { ...await modifyStep(basePath,ops,original), stock, attempts:attempt };
      }
      return { ...await modifyStep(basePath, stepOperations(text,false,previous), original), attempts: attempt };
    } catch (error) {
      if (error.unsupported || attempt === 2) throw error;
      request = [prompt, "Correct the JSON operations:", text.slice(0, 32000), "Geometry error:", error.message].join("\n");
    }
  }
}
