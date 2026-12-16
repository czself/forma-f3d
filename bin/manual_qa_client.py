"""调用本窗口的只读 AI 接口，校验来源编号与所引文字。"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import runpy
import sys

from manual_qa_data import MAX_CHOICES, MAX_QUESTION, MAX_SNIPPET, plain

BIN=Path(__file__).resolve().parent
BAD="没有得到可核对的引文。请检查勾选的摘录，或缩小问题范围后重试。"


@dataclass(frozen=True)
class Citation:
    source: int
    text: str
    quote: str


def prepare(question,sources):
    question=question.strip()
    if not question or len(question)>MAX_QUESTION:
        raise ValueError(f"请填写 1 至 {MAX_QUESTION} 字的问题。")
    if not 1<=len(sources)<=MAX_CHOICES:
        raise ValueError(f"请勾选 1 至 {MAX_CHOICES} 条摘录。")
    entries=[]
    for i,source in enumerate(sources,1):
        source.check()
        if not source.text.strip() or len(source.text)>MAX_SNIPPET:
            raise ValueError("摘录长度超出范围，请重新查找。")
        # 只传展示过的内容。本机路径、文档名、物理页码和元数据由本机保留。
        entries.append({"id":i,"text":source.text})
    return {"question":question,"excerpts":entries}


def command(config):
    settings=config.environment()
    if config.source=="cc" and not settings.get("FORMA_AI_COMMAND"):
        return [sys.executable,BIN/"manual_qa_client.py","--cc"],settings
    return ["node",BIN/"manual-qa.mjs"],settings


def unique_keys(pairs):
    data=dict(pairs)
    if len(data)!=len(pairs):
        raise ValueError(BAD)
    return data


def actual_quote(quote,excerpt):
    """匹配去空白后的引文，显示的仍是 PDF 实际摘录，避免把两列数字连起来。"""
    needle="".join(quote.split())
    if not 3<=len(needle)<=250 or not re.search(r"\w{2}",needle):
        raise ValueError(BAD)
    positions=[i for i,c in enumerate(excerpt) if not c.isspace()]
    compact="".join(excerpt[i] for i in positions)
    pos=compact.find(needle)
    if pos<0:
        raise ValueError(BAD)
    start,end=positions[pos],positions[pos+len(needle)-1]+1
    if ((excerpt[start].isdigit() and start and excerpt[start-1] in "0123456789.,-−") or
            (excerpt[end-1].isdigit() and (excerpt[end:end+1].isdigit() or
             re.match(r"[.,]\d",excerpt[end:])))):
        raise ValueError(BAD)
    return plain(excerpt[start:end])


def numbers(text):
    """数值的正负号与小数部分不可在转述中被省略或更改。"""
    return re.findall(r"-?\d+(?:[.,]\d+)*",text.replace("−","-"))


def verify(raw,sources):
    """拒绝整份包含无效引文的答案。编号、文件名和页码始终由本机加入。"""
    for source in sources:
        source.check()
    if not isinstance(raw,str) or len(raw)>30000:
        raise ValueError(BAD)
    try:
        text=raw.strip()
        fence=re.fullmatch(r"\x60{3}(?:json)?\s*(.*?)\s*\x60{3}",text,re.I|re.S)
        data=json.loads(fence.group(1) if fence else text,object_pairs_hook=unique_keys)
    except (ValueError,RecursionError):
        raise ValueError(BAD) from None
    if (type(data) is not dict or set(data)!={"answers"} or type(data["answers"]) is not list
            or len(data["answers"])>10):
        raise ValueError(BAD)
    answer=[]
    for row in data["answers"]:
        if not isinstance(row,dict) or set(row)!={"text","source","quote"}:
            raise ValueError(BAD)
        index=row["source"]
        if (type(index) is not int or not 1<=index<=len(sources) or
                not isinstance(row["quote"],str) or not isinstance(row["text"],str)):
            raise ValueError(BAD)
        try:
            row["text"].encode("utf-8")
            row["quote"].encode("utf-8")
        except UnicodeError:
            raise ValueError(BAD) from None
        line=plain(row["text"])
        quote=actual_quote(plain(row["quote"]),sources[index-1].text)
        if (not line or len(line)>350 or len(quote)>350 or
                re.search(r"第\s*\d+\s*页|(?:来源|摘录|文档|依据)\s*[#：: ]*\d|[\[【〔]\s*\d+\s*[\]】〕]|\.pdf\b|://",line,re.I)):
            raise ValueError(BAD)
        # 避免模型改写具体数字。单位、条件及语义仍需人工核实。
        available=numbers(quote)
        if any(n not in available for n in numbers(line)):
            raise ValueError(BAD)
        answer.append(Citation(index,line,quote))
    return answer


if __name__=="__main__" and sys.argv[1:]==["--cc"]:
    # 只在独立子进程中交给已有的只读配置适配器，避免把密钥带回界面。
    endpoint,key=runpy.run_path(str(BIN/"forma-f3d-cc-switch.py"))["provider"]()
    env=dict(os.environ,OPENAI_BASE_URL=endpoint,OPENAI_API_KEY=key)
    os.execvpe("node",["node",str(BIN/"manual-qa.mjs")],env)
