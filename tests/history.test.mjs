import assert from "node:assert/strict";
import {test} from "node:test";
import {checkOperation, reviseOperations, sameStep} from "../bin/step-history.mjs";
import {geometryForQuestion} from "../bin/ai-reader.mjs";

const hole = {type:"hole",x:0,y:20,diameter:8,depth:0};
const pad = {type:"pad",face:"+X",y:0,z:6,width:16,height:8,depth:3};

test("只改有编号的特征并保留未指定字段，支持停用与恢复", () => {
  const history = [hole,pad];
  const edited = reviseOperations(history, {
    updates:[{index:1,set:{diameter:6}},{index:2,set:{suppressed:true}}],
    operations:[{...hole, y:-20}],
  });
  assert.deepEqual(history,[hole,pad]);
  assert.deepEqual(edited,[{...hole,diameter:6},{...pad,suppressed:true},{...hole,y:-20}]);
  assert.deepEqual(reviseOperations(edited,{updates:[{index:2,set:{suppressed:null}}]})[1],pad);
});

test("停用的无效特征也不能进入记录", () => {
  for (const op of [
    {...hole,x:Infinity}, {...hole,diameter:0}, {...hole,counterbore:10},
    {...hole,counterbore:10,counter_depth:2,depth:2}, {...hole,face:null}, {...hole,z:4},
    {...hole,type:"slot",length:8}, {...hole,type:"boss"}, {...pad,corner:4}, {...pad,height:null},
    {...hole,depth:-2}, {...hole,face:"-X"}, {...hole,type:"slot",length:9,counterbore:0},
  ]) assert.equal(checkOperation({...op,suppressed:true},true),false);
  assert.ok(checkOperation({...hole,diameter:6,counterbore:10,counter_depth:2}));
  assert.ok(checkOperation({...pad,corner:2,plane:58}));
  assert.ok(checkOperation({...pad,suppressed:true},true));
  assert.ok(!checkOperation({...pad,suppressed:false}));
});

test("编号重复、空改动、越界、未知字段一律拒绝", () => {
  const item = {index:1,set:{x:5}};
  for (const p of [[item,item],[{...item,index:0}],[{...item,index:2}],[{index:1,set:{x:0}}],
                    [{index:1,set:{diameter:null,suppressed:true}}],[{index:1,set:{path:"test"}}],[]]) {
    assert.throws(()=>reviseOperations([hole],{updates:p}));
  }
});

test("STEP 文件仅忽略生成时间所在的文件头，不忽略同体积的孔位差异", () => {
  const step = (date,y) => Buffer.from("HEADER;\n"+date+"\nDATA;\n#1=POINT(0,"+y+",0);\nENDSEC;");
  assert.ok(sameStep(step("a",20),step("b",20)));
  assert.ok(!sameStep(step("a",20),step("a",-20)));
  assert.ok(!sameStep(Buffer.from("abc"), Buffer.from("def")));
});

test("发送给读图模型的内容省略部件名、路径和超限的几何明细", () => {
  const data = geometryForQuestion({
    metrics:{size:[100,50,10],bodies:101,filename:"private-marker",
      cylinders:Array(152).fill({diameter:10,kind:"bore",detail:"private-marker"})},
    parts:Object.fromEntries(Array.from({length:101},(_,i)=>["private-marker"+i,{volume:i+2}])),
  });
  assert.equal(data.partsOmitted,1);
  assert.equal(data.parts[0].id,1);
  assert.equal(data.cylindersOmitted,2);
  assert.equal(data.cylinders[0].diameter,10);
  assert.doesNotMatch(JSON.stringify(data),/private-marker/);
});

test('读图里的装配编号与实体列表一致，十号不会排在二号前', () => {
  const {parts,cylindersTruncated}=geometryForQuestion({
    metrics:{bodies:10,cylindersTruncated:true},
    parts:{'实体 1':{volume:10},'实体 10':{volume:100},'实体 2':{volume:20}},
  });
  assert.deepEqual(parts.map(({id,volume})=>[id,volume]),[[1,10],[2,20],[10,100]]);
  assert.equal(cylindersTruncated,true);
});

test("端面特征的数值范围、类型边界和恢复", () => {
  const shell={type:"shell",face:"+Z",thickness:2};
  const fillet={type:"fillet",face:"-Y",radius:.5};
  const chamfer={type:"chamfer",distance:1.5,plane:-3};
  for (const op of [shell,fillet,chamfer]) {
    assert.ok(checkOperation(op,false));
    assert.ok(!checkOperation({...op,suppressed:false},false));
    assert.ok(checkOperation({...op,suppressed:true},true));
    for (const field of ["depth","x","data"]) assert.ok(!checkOperation({...op,[field]:0},true));
  }
  for (const op of [{...shell,thickness:-1},{...shell,face:"Z"},{...fillet,radius:null},
    {...chamfer,plane:Infinity},{...chamfer,distance:"4"},{...chamfer,distance:0}]) {
    assert.equal(checkOperation(op,true),false);
  }
  assert.deepEqual(reviseOperations([shell,fillet],{updates:[{index:1,set:{thickness:3}}],operations:[chamfer]}),
    [{...shell,thickness:3},fillet,chamfer]);
});
