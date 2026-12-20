// Send only user-approved instructions and numerical sheet-metal parameters.
import { readFileSync } from "node:fs";
import { requestModel } from "./ai-provider.mjs";

try {
  const { instruction, sheet } = JSON.parse(readFileSync(0, "utf8"));
  if (typeof instruction !== "string" || !instruction.trim() || instruction.length > 2400 ||
      !sheet || JSON.stringify(sheet).length > 64000) throw Error();
  const prompt = [
    "根据用户指令修改等宽平行折弯钣金。只输出一个完整 JSON 对象，字段完全沿用输入。不生成文件名或代码。",
    "尺寸单位 mm。width 为板宽 Y。thickness 板厚，radius 折弯内半径，k 为 0 至 1 的中性层系数。lengths 是 1 至 20 个正数，表示切点之间直段长度。angles 是每两段之间的转角，数量为直段数减一。正角向上转，负角向下转，绝对值 0.5 到 175 度。",
    "holes 是最多 96 个孔。每个孔都用 {panel:直段序号从1开始,x:该段起点至孔中心,y:板宽下边至中心,diameter:孔径,travel:长圆孔两圆心距或圆孔0,alongWidth:槽沿板宽为true否则false}。孔须完全在该直段内并且互不重叠。",
    "用户未要求的字段保持原值。如果不能表达该形状，请返回空对象，不要猜测。",
    "当前参数 " + JSON.stringify(sheet),
    "用户要求 " + JSON.stringify(instruction.trim()),
  ].join("\n");
  process.stdout.write(await requestModel({prompt, readOnly: true}));
} catch {
  process.stderr.write("AI 没有返回可用的钣金方案。");
  process.exitCode = 1;
}
