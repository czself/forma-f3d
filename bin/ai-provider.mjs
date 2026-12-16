import { execFile } from "node:child_process";
import { readFile, stat } from "node:fs/promises";
import { extname, resolve } from "node:path";

const MAX_REPLY = 8 * 1024 * 1024;
const IMAGE_TYPES = new Map([
  [".jpg", "jpeg"], [".jpeg", "jpeg"], [".png", "png"],
  [".gif", "gif"], [".webp", "webp"], [".bmp", "bmp"],
]);

function runLocal(command, prompt, images) {
  return new Promise((resolveOutput, reject) => {
    const child = execFile("sh", ["-c", command], {
      timeout: 120000, maxBuffer: MAX_REPLY, killSignal: "SIGKILL",
    }, (error, stdout) => {
      if (!error) return resolveOutput(stdout);
      if (error.killed) return reject(new Error("本地 AI 命令超时。"));
      reject(new Error(`本地 AI 命令失败（${error.signal ?? error.code}）。`));
    });
    child.stdin.on("error", (error) => {
      if (error.code !== "EPIPE") reject(new Error("无法向本地 AI 命令传入建模要求。"));
    });
    const message = { image:images[0] ?? null, prompt };
    if (images.length > 1) message.images = images;
    child.stdin.end(JSON.stringify(message) + "\n");
  });
}

async function imageUrl(path) {
  const type = IMAGE_TYPES.get(extname(path).toLowerCase());
  if (!type) throw new Error("请使用 PNG、JPEG、WebP、GIF 或 BMP 参考图。");
  const info = await stat(path);
  if (!info.isFile() || !info.size) throw new Error("请选择有效的参考图片。");
  if (info.size > 20 * 1024 * 1024) throw new Error("请将参考图缩小到 20 MB 以内。");
  return `data:image/${type};base64,${await readFile(path, "base64")}`;
}

function requestBody(model, prompt, images, responses) {
  if (responses) {
    const content = [{ type: "input_text", text: prompt }];
    for (const image of images) content.push({ type: "input_image", image_url: image });
    return {
      model, input: [{ role: "user", content }],
      ...(process.env.FORMA_AI_REASONING === "auto" ? {} : { reasoning: { effort: process.env.FORMA_AI_REASONING || "high" } }),
    };
  }
  const content = images.length
    ? [{ type: "text", text: prompt }, ...images.map(url => ({ type: "image_url", image_url: { url } }))]
    : prompt;
  const effort = process.env.FORMA_AI_REASONING;
  return { model, ...(effort && effort !== "auto" ? { reasoning_effort: effort } : {}), messages: [{ role: "user", content }] };
}

function parseReply(data) {
  let value;
  try {
    value = JSON.parse(data);
  } catch {
    throw new Error("无法解析 AI 返回的数据，请检查接口协议。");
  }
  if (value?.error || value?.status === "failed" || value?.choices?.[0]?.finish_reason === "content_filter") throw new Error("AI 供应商处理请求失败。");
  if (value?.status === "incomplete" || value?.choices?.[0]?.finish_reason === "length") {
    throw new Error("AI 返回内容被截断，请简化建模要求。");
  }
  return value;
}

function textContent(content) {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .filter(part => typeof part?.text === "string" && (!part.type || ["text", "output_text"].includes(part.type)))
    .map(part => part.text).join("");
}

function messageText(reply) {
  if (typeof reply?.output_text === "string" && reply.output_text) return reply.output_text;
  if (Array.isArray(reply?.output)) {
    return reply.output.filter(item => !item?.type || item.type === "message")
      .map(item => textContent(item?.content)).join("");
  }
  return textContent(reply?.choices?.[0]?.message?.content);
}

// Some compatible providers send SSE even for requests without stream=true.
// A final snapshot repeats earlier deltas and must not be appended to them.
function streamReader() {
  let deltas="", completedParts="", eventType;
  return line => {
    if (!line) eventType=undefined;
    if (line.startsWith("event:")) eventType=line.slice(6).trim();
    if (!line.startsWith("data:")) return;
    const data=line.slice(5).trim();
    if (!data) return;
    if (data==="[DONE]") return completedParts || deltas;
    const event=parseReply(data);
    const type=event?.type ?? eventType;
    if (["error","response.failed","response.incomplete","response.cancelled"].includes(type)) {
      throw new Error("AI 生成中断，请重试。");
    }
    if (type==="response.completed") {
      if (event.response?.error || ["incomplete","failed","cancelled"].includes(event.response?.status)) {
        throw new Error("AI 生成中断，请重试。");
      }
      return messageText(event.response) || deltas || completedParts;
    }
    if (type==="response.output_text.delta") deltas+=textContent(event.delta);
    if (type==="response.output_text.done") completedParts+=textContent(event.text);
    deltas+=textContent(event?.choices?.[0]?.delta?.content);
    if (event?.choices?.[0]?.finish_reason==="stop") return completedParts || deltas;
  };
}

async function readReply(response) {
  if (!response.ok) {
    await response.body?.cancel();
    throw new Error(`AI 请求失败（HTTP ${response.status}），请检查供应商配置和额度。`);
  }
  if (!response.body) throw new Error("AI 供应商返回了空响应。");
  const decode=new TextDecoder();
  const readLine=streamReader();
  let size=0, pending="", sse=false, scanned=0;
  for await (const chunk of response.body) {
    size+=chunk.length;
    if (size>MAX_REPLY) throw new Error("AI 返回内容过大，请简化建模要求。");
    pending+=decode.decode(chunk,{stream:true});
    // Compatible gateways sometimes use the wrong Content-Type and can leave the
    // socket open after response.completed. Parse complete lines as they arrive.
    if (!sse && /^(?:data:|event:|:)/.test(pending.trimStart())) {
      sse=true;
      pending=pending.trimStart();
    }
    if (!sse) continue;
    let offset=0;
    for (let i=scanned; i<pending.length; ++i) {
      if (pending[i]!=="\n" && pending[i]!=="\r") continue;
      if (pending[i]==="\r" && i+1===pending.length) break;
      const output=readLine(pending.slice(offset,i));
      if (output!==undefined) return output;
      if (pending[i]==="\r" && pending[i+1]==="\n") i++;
      offset=i+1;
    }
    pending=pending.slice(offset);
    scanned=Math.max(0,pending.length-1);
  }
  pending+=decode.decode();
  if (sse) {
    const output=readLine(pending.trimEnd());
    if (output===undefined) throw new Error("AI 返回内容被截断，请重试。");
    return output;
  }
  return messageText(parseReply(pending));
}

async function runHttp(prompt, imagePaths) {
  const { OPENAI_API_KEY, OPENAI_BASE_URL, FORMA_AI_MODEL, FORMA_AI_PROTOCOL } = process.env;
  if (!OPENAI_API_KEY || !FORMA_AI_MODEL) throw new Error("请先配置 AI 供应商和模型。");
  const responses = FORMA_AI_PROTOCOL === "responses";
  const baseUrl = (OPENAI_BASE_URL || "https://api.openai.com/v1").replace(/\/+$/, "");
  const suffix = responses ? "/responses" : "/chat/completions";
  const endpoint = baseUrl.endsWith(suffix) ? baseUrl : baseUrl + suffix;
  const images = [];
  for (const path of imagePaths) images.push(await imageUrl(path));
  const signal = AbortSignal.timeout(180000);
  try {
    const response = await fetch(endpoint, {
      method: "POST", redirect: "error",
      signal,
      headers: {
        authorization: `Bearer ${OPENAI_API_KEY}`,
        "content-type": "application/json",
      },
      body: JSON.stringify(requestBody(FORMA_AI_MODEL, prompt, images, responses)),
    });
    return await readReply(response);
  } catch (error) {
    if (signal.aborted) throw new Error("AI 请求超时，请稍后重试。");
    if (error instanceof TypeError) throw new Error("无法连接 AI 服务，请检查网络和供应商地址。");
    throw error;
  }
}

export async function requestModel({ prompt, imagePath = null, readOnly = false }) {
  if (typeof prompt !== "string" || !prompt.trim()) throw new Error("请输入建模要求。");
  if (Buffer.byteLength(prompt) > 1024 * 1024) throw new Error("建模要求过长，请精简后重试。");
  const files = !imagePath ? [] : Array.isArray(imagePath) ? imagePath : [imagePath];
  if (files.length>6) throw new Error("一次最多提供 6 张参考图。");
  const images = files.map(path => resolve(path));
  let size = 0;
  for (const path of images) {
    const info = await stat(path);
    if (!info.isFile() || !info.size || info.size>20*1024*1024) throw new Error("每张参考图需为 20 MB 以内的有效图片。");
    size += info.size;
  }
  if (size>32*1024*1024) throw new Error("多张参考图合计超过 32 MB，请压缩或减少图片。");
  if (files.length > 1) {
    prompt += "\n共 " + files.length + " 张参考图，按发送顺序编号。";
    prompt += readOnly
      ? "请按图号区分依据，遇到同一尺寸标注不一致时指出差异，不要自行取舍。"
      : "请对照处理同一件物体的不同方向、局部和图纸，不要重复创建零件。"
        + "优先使用用户明确要求和图中标注的尺寸，不要按不同照片的像素比例推断绝对大小。若用户明确要求装配或多个物体，以用户要求为准。";
  }
  const text = process.env.FORMA_AI_COMMAND
    ? await runLocal(process.env.FORMA_AI_COMMAND, prompt, images)
    : await runHttp(prompt, images);
  if (!text.trim()) throw new Error(readOnly ? "AI 未返回读图结果。" : "AI 未返回建模脚本。");
  return text;
}
