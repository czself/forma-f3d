#!/usr/bin/env node
import { constants, copyFile, lstat, realpath, mkdir, mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { dirname, extname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { tmpdir } from "node:os";
import { execFile } from "node:child_process";
import { parseArgs, promisify } from "node:util";
import { getSpec } from "forma-3d";
import { compilePart } from "./stock.mjs";
import { generateDesign, readText } from "./ai-design.mjs";
import { buildScene } from "./scene.mjs";
import { readDrawing } from "./ai-reader.mjs";
import { buildStock, exactPart, generateStep, modifyStep, stepOperations } from "./step.mjs";

function printHelp() {
  console.log([
    "Forma + F3D   看图与 AI 建模",
    "  forma-f3d ask --image drawing.pdf --page 1 --prompt '有哪些孔？'  只读图，不生成模型",
    "  forma-f3d ask --base model.step --prompt '外形和孔径是多少？'",
    "  forma-f3d generate --prompt '直径 100 厚 10 的圆盘，中心通孔直径 20' --out-dir ./v1",
    "  forma-f3d generate --base ./v1/model.fpart --prompt '厚度改为 15' --out-dir ./v2",
    "  forma-f3d generate --image chair.jpg [--prompt '浅木色，座高 450 毫米'] --out-dir ./chair",
    "  forma-f3d generate --script model.forma --out-dir ./run",
    "  forma-f3d generate --part model.fpart --out-dir ./run",
    "  forma-f3d generate --base blank.step --prompt '中心钻直径10通孔' --out-dir ./v3",
    "  --image 可重复使用，最多 6 张，支持 PDF、SVG 和 DXF。可重复 --page 按图纸顺序指定页码，从 1 开始。",
    "  --part 底板.fpart --operations 特征.json  在本机用可编辑基体和加工特征生成 STEP。",
    "  --history ./v1/operations.json 配合 --base ./v1/model.step 用 AI 回改以往的特征。",
    "  --targets seat,leg  仅用于 --base *.forma，锁定其余部件。",
    "  --prompt-file 可代替 --prompt，--base 支持 .ff3d、.fpart、.forma、.step 和 .sldprt。--progress 在标准错误输出进度。",
    "AI 可使用 OPENAI_API_KEY、OPENAI_BASE_URL、FORMA_AI_MODEL、FORMA_AI_PROTOCOL、FORMA_AI_REASONING",
    "或 FORMA_AI_COMMAND 本地命令。纯脚本和零件重建无需联网。",
    "生成 model.forma、model.glb、forma.png、blueprint.svg、design.json，支持时另存 F3D 预览。",
    "能导出时同时生成 model.step，参数化零件另存 model.fpart。",
  ].join("\n"));
}

const REQUIRED = ["model.forma", "model.glb", "forma.png", "blueprint.svg"];
const OPTIONAL = ["f3d.png", "model.fpart", "model.step", "model.stl", "operations.json", "source.step", "dimensions.pdf", "outline.dxf"];
const MANIFEST = "design.json";

async function publish(stage, outDir, outputs) {
  const lock = resolve(outDir, ".forma-publish");
  try {
    await mkdir(lock);
  } catch (error) {
    if (error.code === "EEXIST") throw new Error("保存目录正在写入或上次保存中断，请稍后重试或选择其他目录。");
    throw error;
  }
  const previous = new Set();
  const published = [];
  try {
    // Only remove stale optional files that our last manifest actually owned.
    let oldFiles = [];
    try {
      const old = JSON.parse(await readFile(resolve(outDir, MANIFEST), "utf8"));
      if (old.application === "forma-f3d" && Array.isArray(old.outputs)) oldFiles = old.outputs;
    } catch (error) {
      if (error.code !== "ENOENT") throw new Error("无法读取目录内的设计记录，请选择其他保存目录。");
    }
    const stale = OPTIONAL.filter(name => oldFiles.includes(name) && !outputs.includes(name));
    const changes = [...outputs, ...stale, MANIFEST];
    for (const name of changes) {
      try {
        const target = resolve(outDir, name);
        if (!(await lstat(target)).isFile()) throw new Error("无法覆盖 " + name + "，请选择其他保存目录。");
        if (name === MANIFEST ? !oldFiles.length : !oldFiles.includes(name)) {
          throw new Error(name + " 并非上次生成的文件，请选择其他保存目录。");
        }
        await copyFile(target, resolve(lock, name), constants.COPYFILE_FICLONE);
        previous.add(name);
      } catch (error) {
        if (error.code !== "ENOENT") throw error;
      }
    }
    for (const name of changes) {
      const target = resolve(outDir, name);
      if (stale.includes(name)) {
        if (!previous.has(name)) continue;
        await rm(target);
      } else {
        await rename(resolve(stage, name), target);
      }
      published.push(name);
    }
  } catch (error) {
    for (const name of published) {
      const dest = resolve(outDir, name);
      if (previous.has(name)) await rename(resolve(lock, name), dest);
      else await rm(dest);
    }
    await rm(lock, { recursive: true, force: true });
    throw error;
  }
  await rm(lock, { recursive: true, force: true });
}

const DRAW_TOOL = fileURLToPath(new URL("./drawing.py", import.meta.url));

function localEnv() {
  const env = { ...process.env };
  delete env.OPENAI_API_KEY;
  delete env.FORMA_AI_COMMAND;
  env.LP_NUM_THREADS ??= "2";
  return env;
}

function drawing(args) {
  return promisify(execFile)("/usr/bin/python3", [DRAW_TOOL, ...args],
    { env:localEnv(), timeout:60000, maxBuffer:1048576, killSignal:"SIGKILL" });
}

async function saveScene(scene, outDir, mode, parent) {
  await mkdir(outDir, { recursive: true });
  const stage = await mkdtemp(resolve(outDir, ".forma-build-"));
  try {
    const glb = resolve(stage, "model.glb");
    const png = resolve(stage, "f3d.png");
    const outputs = [...REQUIRED];
    await writeFile(resolve(stage, "model.forma"), scene.script.trim() + "\n");
    await writeFile(glb, scene.glb);
    await writeFile(resolve(stage, "forma.png"), scene.preview);
    await writeFile(resolve(stage, "blueprint.svg"), scene.drawing);
    if (scene.part) {
      await writeFile(resolve(stage, "model.fpart"), JSON.stringify(scene.part, null, 2) + "\n");
      outputs.push("model.fpart");
      // These vector exports are optional on machines without the drawing packages.
      for (const file of ["dimensions.pdf", "outline.dxf"]) {
        try {
          await drawing(["part", resolve(stage, "model.fpart"), resolve(stage,file)]);
          if (!(await lstat(resolve(stage,file))).size) throw new Error();
          outputs.push(file);
        } catch {
          scene.metrics.warnings.push(file + " 未生成，请检查图纸组件。");
        }
      }
    }
    if (scene.stl) {
      await writeFile(resolve(stage, "model.stl"), scene.stl);
      outputs.push("model.stl");
    }
    if (scene.operations) {
      await writeFile(resolve(stage, "source.step"),scene.original);
      outputs.push("source.step");
      const features = { operations:scene.operations, originalBounds:scene.originalBounds, stock:scene.stock };
      const record = JSON.stringify(features)+"\n";
      if (Buffer.byteLength(record) > 256 * 1024) throw new Error("特征记录超过 256 KiB，请减少轮廓点或分步加工。");
      await writeFile(resolve(stage,"operations.json"), record);
      outputs.push("operations.json");
    }
    if (scene.step?.length) {
      await writeFile(resolve(stage, "model.step"), scene.step);
      outputs.push("model.step");
      if (scene.operations && scene.metrics.faceCount <= 900) {
        try {
          await drawing(["project",resolve(stage,"model.step"),resolve(stage,"dimensions.pdf")]);
          if (!(await lstat(resolve(stage,"dimensions.pdf"))).size) throw new Error();
          outputs.push("dimensions.pdf");
        } catch {
          scene.metrics.warnings.push("未生成三视图 PDF，可在看图时用三维测量。");
        }
      }
    }
    const env = localEnv();
    try {
      // A preceding renderer can briefly hold memory while its buffers are freed.
      for (let attempt = 0; attempt <= 2; attempt++) {
        const memory = await readFile("/proc/meminfo","utf8").catch(() => "");
        const available = Number(memory.match(/^MemAvailable:\s+(\d+)/m)?.[1] || Infinity);
        if (available >= 768*1024) break;
        if (attempt === 2) throw new Error("memory");
        await new Promise(resolve => setTimeout(resolve, 300));
      }
      await promisify(execFile)("f3d-clip",
        ["--rendering-backend=egl", "--resolution=960,720", "--filename=false", "--grid=false",
         "--axis=false", "--background-color=#e7edf5", "--light-intensity=1.3", "--ambient-occlusion",
         "--camera-direction=-0.55,-0.82,-1", "--camera-orthographic=true", glb, "--output", png],
        { env, timeout: 30000, killSignal: "SIGKILL" });
      const bytes = await readFile(png);
      if (bytes.length < 40 || !bytes.subarray(0,8).equals(Buffer.from("89504e470d0a1a0a","hex")) ||
          !bytes.subarray(-8,-4).equals(Buffer.from("IEND"))) throw new Error("preview");
      outputs.push("f3d.png");
    } catch (error) {
      // The validated model and Forma views are useful even without a GPU or F3D.
      const reason = error.message === "memory" ? "可用内存不足" :
        error.code === "ENOENT" ? "缺少 F3D 或渲染结果" :
        error.message === "preview" ? "预览图不完整" :
        error.killed ? "渲染超时" : "渲染未完成";
      scene.metrics.warnings.push(reason + "，未生成 F3D 缩略图，三维模型和四视图已保留。");
    }
    const manifest = {
      application: "forma-f3d", version: 1, created: new Date().toISOString(), parent, mode, outputs,
      attempts: scene.attempts ?? 0, metrics: scene.metrics, parts: scene.parts, targets: scene.targets,
    };
    await writeFile(resolve(stage, MANIFEST), JSON.stringify(manifest, null, 2) + "\n");
    await publish(stage, outDir, outputs);
    return outputs;
  } finally {
    await rm(stage, { recursive: true, force: true });
  }
}

async function generate(args, question = false) {
  const options = Object.fromEntries(
    ["out-dir", "script", "part", "image", "prompt", "prompt-file", "base", "operations", "targets", "page", "parent", "history"].map(k => [k, { type: "string" }]));
  options.progress = { type: "boolean" };
  options.image.multiple = true;
  options.page.multiple = true;
  const { values: opts } = parseArgs({ args, options });
  if (!opts.base || extname(opts.base).toLowerCase()!==".ff3d") return generateParsed(opts,question);
  if (opts.history || opts.parent) throw new Error("打开完整工程会自动读取版本信息，无需另行指定。");
  const tmp=await mkdtemp(resolve(tmpdir(),"forma-project-"));
  try {
    const folder=resolve(tmp,"design");
    const helper=fileURLToPath(new URL("./project.py",import.meta.url));
    let data;
    try {
      const {stdout}=await promisify(execFile)("python3",[helper,"open",resolve(opts.base),folder],
        {env:localEnv(),timeout:30000,maxBuffer:1048576});
      data=JSON.parse(stdout);
    } catch {
      throw new Error("无法打开完整工程，请核对文件大小和内容。");
    }
    const useStep=question || data.mode==="step" || opts.operations;
    const target=useStep ? (data.outputs.includes("model.step") ? "model.step" : "model.glb")
      : data.outputs.includes("model.fpart") ? "model.fpart" : "model.forma";
    opts.base=resolve(folder,target);
    if (!question) {
      opts.parent=data.created || undefined;
      if (data.mode==="step" && !opts.operations && data.outputs.includes("source.step")) {
        opts.history=resolve(folder,"operations.json");
      }
    }
    await generateParsed(opts,question);
  } finally {
    await rm(tmp,{recursive:true,force:true});
  }
}

async function generateParsed(opts,question) {
  const outDir = resolve(opts["out-dir"] || "./forma-f3d-run");
  const progress = text => { if (opts.progress) console.error(text); };
  if (opts["prompt-file"] && opts.prompt !== undefined) throw new Error("请只使用一种方式提供描述。");
  let requirements = opts["prompt-file"] ? await readText(opts["prompt-file"]) : (opts.prompt || "").trim();
  if (question && (opts["out-dir"] || opts.operations || opts.part || opts.script || opts.targets ||
      opts.history || opts.parent || !(opts.image || opts.base))) {
    throw new Error("读图需要 --image 或 --base，可选 --prompt 提问。");
  }
  const direct = opts.script || opts.part;
  if ((direct && (opts.image || opts.base || requirements)) || (opts.script && opts.part)) {
    throw new Error("本地重建请只选择脚本或参数工程。要用 AI 修改，请使用 --base 和 --prompt。");
  }
  const swTypes = question ? [".sldprt", ".sldasm"] : [".sldprt"];
  const swPart = opts.base && swTypes.includes(extname(opts.base).toLowerCase());
  const step = opts.base && (swPart || [".step", ".stp"].includes(extname(opts.base).toLowerCase()));
  if (opts.base && !question) {
    const resolved = await realpath(opts.base).catch(() => resolve(opts.base));
    const target = await realpath(outDir).catch(() => outDir);
    if (["model.step", "source.step", "model.forma", "model.fpart"].some(name => resolve(target,name) === resolved)) {
      throw new Error("请另选目录以保留原 STEP 或设计文件。");
    }
  }
  const targets = opts.targets?.split(",");
  if (targets && (!opts.base || extname(opts.base).toLowerCase() !== ".forma")) {
    throw new Error("按名称修改部件需要 .forma 原设计。");
  }
  if (opts.history && (!step || swPart || opts.operations || !requirements)) {
    throw new Error("历史特征需要同一目录的 model.step 和修改说明。");
  }
  if (opts.operations && ((!step && !opts.part) || requirements || opts.image)) throw new Error("操作文件须搭配 STEP 或基体参数工程。");
  if (!question && step && !requirements && !opts.operations) throw new Error("请描述需要在 STEP 上添加的特征。");
  if (!question && !direct && !opts.image && !requirements && !opts.operations) throw new Error("请输入建模描述、选择参考图或提供脚本。");

  if (opts.parent && !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(opts.parent)) {
    throw new Error("上个版本的创建时间格式有误。");
  }
  const images = opts.image ?? [];
  if (images.length>6) throw new Error("一次最多提供 6 张参考图。");
  const sheets = images.map(path => [".pdf",".dxf",".svg"].includes(extname(path).toLowerCase()));
  const pages = opts.page ?? [];
  if (pages.length > sheets.filter(Boolean).length || !pages.every(n => /^[1-9]\d{0,5}$/.test(n))) {
    throw new Error("页码仅适用于图纸，请输入从 1 开始的整数。");
  }
  let scratch;
  try {
    if (question || sheets.some(Boolean) || swPart) scratch = await mkdtemp(resolve(tmpdir(),"forma-input-"));
    if (swPart) {
      progress("正在本机将 SolidWorks 文件转为 STEP 并核对实体");
      const reader = fileURLToPath(new URL("./sw_import.py", import.meta.url));
      try {
        const { stdout } = await promisify(execFile)("/usr/bin/python3",
          [reader, resolve(opts.base), scratch, "solid"],
          { env:localEnv(), timeout:205000, maxBuffer:1048576, killSignal:"SIGKILL" });
        opts.conversionNotes = JSON.parse(stdout).notices;
        opts.base = resolve(scratch, "model.step");
      } catch (err) {
        throw new Error(err.stderr?.trim().slice(-220) || "无法读取该 SolidWorks 文件。请尝试另存为 STEP。");
      }
    }
    let nextPage = 0;
    for (let i=0; i<images.length; i++) {
      if (!sheets[i]) continue;
      const preview = resolve(scratch,"sheet-"+i+".png");
      const page = pages[nextPage++] ?? "1";
      progress("正在本机预览第 "+(i+1)+" 张图纸的第 "+page+" 页");
      try { await drawing(["preview",resolve(images[i]),preview,page]); }
      catch (err) { throw new Error(err.stderr?.trim().slice(-180) || "请检查图纸格式和页码。"); }
      images[i] = preview;
      requirements = "参考图 "+(i+1)+" 是工程图第 "+page+" 页。"+
        (question ? "请按标注读图。\n" : "按标注尺寸与孔位建模，同一零件的不同视图只建一次，忽略图框和标注线。\n") + requirements;
    }
    opts.image = images.length > 1 ? images : images[0];
    if (question) await readDrawing(opts, requirements, scratch, localEnv(), progress);
    else await generateResult(opts, { direct, step, targets, requirements, outDir, progress });
  } finally {
    if (scratch) await rm(scratch, { recursive:true, force:true });
  }
}

async function generateResult(opts, { direct, step, targets, requirements, outDir, progress }) {
  let scene;
  if (direct) {
    progress("正在重建并检查零件");
    const design = opts.part ? await compilePart(await readText(opts.part)) : { script: await readFile(opts.script, "utf8") };
    if (opts.operations) {
      scene = await buildStock(design.part,stepOperations(await readText(opts.operations),true));
    } else {
      const stl = opts.script && /\bload\(\s*"model\.stl"/.test(design.script)
        ? await readFile(resolve(dirname(opts.script), "model.stl")) : null;
      scene = { ...design, ...await buildScene(design.script, stl), stl };
    }
  } else if (step) {
    scene = opts.operations
      ? await modifyStep(opts.base, stepOperations(await readText(opts.operations), true))
      : await generateStep({ basePath: opts.base, historyPath:opts.history, requirements, imagePath: opts.image, progress });
  } else {
    scene = await generateDesign({
      requirements, imagePath: opts.image, basePath: opts.base, spec: await getSpec(),
      render: buildScene, progress, targets,
    });
  }
  const mode = scene.operations ? "step" : opts.part ? "part" : opts.script ? "script" : opts.base ? "edit" : opts.image ? "image" : "text";
  progress("正在生成 STEP、工程图和 F3D 预览");
  await exactPart(scene);
  if (opts.conversionNotes) scene.metrics.warnings.push(...opts.conversionNotes);
  const outputs = await saveScene(scene, outDir, mode, opts.parent);
  console.log(JSON.stringify({
    outDir, mode, attempts: scene.attempts ?? 0,
    script: resolve(outDir, "model.forma"),
    project: scene.part ? resolve(outDir, "model.fpart") : null,
    step: scene.step?.length ? resolve(outDir, "model.step") : null,
    glb: resolve(outDir, "model.glb"),
    formaPreview: resolve(outDir, "forma.png"),
    f3dPreview: outputs.includes("f3d.png") ? resolve(outDir,"f3d.png") : null,
    blueprint: resolve(outDir, "blueprint.svg"),
    dimensions: outputs.includes("dimensions.pdf") ? resolve(outDir,"dimensions.pdf") : null,
    outline: outputs.includes("outline.dxf") ? resolve(outDir,"outline.dxf") : null,
    observation: scene.observation, metrics: scene.metrics, parts: scene.parts,
  }, null, 2));
}

async function main() {
  const args = process.argv.slice(2);
  if (args.length === 0 || args[0] === "--help" || args[0] === "help" || args[1] === "--help") {
    printHelp();
    return;
  }
  if (!["generate","ask"].includes(args[0])) throw new Error("请使用 generate 生成模型或 ask 读图。");
  await generate(args.slice(1), args[0]==="ask");
}

main().catch((error) => {
  let reason = String(error.message || error).split("; accepted:")[0];
  reason = reason.replace(/line (\d+):/g, "第 $1 行 ")
    .replace(/unknown (?:pipeline op|function) '([^']+)'(?: \(did you mean '[^']+'\?\))?/g, "不支持操作 $1")
    .replace(/requires positive dimensions/g, "的尺寸必须为正数")
    .replace(/ENOENT: no such file or directory, open/g, "找不到文件")
    .replace(/ENOENT: no such file or directory, stat/g, "找不到文件");
  console.error("forma-f3d: " + reason.slice(0, 650));
  process.exitCode = 1;
});
