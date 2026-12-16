import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { createServer } from "node:http";
import { once } from "node:events";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import { promisify } from "node:util";

const run = promisify(execFile);
const cwd = fileURLToPath(new URL("../", import.meta.url));
const prompt = "做一个绿色座椅";
const fenced = "```forma\nseat = box(40, 40, 5)\n```";

// Isolate the adapter from the user's environment, including configured providers.
async function invoke(env, imagePath) {
  const source = `
    import {requestModel} from "./bin/ai-provider.mjs";
    try {
      process.stdout.write(await requestModel(${JSON.stringify({prompt, imagePath})}));
    } catch (err) {
      console.error(err.message);
      process.exitCode = 1;
    }
  `;
  const result = await run(process.execPath, ["--input-type=module", "-e", source], {
    cwd, env: { PATH: "/usr/bin:/bin", ...env }, timeout: 10000,
  });
  return result.stdout;
}

async function serverFixture(t, protocol, body, status = 200) {
  const calls = [];
  const server = createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    calls.push({ path: req.url, body: JSON.parse(Buffer.concat(chunks).toString()) });
    if (typeof body === "function") return body(res);
    res.writeHead(status, { "content-type": typeof body === "string" ? "text/event-stream" : "application/json" });
    res.end(typeof body === "string" ? body : JSON.stringify(body));
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => server.close());
  const env = {
    OPENAI_BASE_URL: `http://127.0.0.1:${server.address().port}/v1/`,
    OPENAI_API_KEY: "local-dummy",
    FORMA_AI_MODEL: "test-only",
    FORMA_AI_PROTOCOL: protocol,
    FORMA_AI_REASONING: "high",
  };
  return { env, calls };
}

test("Responses 纯文字请求保留代码围栏，拼接文字并跳过推理", async t => {
  const { env, calls } = await serverFixture(t, "responses", {
    output: [
      { type: "reasoning", content: [{ type: "reasoning_text", text: "ignore" }] },
      { type: "message", content: [
        { type: "output_text", text: fenced.slice(0, 9) },
        { type: "output_text", text: fenced.slice(9) },
      ] },
    ],
  });
  assert.equal(await invoke(env), fenced);
  assert.deepEqual(calls, [{
    path: "/v1/responses",
    body: {
      model: "test-only", reasoning: { effort: "high" },
      input: [{ role: "user", content: [{ type: "input_text", text: prompt }] }],
    },
  }]);
});

test("Responses 图文与 SSE 增量，完成事件不重复拼接", async t => {
  const { env, calls } = await serverFixture(t, "responses", [
    ": keepalive",
    'event: response.output_text.delta\r\ndata: {"delta":"绿色"}',
    'data: {"type":"response.output_text.delta","delta":"座椅"}',
    'data: {"type":"response.output_text.done","text":"绿色座椅"}',
    'data: {"type":"response.completed","response":{}}',
  ].join("\r\n\r\n"));
  assert.equal(await invoke(env, "test-chair.jpg"), "绿色座椅");
  const content = calls[0].body.input[0].content;
  assert.equal(content[0].text, prompt);
  assert.equal(content[1].type, "input_image");
  assert.match(content[1].image_url, /^data:image\/jpeg;base64,\/9j/);
});

test("Chat Completions 图文 JSON 支持完整端点", async t => {
  const { env, calls } = await serverFixture(t, "chat-completions", {
    choices: [{ message: { content: fenced } }],
  });
  env.OPENAI_BASE_URL += "chat/completions";
  assert.equal(await invoke(env, "test-chair.jpg"), fenced);
  assert.equal(calls[0].path, "/v1/chat/completions");
  const content = calls[0].body.messages[0].content;
  assert.deepEqual(content[0], { type: "text", text: prompt });
  assert.match(content[1].image_url.url, /^data:image\/jpeg;base64,\/9j/);
});

test("Chat Completions 纯文字 SSE 跳过空增量", async t => {
  const { env, calls } = await serverFixture(t, "chat-completions", [
    'data: {"choices":[{"delta":{"role":"assistant"}}]}',
    'data: {"choices":[{"delta":{"content":"绿色"}}]}',
    'data: {"choices":[{"delta":{"content":"座椅"}}]}',
    "data: [DONE]",
  ].join("\n"));
  assert.equal(await invoke(env), "绿色座椅");
  assert.equal(calls[0].body.messages[0].content, prompt);
});

test("Responses SSE 仅有完成快照也可提取文字", async t => {
  const body = "data: " + JSON.stringify({
    type: "response.completed", response: { output_text: fenced },
  });
  const { env } = await serverFixture(t, "responses", body);
  assert.equal(await invoke(env), fenced);
});

test("拒绝超出大小限制的 HTTP 响应", async t => {
  const { env } = await serverFixture(t, "responses", "x".repeat(8 * 1024 * 1024 + 1));
  await assert.rejects(invoke(env), { stderr: /内容过大/ });
});

test("本地命令接收空图片或绝对路径", async () => {
  const env = { FORMA_AI_COMMAND: "cat" };
  assert.deepEqual(JSON.parse(await invoke(env)), { prompt, image: null });
  assert.deepEqual(JSON.parse(await invoke(env, "test-chair.jpg")), {
    prompt, image: cwd + "test-chair.jpg",
  });
});

test("本地命令失败隐藏命令内容和标准错误", async () => {
  await assert.rejects(invoke({ FORMA_AI_COMMAND: "echo private-marker >&2\nexit 42" }), error => {
    assert.match(error.stderr, /42/);
    assert.doesNotMatch(error.stderr, /private-marker/);
    return true;
  });
});

for (const [name, body, status, pattern] of [
  ["HTTP 错误", "private-marker", 403, /403/],
  ["错误 JSON", "private-marker", 200, /无法解析/],
  ["SSE 中途失败", 'data: {"type":"response.output_text.delta","delta":"a"}\n\ndata: {"type":"response.failed","message":"private-marker"}', 200, /中断/],
  ["SSE 连接断开", 'data: {"type":"response.output_text.delta","delta":"private-marker"}',200,/截断/],
  ["SSE 仅结束文本片段", 'data: {"type":"response.output_text.done","text":"private-marker"}',200,/截断/],
  ["空回复", { output_text: " " }, 200, /未返回/],
  ["截断回复", { status: "incomplete", output_text: "private-marker" }, 200, /截断/],
]) {
  test(name, async t => {
    const { env } = await serverFixture(t, "responses", body, status);
    await assert.rejects(invoke(env), error => {
      assert.match(error.stderr, pattern);
      assert.doesNotMatch(error.stderr, /private-marker|local-dummy/);
      return true;
    });
  });
}

for (const protocol of ["responses","chat-completions"]) {
  test(protocol+" 按原顺序发送多张参考图", async t => {
    const {env,calls} = await serverFixture(t,protocol,{output_text:fenced});
    assert.equal(await invoke(env, ["examples/plate.png","test-chair.jpg"]), fenced);
    const body = calls[0].body;
    const pieces = (body.input ?? body.messages)[0].content;
    assert.equal(pieces.length,3);
    assert.ok(pieces[0].text.startsWith(prompt+"\n共 2 张参考图"));
    assert.match(pieces[1].image_url.url ?? pieces[1].image_url,/^data:image\/png;base64,iVBOR/);
    assert.match(pieces[2].image_url.url ?? pieces[2].image_url,/^data:image\/jpeg;base64,\/9j/);
  });
}

test("兼容上游按字节分包且完成后不断开连接", async t => {
  const {env}=await serverFixture(t,"responses",res=>{
    res.writeHead(200,{"content-type":"application/json"});
    const bytes=Buffer.from('event: response.output_text.delta\r\ndata: {"delta":"底座"}\r\n\r\n'+
      'event: response.completed\r\ndata: {"response":{"status":"completed"}}\n\n');
    let offset=0;
    const timer=setInterval(()=>{
      if (offset===bytes.length) { clearInterval(timer); return; }
      res.write(bytes.subarray(offset,++offset));
    },2);
    res.on("close",()=>clearInterval(timer));
  });
  assert.equal(await invoke(env),"底座");
});

test("Chat Completions 支持最后一条 stop 事件带正文",async t=>{
  const {env}=await serverFixture(t,"chat-completions",res=>{
    res.writeHead(200,{"content-type":"text/event-stream"});
    res.write('data: {"choices":[{"finish_reason":"stop","delta":{"content":"25 毫米"}}]}\n\n');
  });
  assert.equal(await invoke(env),"25 毫米");
});
