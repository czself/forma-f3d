// Export the tessellation of the active STEP result. The exact STEP is copied separately.
import { readFile, writeFile } from "node:fs/promises";
import { extname } from "node:path";
import { loadForma } from "forma-3d";

const [source, target] = process.argv.slice(2);
const format = extname(target).slice(1).toLowerCase();
if (!["obj", "3mf", "glb", "png", "svg", "stl"].includes(format)) throw new Error("请选择网格或预览格式。");
const session = (await loadForma()).createSession();
try {
  session.insertAsset("model.stl", await readFile(source));
  const result = session.eval('units("mm")\npart=load("model.stl",yup=false)', {strict:true});
  if (!result.ok) throw new Error("无法读取预览网格。");
  const data = format === "svg" ? session.exportSceneSvg()
    : format === "png" ? session.exportScenePngBytes(1200, "quad")
    : session.exportSceneBytes(format);
  await writeFile(target, data);
} finally {
  session.free();
}
