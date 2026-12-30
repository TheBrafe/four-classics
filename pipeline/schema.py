"""
数据模型 —— 所有管线环节之间传递的标准结构

只用标准库（dataclasses / json），刻意不引入 pydantic：
前半段管线要能在任何一台装了 Python 3.10+ 的机器上直接跑起来。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, asdict
from typing import Literal

import ontology as OT

Source = Literal["rule", "dict", "llm", "manual"]

ID_RE = re.compile(r"^(HLM|SANGUO|SHUIHU|XIYOU)-[A-Z]{1,2}-\d{4}$")


                                                                     
@dataclass
class Entity:
    """图上的一个节点。id 必须稳定，name 只是显示名。"""
    id: str
    name: str
    type: str                                                 
    book: str                                           
    aliases: list[str] = field(default_factory=list)
    desc: str = ""

    def __post_init__(self):
        if not ID_RE.match(self.id):
            raise ValueError(f"实体 ID 不合规: {self.id}")
        if not OT.validate_entity(self.type, self.book):
            raise ValueError(f"{self.book} 不允许实体类型 {self.type}")

    def to_dict(self) -> dict:
        return asdict(self)


                                                                     
@dataclass
class Evidence:
    """一条关系的出处。span 必须是原文的连续子串 —— 这是本项目的硬约束。"""
    chapter: int
    para: int                          
    span: str                        

    def to_dict(self) -> dict:
        return asdict(self)


                                                                      
@dataclass
class Triple:
    head: str                               
    rel: str                              
    tail: str                               
    book: str
    evidence: Evidence
    confidence: float = 0.5
    source: Source = "rule"
    verified: bool = False
    attrs: dict = field(default_factory=dict)

    def __post_init__(self):
        if not OT.validate_rel(self.rel):
            raise ValueError(f"关系不在本体内: {self.rel}")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"置信度越界: {self.confidence}")

    def key(self) -> str:
        """去重键：对称关系按无序对处理，避免 A-B 与 B-A 各存一条。"""
        if self.rel in OT.SYMMETRIC:
            a, b = sorted([self.head, self.tail])
            raw = f"{self.book}|{self.rel}|{a}|{b}"
        else:
            raw = f"{self.book}|{self.rel}|{self.head}|{self.tail}"
        return hashlib.md5(raw.encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["evidence"] = self.evidence.to_dict()
        return d


                                                                     
def check_triple(t: dict, chapter_text: str, known_ids: set[str]) -> tuple[bool, str]:
    """
    入库前的最后一道闸。返回 (是否通过, 不通过的原因)。
    任何一条不通过的三元组都不该进图 —— 宁缺毋滥。
    """
    span = (t.get("evidence") or {}).get("span", "")
    if not span:
        return False, "缺 evidence.span"
    if span not in chapter_text:
        return False, f"span 不是原文子串: {span[:20]}"
    if t.get("head") not in known_ids:
        return False, f"头实体未登记: {t.get('head')}"
    if t.get("tail") not in known_ids:
        return False, f"尾实体未登记: {t.get('tail')}"
    if not OT.validate_rel(t.get("rel", "")):
        return False, f"关系越界: {t.get('rel')}"
    return True, ""


def dump_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as w:
        for r in rows:
            w.write(json.dumps(r, ensure_ascii=False) + "\n")


def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]
