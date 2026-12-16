// A selected component edit may replace only that assignment in the existing script.
// Compare the compiled meshes too: a later part could refer to the changed name.
export async function focusedEdit(script, names, render) {
  const selected = new Set(names);
  if (!names.length || names.length > 100 || names.length !== selected.size ||
      !names.every(n => /^[A-Za-z][A-Za-z0-9_]{0,79}$/.test(n))) {
    throw new Error("请选择 1 到 100 个不同的部件。");
  }
  const lines = script.split(/\r?\n/);
  const indexes = new Map();
  for (const [i, line] of lines.entries()) {
    const name = line.match(/^\s*([A-Za-z][A-Za-z0-9_]*)\s*=/)?.[1];
    if (!selected.has(name)) continue;
    if (indexes.has(name) || /^\s*\|/.test(lines[i+1] || "")) {
      throw new Error("单独修改需要每个部件使用一行独立定义，请改用整体 AI 修改。");
    }
    indexes.set(name, i);
  }
  if (indexes.size !== selected.size) throw new Error("未找到所选部件定义，请重新打开模型。");
  if (/\bload\s*\(/.test(script)) throw new Error("载入外部资源的设计不能按名称修改。");
  const before = new Map(Object.entries((await render(script, null, "only")).hashes));
  if (names.some(n => !before.has(n))) throw new Error("所选名称不对应可见部件。");
  return {
    prompt: [
      "IMPORTANT: SELECTIVE EDIT OVERRIDES ALL OUTPUT FORMAT RULES ABOVE.",
      "Change ONLY these named parts: " + JSON.stringify(names),
      'Return only one JSON object {"changes":{"part_name":"right hand side of its updated assignment"}}.',
      "Include each selected name once. Each value must be a complete SINGLE-LINE Forma-Pipe expression,",
      "without the variable name or equals sign at the start. Retain original positioning, material, dimensions,",
      "and expressions unless requested otherwise. The application keeps every other line verbatim.",
      "Use existing variables, no new assignments or hidden objects. For colour changes update mat() in place.",
      "The requested edit applies only to the selection. Do not rewrite the full design.",
    ].join("\n"),
    apply(reply) {
      let patch;
      try { patch = JSON.parse(reply.trim().replace(/^```(?:json)?\s*/i, "").replace(/```$/, "")).changes; }
      catch { throw new Error("只返回带有 changes 字段的 JSON。"); }
      if (!patch || typeof patch !== "object" || Array.isArray(patch) ||
          Object.keys(patch).length !== selected.size) throw new Error("返回的部件数量不正确。");
      const revised = [...lines];
      for (const name of names) {
        const value = patch[name];
        if (!Object.hasOwn(patch, name) || typeof value !== "string" || !value.trim() ||
            value.length > 16000 || /[\n\r;#\0]|\b(?:import|load|require)\b/.test(value)) {
          throw new Error("请给 " + name + " 提供一行独立的几何表达式。");
        }
        revised[indexes.get(name)] = name + " = " + value.trim();
      }
      return { script: revised.join("\n") };
    },
    verify(scene) {
      const after = new Map(Object.entries(scene.hashes));
      if (before.size !== after.size || [...before.keys()].some(key => !after.has(key))) {
        throw new Error("需要保留所有部件和原有名称。");
      }
      for (const [key, hash] of before) {
        if (!selected.has(key) && after.get(key) !== hash) {
          throw new Error("未选部件 " + key + " 发生变化，请保留其原有位置、形状和颜色。");
        }
      }
      if (names.every(key => before.get(key) === after.get(key))) {
        throw new Error("修改没有产生可见变化，请按要求调整所选部件。");
      }
    },
  };
}
