import test from "node:test";
import assert from "node:assert/strict";
import {geometryForQuestion} from "../bin/ai-reader.mjs";

test("读图保留平面位置与面积，过滤描述字段并标记截断", () => {
  const planes = Array.from({length:42}, (_, i) =>
    ({face:"+Z", plane:i, area:80-i, center:[2,3,i], label:"private-marker"}));
  const data = geometryForQuestion({metrics:{bodies:1, planes, notes:"private-marker"}});
  assert.equal(data.planes.length,40);
  assert.equal(data.planesTruncated,true);
  assert.deepEqual(data.planes[2], {face:"+Z",plane:2,area:78,center:[2,3,2]});
  assert.doesNotMatch(JSON.stringify(data), /private-marker/);
  assert.equal(planes.length,42);
  const short = geometryForQuestion({metrics:{bodies:1, planes:planes.slice(0,1), planesTruncated:true}});
  assert.equal(short.planesTruncated,true);
});

test("装配摘要只含用于位置核对的数值，不使用源文件中的部件名", () => {
  const body = {min:[1,0,0],max:[4,5,6],size:[3,5,6],center:[2,3,4],volume:10,valid:true};
  const data = geometryForQuestion({metrics:{bodies:2},parts:{
    "private-marker":{...body,path:"/private-marker"}, "实体 2":{...body,valid:false},
  }});
  assert.deepEqual(data.parts[0],{...body,id:1});
  assert.equal(data.parts[1].valid,false);
  assert.doesNotMatch(JSON.stringify(data), /private-marker/);
});
