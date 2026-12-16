import { createHash } from "node:crypto";
import { Worker, isMainThread, parentPort, workerData } from "node:worker_threads";
import { loadForma } from "forma-3d";

function chineseDrawing(svg) {
  return svg.replace(/>FRONT \(X-Z\)</g,">正视图 (X-Z)<")
    .replace(/>RIGHT \(Y-Z\)</g,">右视图 (Y-Z)<")
    .replace(/>TOP \(X-Y\)</g,">俯视图 (X-Y)<")
    .replace(/>ISOMETRIC 3\/4</g,">轴测图<")
    .replace(/>PART: forma_scene</g,">模型视图<")
    .replace(/>SIZE: ([^<>]+)</g,(_,text) => ">尺寸  " + text.replaceAll(" x "," × ") + "<")
    .replace(/>VOL:\s*([^<>]+?)\s*\|\s*GENUS: (\d+)</g,
      (_,value,count) => ">网格体积  "+value.replace("^3","³")+"   亏格  "+count+"<")
    .replace(/>MESH: V=(\d+) F=(\d+)</g,">网格  顶点 $1  面 $2<")
    .replace(/>WATERTIGHT \(NM=0\)</g,">封闭网格<")
    .replaceAll("ui-monospace, Menlo, monospace","Noto Sans CJK SC, sans-serif");
}

function inspectScene(session, observation) {
  const solids = Object.values(observation.parts);
  if (!solids.length) throw new Error("没有生成可见部件。");
  if (solids.some(p => !p.watertight || !p.consistent_winding || p.nan_verts ||
    p.boundary_edges || p.non_manifold_edges || !Number.isFinite(p.volume) || p.volume <= 0)) {
    throw new Error("建模结果包含未封闭、方向错误或体积无效的实体。");
  }
  const min = [0, 1, 2].map(axis => Math.min(...solids.map(p => p.bbox_min[axis])));
  const max = [0, 1, 2].map(axis => Math.max(...solids.map(p => p.bbox_max[axis])));
  const size = max.map((value, i) => value - min[i]);
  if (!size.every(n => Number.isFinite(n) && n > 0)) throw new Error("模型的外形尺寸无效。");
  const metrics = {
    unit: observation.text.match(/\bunit=(\w+)/)?.[1] ?? "m",
    size, min, max, bodies: solids.length,
    volume: solids.reduce((sum, p) => sum + p.volume, 0),
    surfaceArea: solids.reduce((sum, p) => sum + p.surface_area, 0),
    watertight: true, warnings: observation.warnings,
  };
  if (solids.length <= 64) {
    const lint = session.lint();
    metrics.findings = lint.findings;
    metrics.contacts = lint.contacts;
  }
  if (solids.length === 1 && solids[0].faces <= 50000) {
    const features = session.features(Object.keys(observation.parts)[0]).features;
    metrics.cylinders = features.cylinders.filter(c => c.arc_deg >= 355).slice(0, 256)
      .map(({ kind, axis_label, center, diameter, height }) => ({ kind, axis: axis_label, center, diameter, height }));
  }
  return metrics;
}

async function build(script, stl, compare) {
  const session = (await loadForma()).createSession();
  try {
    if (stl) session.insertAsset("model.stl", stl);
    const observation = session.eval(script, { strict: true });
    if (!observation.ok) throw new Error(observation.text);
    const metrics = inspectScene(session, observation);
    // Export each component alone so instancing cannot change the fingerprints
    // of untouched parts when the selected mesh becomes unique or shared.
    const hashes = compare ? Object.fromEntries(Object.keys(observation.parts).map(part =>
      [part, createHash("sha256").update(session.exportBytes("glb", {part})).digest("hex")])) : null;
    if (compare === "only") return { hashes };
    const scene = {
      hashes,
      metrics, observation: observation.text, parts: observation.parts,
      glb: session.exportSceneBytes("glb"),
      preview: session.exportScenePngBytes(768, "quad"),
      drawing: chineseDrawing(session.exportSceneSvg()),
    };
    try {
      if (!stl) scene.step = session.exportSceneBytes("step");
    } catch {
      metrics.warnings.push("STEP 导出失败，已保留脚本和网格模型。");
    }
    return scene;
  } finally {
    session.free();
  }
}

if (!isMainThread && workerData?.action === "build") {
  try {
    const scene = await build(workerData.script, workerData.stl, workerData.compare);
    parentPort.postMessage({ scene });
  } catch (error) {
    parentPort.postMessage({ error: String(error.message || error).slice(0, 2000) });
  }
}

// Run untrusted generated geometry in a disposable WASM session with a wall-time limit.
export function buildScene(script, stl = null, compare = false) {
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL(import.meta.url), {
      workerData: { action: "build", script, stl, compare }, env: {},
      execArgv: [], resourceLimits: { maxOldGenerationSizeMb: 256 },
    });
    const timer = setTimeout(() => {
      reject(new Error("几何运算超时，请减少阵列数量或降低曲面细分。"));
      worker.terminate();
    }, 75000);
    worker.once("message", ({ scene, error }) => {
      clearTimeout(timer);
      if (error) reject(new Error(error));
      else resolve(scene);
    });
    worker.once("error", (error) => {
      clearTimeout(timer);
      reject(error);
    });
    worker.once("exit", () => {
      clearTimeout(timer);
      reject(new Error("几何运算意外中断，请简化设计。"));
    });
  });
}
