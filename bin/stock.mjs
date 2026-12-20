// Shared input validator for simple plates and the stock of a feature model.
import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";

export function compilePart(text, previous) {
  const bridge = fileURLToPath(new URL("./part-bridge.py", import.meta.url));
  return new Promise((resolve, reject) => {
    const env = { ...process.env };
    delete env.OPENAI_API_KEY;
    delete env.FORMA_AI_COMMAND;
    const constrained = previous?.constraints?.length || previous?.active || previous?.configurations?.length;
    const input = constrained ? JSON.stringify({previous, edit:JSON.parse(text)}) : text;
    const child = execFile("python3", constrained ? [bridge, "--edit"] : [bridge], { env, timeout: 10000, maxBuffer: 1024 * 1024 },
      (error, stdout, stderr) => {
        if (error) {
          reject(new Error(error.code === 1 && !stderr.includes("Traceback") && stderr.trim()
            ? stderr.trim().slice(0, 400) : "无法校验零件参数，请检查 Python 和输入尺寸。"));
          return;
        }
        try {
          resolve(JSON.parse(stdout));
        } catch {
          reject(new Error("无法解析零件参数。"));
        }
      });
    child.stdin.on("error", () => {});
    child.stdin.end(input);
  });
}

export async function amendStock(stock, patch) {
  const fields = stock.profile === "circle"
    ? ["width", "depth", "edge"] : ["width", "height", "depth", "corner", "edge"];
  if (!patch || typeof patch !== "object" || Array.isArray(patch) ||
      !Object.keys(patch).every(k => fields.includes(k) && Number.isFinite(patch[k]))) {
    throw new Error("基体只允许修改尺寸，圆盘用 width 表示直径。");
  }
  const changed = {...stock, ...patch};
  if (changed.profile === "circle") changed.height = changed.width;
  return (await compilePart(JSON.stringify(changed),stock)).part;
}
