"""End-to-end tests use isolated AI responses with real Forma, STEP and F3D."""

import base64
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT/"bin"
sys.path.insert(0, str(BIN))
from model_settings import ModelSettings
from parameters import literal_parameters, revise
from part import Hole, Part, demo
from step_design import recover, native


def fixture_env(directory):
    # No network calls or reading existing provider data.
    env = {k: os.environ[k] for k in ("PATH","LANG","DISPLAY","XAUTHORITY","XDG_RUNTIME_DIR") if k in os.environ}
    return dict(env, HOME=str(directory), LP_NUM_THREADS="3", FORMA_WORKSPACE=str(directory),
                CC_SWITCH_DB=str(directory/"missing.db"), FORMA_AI_COMMAND="python3 " + str(directory/"fixture.py"))


FIXTURE = r'''
import json,sys
from pathlib import Path
root=Path(__file__).parent
req=json.load(sys.stdin)
prompt=req["prompt"]
with (root/"seen.jsonl").open("a") as f:
    f.write(json.dumps(req)+"\n")
if "invalid-forever" in prompt:
    print("body = missing(1)")
elif "existing_design" in prompt:
    assert '"width":120' in prompt
    print('{"profile":"rectangle","width":120,"height":80,"depth":16,"holes":[{"x":0,"y":0,"diameter":12,"depth":4}]}')
elif "image-only" in prompt:
    assert req['image'].endswith("test-chair.jpg")
    print('units("mm")\nseat=box(40,40,5)\npost=box(5,5,40,z0=2.5)')
elif "retry-through" in prompt:
    if "Validator error" not in prompt:
        print('shaft=revolve([(3,0),(12,0),(12,18),(3,18)])')
    else:
        print('shaft=cyl(12,18,segs=96) | cut(cyl(3,20,segs=96))')
else:
    assert req['image'] is None
    print('XXX ' + chr(96)*3+'json')
    print('{"profile":"rectangle","width":120,"height":80,"depth":12,"corner":8,"edge":1,"holes":[{"x":-30,"y":0,"diameter":10,"pattern":{"type":"linear","dx":30,"dy":0,"count":3}}]}')
    print(chr(96)*3)
'''


class GenerationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = fixture_env(self.root)
        (self.root/"fixture.py").write_text(FIXTURE)

    def build(self, folder, *args, fail=False, env=None):
        out = self.root/folder
        proc = subprocess.run([sys.executable, BIN/"forma-f3d-cc-switch.py","generate",*args,"--out-dir",out],
                              cwd=ROOT, capture_output=True, text=True, env=env or self.env, timeout=80)
        if fail:
            self.assertNotEqual(proc.returncode, 0)
            return proc.stderr
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        for key in ("step","glb","script","f3dPreview","formaPreview","blueprint"):
            self.assertIsNotNone(data.get(key),f"没有生成 {key}。{data['metrics'].get('warnings')}")
            self.assertGreater(Path(data[key]).stat().st_size, 20)
        self.assertTrue(data["metrics"]["watertight"])
        self.assertTrue((out/"model.glb").read_bytes().startswith(b"glTF"))
        self.assertTrue((out/"f3d.png").read_bytes().startswith(b"\x89PNG"))
        return data

    def test_text_then_edit_and_switch_to_image(self):
        prompt = self.root/"描述.txt"
        prompt.write_text("四角 R8，按直线阵列")
        a = self.build("a", "--prompt-file", prompt, "--progress")
        self.assertEqual(a["mode"], "text")
        self.assertEqual(a["attempts"], 1)
        self.assertEqual([h.x for h in recover(a["step"]).holes], [-30, 0, 30])
        b = self.build("b", "--base", a["project"], "--prompt", "厚16")
        self.assertEqual(b["mode"], "edit")
        self.assertEqual(recover(b["step"]).depth, 16)
        self.assertEqual(recover(a["step"]).depth, 12)
        img = self.build("b", "--image", ROOT/"test-chair.jpg", "--prompt", "image-only")
        self.assertEqual(img["metrics"]["bodies"], 2)
        self.assertIsNone(img["project"])
        self.assertFalse(Path(b["project"]).exists())
        self.assertEqual(len((self.root/"seen.jsonl").read_text().splitlines()), 3)

    def test_repair_and_preserve_previous(self):
        design = self.build("a","--prompt","retry-through 中心通孔")
        self.assertEqual(design["attempts"],2)
        self.assertEqual(design["parts"]["shaft"]["genus"],1)
        before = {p.name:hashlib.sha256(p.read_bytes()).digest() for p in (self.root/"a").iterdir()}
        reason = self.build("a","--prompt","invalid-forever",fail=True)
        self.assertIn("未通过校验",reason)
        self.assertNotIn("accepted:",reason)
        after = {p.name:hashlib.sha256(p.read_bytes()).digest() for p in (self.root/"a").iterdir()}
        self.assertEqual(before,after)
        self.assertEqual(len((self.root/"seen.jsonl").read_text().splitlines()),4)

    def test_publish_lock_and_unowned_files(self):
        out = self.root/"locked"
        lock = out/".forma-publish"
        lock.mkdir(parents=True)
        script = self.root/"test.forma"
        script.write_text('units("mm")\npart=box(10,10,2)')
        message = self.build("locked","--script",script,fail=True)
        self.assertIn("正在写入", message)
        self.assertEqual(list(out.iterdir()),[lock])
        lock.rmdir()
        old = out/"model.step"
        old.write_text("user")
        message = self.build("locked","--script",script,fail=True)
        self.assertIn("并非上次生成",message)
        self.assertEqual(old.read_text(),"user")
        self.assertEqual(list(out.iterdir()),[old])

    def test_bad_inputs_and_missing_provider(self):
        for flags in [[],["--base","unknown.stp"],["--script","x","--prompt","abc"],["--image","x","--part","z"]]:
            with self.subTest(flags=flags):
                self.build("bad",*flags,fail=True)
        env = dict(self.env)
        del env["FORMA_AI_COMMAND"]
        self.assertIn("cc-switch", self.build("bad","--prompt","bad",fail=True,env=env))
        self.assertFalse((self.root/"missing.db").exists())
        self.assertFalse((self.root/"bad").exists())

    def test_real_step_solid_edits_and_file_protection(self):
        original = self.root/"blank.step"
        native("part",original,demo().dumps())
        original_hash=hashlib.sha256(original.read_bytes()).digest()
        ops = self.root/"ops.json"
        ops.write_text(json.dumps({"operations":[
            {"type":"slot","x":0,"y":0,"diameter":8,"length":34,"angle":23,"depth":4},
            {"type":"pocket","x":-35,"y":0,"width":14,"height":10,"corner":2,"depth":3},
            {"type":"hole","x":34,"y":0,"diameter":8,"depth":0,"counterbore":12,"counter_depth":3},
            {"type":"boss","x":0,"y":24,"diameter":18,"depth":6},
            {"type":"pad","x":0,"y":-24,"width":18,"height":16,"depth":5,"corner":2},
        ]}))
        result = self.build("ops","--operations",ops,"--base",original)
        self.assertEqual(result["mode"],"step")
        info = native("inspect",result["step"])["metrics"]
        self.assertTrue(info["valid"])
        self.assertEqual(info["size"],[120,80,18])
        self.assertEqual(info["bodies"],1)
        self.assertEqual(hashlib.sha256(original.read_bytes()).digest(),original_hash)
        ops.write_text('{"operations":[{"type":"hole","x":5000,"y":0,"depth":0,"diameter":10}]}')
        self.assertIn("没有改变",self.build("bad","--operations",ops,"--base",original,fail=True))
        self.assertIn("保留原 STEP",self.build("ops","--operations",ops,"--base",result["step"],fail=True))
        self.assertFalse((self.root/"bad").exists())

    def test_roundtrip_feature_extraction(self):
        for i,part in enumerate([
            Part(corner=0,edge=1.5),
            Part(profile="circle",height=120,corner=0,edge=.5,holes=[Hole(0,0,24),Hole(-36,0,8,0,14,4)]),
            Part(holes=[Hole(0,0,12,5,length=38,angle=30),Hole(40,-20,8,7,14,2)]),
        ]):
            with self.subTest(part=i):
                path = self.root/f"{i}.step"
                native("part",path,part.dumps())
                recovered = recover(path)
                self.assertEqual(part.depth, recovered.depth)
                self.assertEqual(len(part.holes),len(recovered.holes))
                self.assertEqual(recovered.edge,part.edge)
                if i==2:
                    self.assertAlmostEqual(recovered.holes[-1].length,38,places=4)
                    self.assertAlmostEqual(recovered.holes[-1].angle,30,places=4)
        changed=Part(holes=[Hole(-10,0,10)])
        self.assertFalse(native("match",path,changed.dumps())["match"])

    def test_mcp_local_build_inspect_and_boundary(self):
        requests = [
            ("initialize",{}),
            ("tools/list",{}),
            ("tools/call",{"name":"build_model","arguments":{"part":{
                "profile":"circle","width":96,"depth":8,
                "holes":[{"x":32,"y":0,"diameter":5,"pattern":{"type":"circular","count":8}}]}}}),
            ("tools/call",{"name":"inspect_model","arguments":{"path":"../forbidden.step"}}),
            ("tools/call",{"name":"generate_model","arguments":{"prompt":"three holes"}}),
        ]
        lines="\n".join(json.dumps({"jsonrpc":"2.0","id":i,"method":name,"params":args})
                        for i,(name,args) in enumerate(requests))+"\n"
        p=subprocess.run([sys.executable,BIN/"forma-f3d-mcp.py"],input=lines,text=True,env=self.env,
                         capture_output=True,timeout=60,cwd=ROOT)
        self.assertEqual(p.returncode,0,p.stderr)
        init,tools,offline,blocked,generated=[json.loads(s)["result"] for s in p.stdout.splitlines()]
        self.assertEqual(init["serverInfo"]["name"],"forma-f3d")
        self.assertEqual({t["name"] for t in tools["tools"]},{"build_model","generate_model","inspect_model","ask_drawing","compare_models",
                    "assemble_models","extract_bodies","convert_model","modify_body","section_model","build_sheet","read_sw_document","check_motion","static_study"})
        self.assertTrue(blocked["isError"])
        self.assertFalse(offline["isError"])
        info=json.loads(offline["content"][0]["text"])
        self.assertEqual(len(recover(Path(info["folder"])/"model.step").holes),8)
        self.assertTrue(base64.b64decode(offline["content"][1]["data"]).startswith(b"\x89PNG"))
        self.assertFalse(generated["isError"])
        self.assertEqual(len((self.root/"seen.jsonl").read_text().splitlines()),1)


    def test_ai_compound_stock_and_revisions(self):
        stock={"profile":"rectangle","width":100,"height":70,"depth":12,"corner":4,"holes":[]}
        features=[{"type":"boss","x":0,"y":0,"diameter":30,"depth":8},
                  {"type":"hole","x":0,"y":0,"diameter":10,"depth":0},
                  {"type":"hole","face":"+X","y":20,"z":6,"diameter":6,"depth":15}]
        def reply(data):
            (self.root/"fixture.py").write_text("import sys,json\np=json.load(sys.stdin)['prompt']\n"
                                               + "print("+repr(json.dumps(data))+")\n")
        reply({"stock":stock,"operations":features})
        a=self.build("a","--prompt","底座上有凸台、中心通孔、右面盲孔")
        self.assertEqual(a["mode"],"step")
        self.assertTrue(Path(a["dimensions"]).read_bytes().startswith(b"%PDF-"))
        self.assertEqual(a["metrics"]["size"],[100,70,20])
        history=self.root/"a"/"operations.json"
        record=json.loads(history.read_text())
        self.assertEqual(record["operations"],features)
        self.assertEqual(record["stock"]["depth"],12)
        reply({"stockSet":{"depth":14},"updates":[{"index":1,"set":{"depth":10}}]})
        b=self.build("b","--base",a["step"],"--history",history,"--prompt","改底座厚度和凸台高度")
        self.assertEqual(b["metrics"]["size"],[100,70,24])
        self.assertEqual(sorted((c["diameter"],c["height"]) for c in b["metrics"]["cylinders"]
                                if c["kind"]=="bore"),[(6,15),(10,24)])
        delta=2*(100*70-(4-math.pi)*16-math.pi*25)+2*math.pi*(225-25)
        self.assertAlmostEqual(b["metrics"]["volume"]-a["metrics"]["volume"],delta,places=4)
        self.assertEqual(json.loads(history.read_text()),record)
        reply({"stockSet":{"width":110}})
        c=self.build("c","--base",b["step"],"--history",self.root/"b"/"operations.json","--prompt","只改长度")
        self.assertEqual(c["metrics"]["size"],[110,70,24])
        reply({"stockSet":{"holes":[]}})
        reason=self.build("bad","--base",a["step"],"--history",history,"--prompt","改孔",fail=True)
        self.assertIn("基体",reason)
        record["stock"]["width"]=99
        history.write_text(json.dumps(record))
        reason=self.build("bad","--base",a["step"],"--history",history,"--prompt","改孔",fail=True)
        self.assertIn("不一致",reason)
        result,=self.mcp([("build_model",{"part":stock,"operations":features})])
        self.assertFalse(result["isError"],result["content"][0])
        answer=json.loads(result["content"][0]["text"])
        self.assertEqual(answer["stock"]["depth"],12)
        self.assertEqual(answer["operations"],features)
        self.assertEqual(answer["metrics"]["volume"],a["metrics"]["volume"])

    def test_project_roundtrip_and_ai_history(self):
        from project import pack_project,unpack_project
        import zipfile
        self.build("design","--part",ROOT/"examples/stock.fpart","--operations",ROOT/"examples/side-hole.json")
        archive=self.root/"基体.ff3d"
        design=self.root/"design"
        (design/"unrelated-photo.jpg").write_text("excluded")
        pack_project(design,archive)
        restored=self.root/"restored"
        info=unpack_project(archive,restored)
        self.assertEqual({p.name for p in restored.iterdir()},set(info["outputs"])|{"design.json"})
        for file in restored.iterdir():
            self.assertEqual(file.read_bytes(),(design/file.name).read_bytes())
        (self.root/"fixture.py").write_text(
            'import sys,json\np=json.load(sys.stdin)["prompt"]\n'
            'assert "existingFeatures" in p and "stockSet" in p\n'
            'print(json.dumps({"stockSet":{"depth":18}}))\n')
        revised=self.build("new","--base",archive,"--prompt","把厚度改到18")
        self.assertEqual(revised["metrics"]["size"],[100,70,28])
        self.assertEqual(json.loads((self.root/"new/design.json").read_text())["parent"],info["created"])
        inspected,edited,compared=self.mcp([("inspect_model",{"path":archive.name}),
                ("generate_model",{"base":archive.name,"prompt":"把厚度改到18"}),
                ("compare_models",{"before":archive.name,"after":"new"})])
        for result in (inspected,edited,compared):
            self.assertFalse(result["isError"],result["content"][0])
        self.assertEqual(json.loads(inspected["content"][0]["text"])["project"],str(archive))
        self.assertEqual(json.loads(edited["content"][0]["text"])["stock"]["depth"],18)
        self.assertGreater(json.loads(compared["content"][0]["text"])["net"],0)
        self.assertFalse(list(self.root.glob(".forma-mcp-*")))
        with zipfile.ZipFile(archive,"a") as z:
            z.writestr("../outside","not a part")
        with self.assertRaises(ValueError):
            unpack_project(archive,self.root/"invalid")
        self.assertFalse((self.root/"invalid").exists())
        self.assertFalse((self.root/"outside").exists())
        (design/"model.glb").write_bytes(b"invalid")
        original=archive.read_bytes()
        with self.assertRaises(ValueError):
            pack_project(design,archive)
        self.assertEqual(original,archive.read_bytes())

    def test_step_history_replay_protects_input_and_allows_suppression(self):
        original = self.root/"original.step"
        native("part",original,demo().dumps())
        initial = original.read_bytes()
        ops = self.root/"ops.json"
        hole = {"type":"hole","x":0,"y":20,"depth":0,"diameter":8}
        ops.write_text(json.dumps({"operations":[hole]}))
        a = self.build("a","--operations",ops,"--base",original)
        history = self.root/"a"/"operations.json"

        def modify(previous, folder, patch):
            fixture = self.root/"fixture.py"
            fixture.write_text('import json,sys\np=json.load(sys.stdin)["prompt"]\nassert "existingFeatures" in p\n'
                               + 'print('+repr(json.dumps({"updates":[{"index":1,"set":patch}]}))+')\n')
            return self.build(folder,"--base",previous["step"],"--prompt","只改第一个孔",
                              "--history",self.root/previous["outDir"]/"operations.json")

        b = modify(a,"b",{"diameter":6})
        self.assertEqual((self.root/"b"/"source.step").read_bytes(),initial)
        self.assertEqual(json.loads((self.root/"b"/"operations.json").read_text())["operations"],
                         [{**hole,"diameter":6}])
        self.assertGreater(b["metrics"]["volume"],a["metrics"]["volume"])
        c = modify(b,"c",{"suppressed":True})
        self.assertEqual(Path(c["step"]).read_bytes(),initial)
        d = modify(c,"d",{"suppressed":False})
        self.assertAlmostEqual(d["metrics"]["volume"], b["metrics"]["volume"],places=6)
        compare,blocked=self.mcp([
            ("compare_models",{"before":"a","after":"b/model.step"}),
            ("compare_models",{"before":"a","after":"../unavailable.step"}),
        ])
        self.assertFalse(compare["isError"])
        diff=json.loads(compare["content"][0]["text"])
        self.assertTrue(diff["replayed"])
        self.assertAlmostEqual(diff["net"], 84*math.pi,places=5)
        self.assertEqual(diff["removed"]["bodies"],0)
        self.assertEqual(diff["added"]["regions"][0]["size"],[8,8,12])
        self.assertTrue(blocked["isError"])
        history.write_text(json.dumps({"operations":[{**hole,"y":-20}]}))
        reason = self.build("reject","--base",a["step"],"--history",history,"--prompt","改孔径",fail=True)
        self.assertIn("不一致",reason)
        self.assertEqual(original.read_bytes(),initial)
        self.assertFalse((self.root/"reject").exists())

    def test_f3d_thumbnail_failure_keeps_new_model_without_old_picture(self):
        draft=self.build("working","--part",ROOT/"examples/plate.fpart")
        fake=self.root/"f3d-clip"
        fake.write_text("#!/bin/sh\nexit 12\n")
        fake.chmod(0o700)
        env=dict(self.env,PATH=str(self.root)+os.pathsep+self.env["PATH"])
        p=subprocess.run(["node",BIN/"forma-f3d.mjs","generate","--part",ROOT/"examples/slot.fpart",
                          "--out-dir",draft["outDir"]],cwd=ROOT,capture_output=True,text=True,timeout=60,env=env)
        self.assertEqual(p.returncode,0,p.stderr)
        edited=json.loads(p.stdout)
        self.assertIsNone(edited["f3dPreview"])
        self.assertIn("缩略图"," ".join(edited["metrics"]["warnings"]))
        self.assertFalse(Path(draft["f3dPreview"]).exists())
        self.assertEqual(recover(edited["step"]).depth,16)
        self.assertTrue(Path(edited["glb"]).is_file())
        self.assertTrue(Path(edited["formaPreview"]).is_file())

    def test_named_edits_protect_other_parts(self):
        path = self.root/"seat.forma"
        original = 'units("mm")\nseat = box(10,10,2)\nrail = box(12,3,3) | move(0,12,0)\n'
        path.write_text(original)
        (self.root/"fixture.py").write_text('print(\'{"changes":{"seat":"box(11,10,2)"}}\')')
        result = self.build("focused","--base",path,"--prompt","座面加宽","--targets","seat")
        self.assertEqual(len(result["parts"]),2)
        self.assertEqual(Path(result["script"]).read_text().strip(),original.replace("10,10","11,10").strip())
        self.assertEqual(original,path.read_text())
        (self.root/"fixture.py").write_text('print(\'{"changes":{"rail":"box(11,10,2)"}}\')')
        self.assertIn("未通过校验",self.build("fail","--base",path,"--prompt","test","--targets","seat",fail=True))
        self.assertFalse((self.root/"fail").exists())

    def mcp(self, calls):
        lines = "".join(json.dumps({"jsonrpc":"2.0","id":i,"method":"tools/call",
                                  "params":{"name":tool,"arguments":args}})+"\n" for i,(tool,args) in enumerate(calls))
        r = subprocess.run([sys.executable,BIN/"forma-f3d-mcp.py"],input=lines,capture_output=True,text=True,
                           timeout=100,env=self.env,cwd=ROOT)
        self.assertEqual(r.returncode,0,r.stderr)
        return [json.loads(line)["result"] for line in r.stdout.splitlines()]

    def test_mcp_reads_real_step_and_multipage_pdf_without_writing_design(self):
        self.build("a","--part",ROOT/"examples/plate.fpart")
        self.build("b","--part",ROOT/"examples/slot.fpart")
        subprocess.run(["pdfunite",self.root/"a/dimensions.pdf",self.root/"b/dimensions.pdf",self.root/"图纸.pdf"],
                       check=True, timeout=10)
        (self.root/"fixture.py").write_text('''
import json,sys
from pathlib import Path
r=json.load(sys.stdin)
p=r["prompt"]
if "看图助手" in p:
    if r["image"]:
        assert "参考图 1 是工程图第 2 页" in p
        assert len(r["images"])==2 and "不要重复创建零件" not in p
        assert Path(r["images"][0]).read_bytes().startswith(b"\\x89PNG")
        assert r["images"][1].endswith("a/forma.png")
        print("图纸问答")
    else:
        assert "几何测量数据" in p and '"size":[120,80,12]' in p and "model.step" not in p
        print("实体问答")
else:
    assert len(r["images"])==2 and "不要重复创建零件" in p
    print("body = box(12,9,7)")
''')
        refs = [{"path":"图纸.pdf","page":2},{"path":"a/forma.png"}]
        before = sorted(self.root.iterdir())
        read1, read2, unsupported, bad, invalid = self.mcp([
            ("ask_drawing",{"base":"a","prompt":"多厚"}),
            ("ask_drawing",{"images":refs}),
            ("ask_drawing",{"base":"fixture.py"}),
            ("ask_drawing",{"images":refs,"image":"a/forma.png"}),
            ("ask_drawing",{"image":"图纸.pdf","page":3}),
        ])
        self.assertEqual(read1["content"][0]["text"],"实体问答")
        self.assertEqual(read2["content"][0]["text"],"图纸问答")
        for error in (unsupported,bad,invalid):
            self.assertTrue(error["isError"])
        self.assertEqual(sorted(self.root.iterdir()), before)
        built, = self.mcp([("generate_model",{"images":refs})])
        self.assertFalse(built["isError"], built["content"][0])
        self.assertEqual(json.loads(built["content"][0]["text"])["metrics"]["size"],[12,9,7])

    def test_broken_manifest_or_link_does_not_open(self):
        from design_record import read_record
        self.build("good","--part",ROOT/"examples/plate.fpart")
        folder = self.root/"good"
        path = folder/"design.json"
        data = read_record(folder)
        for fields in ({"mode":"broken"}, {"metrics":{**data["metrics"],"size":[1,None,2]}},
                       {"outputs":["model.forma","model.glb","../escape"]},
                       {"metrics":{**data["metrics"],"cylinders":[{"axis":"Z"}]}}):
            path.write_text(json.dumps({**data,**fields}))
            with self.assertRaises(ValueError):
                read_record(folder)
        path.write_text(json.dumps(data))
        (folder/"model.forma").unlink()
        (folder/"model.forma").symlink_to(ROOT/"examples/stepped.forma")
        with self.assertRaises(ValueError):
            read_record(folder)
        result, = self.mcp([("inspect_model",{"path":"good"})])
        self.assertTrue(result["isError"])


class InputTests(unittest.TestCase):
    def test_parameter_edits_do_not_change_expressions(self):
        code='units("mm")\nd1 = 120 # 外径\nh = 13.5\nb = d1 / 2\np = cyl(b,h)\n'
        self.assertEqual([p.label for p in literal_parameters(code)],["外径","高度"])
        self.assertEqual(revise(code,{"d1":"52"}),code.replace("120","52"))
        for invalid in ("nan","1e999","-1\nother=box(1,2,3)","3.7 mm","xyz"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                revise(code,{"h":invalid})

    def test_no_cross_provider_credentials(self):
        env={"OPENAI_API_KEY":"private-marker", "OPENAI_BASE_URL":"http://localhost:9000/v1", "FORMA_AI_SOURCE":"openai",
             "FORMA_AI_MODEL":"local"}
        with patch.dict(os.environ,env,clear=True):
            settings=ModelSettings.initial("0.15")
            self.assertNotIn("private-marker",repr(settings))
            settings.endpoint="https://example.invalid/api"
            with self.assertRaises(ValueError):
                settings.environment()
            self.assertNotIn("OPENAI_API_KEY",ModelSettings().environment())
            self.assertEqual(ModelSettings().environment()["FORMA_AI_REASONING"],"high")
            self.assertEqual(ModelSettings().environment()["FORMA_AI_MODEL"],"gpt-6.3-astra")
            settings.secret="temporary-marker"
            self.assertNotIn("temporary-marker",repr(settings))
            self.assertEqual(settings.environment()["OPENAI_API_KEY"],"temporary-marker")


if __name__ == "__main__":
    unittest.main()
