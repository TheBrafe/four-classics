"""
工序 6 · LLM 关系抽取
======================
把一段原文交给大模型，要求它只输出「本体允许的关系 + 原文里找得到的证据子串」。

五个硬约束（缺一个就会失控）：
  1. 按段窗切分，每窗 800~1500 字 —— 太长模型会漏，太短丢上下文
  2. rel 只能取本体枚举值 —— 不给自由发挥空间
  3. 必须返回 span，且 span 必须能在窗口原文里找到 —— 后面工序 7 会逐条核
  4. temperature = 0 —— 同样输入要能复现
  5. 候选人物清单随窗给出 —— 把「谁是实体」这个判断从模型手里拿走

用法：
    set LLM_API_KEY=sk-xxx
    python step6_llm.py 红楼梦 --limit 5          # 先跑 5 回试水
    python step6_llm.py 红楼梦                    # 全书
    python step6_llm.py 红楼梦 --dry-run          # 只打印 prompt，不花钱

环境变量：
    LLM_API_KEY    必填
    LLM_BASE_URL   默认 https://api.deepseek.com/v1
    LLM_MODEL      默认 deepseek-chat
"""
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

import ontology as OT

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "语料"
MENTION = ROOT / "提及"
DICT = ROOT / "词典"
OUT = ROOT / "图谱"

API_KEY = os.getenv("LLM_API_KEY", "")
BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
MODEL = os.getenv("LLM_MODEL", "deepseek-chat")

WINDOW = int(os.getenv("WINDOW_SIZE", "1200"))                       
TEMP = float(os.getenv("LLM_TEMP", "0"))                       
MAX_DIST = int(os.getenv("MAX_DIST", "80"))                     
SYMMETRIC = {"SPOUSE", "SIBLING", "IN_LAW", "CLAN", "SWORN_BROTHER", "ALLY", "ENEMY"}
REL_LIST = "、".join(f"{k}({v['cn']})" for k, v in OT.RELATIONS.items())

PROMPT = """你是古典文献信息抽取专家。请从下面这段《{book}》原文中抽取人物之间的关系。

【关系只能取以下值，不得自创、不得用中文名代替】
{rels}

【本段出现的人物（只能用这些名字，其他一律不算）】
{chars}

【硬性要求】
1. 每条关系必须给出 span：一段在原文中**连续出现**的文字，逐字照抄，不得改写、不得拼接、不得省略。
2. 原文没有明说的关系不要输出。不要用常识、背景知识或人物身份去补全。
3. 方向要正确：「A 之子 B」是 A 是 B 的父亲，输出 {{"head":"A","rel":"FATHER","tail":"B"}}。
4. span 里至少要出现 head 或 tail 的一个名字，否则说明证据不对应，不要输出。
5. 同一对人物在文中多次出现，只需输出一条。
6. 没有可抽的关系时，输出 {{"triples": []}}。

【容易越界的关系，判定标准从严】
- MASTER_SERVANT：原文须有「丫鬟、丫头、小厮、仆人、主子、伺候、伏侍、门下」等明确主仆字眼。「疼爱」「溺爱」「亲近」「优待」「常来往」一律不算。
- SIBLING：须明确指认两人同胞（如「胞妹」「一母所生」「亲姊妹」）。仅同句并列出现、或泛称「兄弟姊妹」的，不算。
- UNCLE：方向是「叔伯 --> 侄」。「乃叔某」「其叔某」中被称作叔的那个人才是 head。
- IN_LAW：原文须有「岳父、女婿、亲家、姻亲、嫁、娶」等明确婚姻联结字眼。仅「舅母」「表妹」这类称谓点到的，不算。
- ALLY / ENEMY：原文须有「联盟、联合、攻打、为仇、不睦」等明确表述。
- 拿不准就不输出。漏抽可以接受，抽错不可接受。

【输出格式】严格 JSON，不含任何解释文字：
{{"triples":[{{"head":"","rel":"","tail":"","span":""}}]}}

【原文】
{text}
"""


def call_llm(prompt: str, retries: int = 3) -> str:
    body = json.dumps({
        "model": MODEL, "temperature": TEMP,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(
                f"{BASE_URL}/chat/completions", data=body,
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {API_KEY}"})
            with urllib.request.urlopen(req, timeout=120) as r:
                d = json.loads(r.read())
            return d["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            detail = e.read()[:200].decode("utf-8", "replace")
            last = f"HTTP {e.code}: {detail}"
            if e.code in (401, 403):
                raise RuntimeError(f"鉴权失败，检查 LLM_API_KEY：{detail}")
            time.sleep(2 * (i + 1))
        except Exception as e:
            last = str(e)
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"调用失败: {last}")


def windows(paras: list[dict], size: int = WINDOW):
    """把连续段落拼成窗口，保留 pid 以便回指。"""
    buf, cur = [], []
    total = 0
    for p in paras:
        if total + len(p["text"]) > size and cur:
            buf.append(cur)
            cur, total = [], 0
        cur.append(p)
        total += len(p["text"])
    if cur:
        buf.append(cur)
    return buf


def build_prompt(book: str, win: list[dict], name2eid: dict) -> tuple[str, str]:
    text = "\n".join(p["text"] for p in win)
    present = [n for n in name2eid if n in text]
    return PROMPT.format(book=book, rels=REL_LIST,
                         chars="、".join(sorted(present, key=len, reverse=True)[:120]) or "（无）",
                         text=text), text


def _min_dist(text: str, span_start: int, span_end: int, name: str) -> int | None:
    """名字出现位置到证据窗口的最短字符距离；未出现返回 None。"""
    best, idx = None, text.find(name)
    while idx != -1:
        if idx + len(name) <= span_start:
            d = span_start - (idx + len(name))
        elif idx >= span_end:
            d = idx - span_end
        else:
            d = 0
        best = d if best is None else min(best, d)
        if best == 0:
            return 0
        idx = text.find(name, idx + 1)
    return best


def parse_and_check(content: str, text: str, name2eid: dict, book: str,
                    chapter: int, pid: str):
    """逐条校验：关系在枚举内、人物在候选内、span 是原文子串、两方都离证据不远。"""
    try:
        obj = json.loads(content)
    except json.JSONDecodeError:
        return [], "JSON 解析失败"
    items = obj.get("triples") if isinstance(obj, dict) else obj
    if not isinstance(items, list):
        return [], "结构不符"

    good, bad = [], 0
    for it in items:
        if not isinstance(it, dict):
            bad += 1
            continue
        h, r, t, span = (str(it.get(k, "")).strip() for k in ("head", "rel", "tail", "span"))
        if r not in OT.ALLOWED_REL or h not in name2eid or t not in name2eid \
                or h == t or not span or span not in text:
            bad += 1
            continue
                                       
        if name2eid[h] == name2eid[t]:
            bad += 1
            continue
                                    
        s0 = text.find(span)
        s1 = s0 + len(span)
        if any((d := _min_dist(text, s0, s1, nm)) is None or d > MAX_DIST
               for nm in (h, t)):
            bad += 1
            continue
        good.append({"head": name2eid[h], "head_name": h, "rel": r,
                     "tail": name2eid[t], "tail_name": t, "book": book,
                     "chapter": chapter, "para": pid, "span": span,
                     "confidence": 0.7, "source": "llm"})
    return good, f"通过{len(good)}/丢弃{bad}"


def main(book="红楼梦", limit=None, dry_run=False):
    if not dry_run and not API_KEY:
        sys.exit("未设置 LLM_API_KEY。可先跑：python step6_llm.py 红楼梦 --dry-run")

                                     
    name2eid = {}
    for r in csv.DictReader(open(DICT / f"{book}_人物.csv", encoding="utf-8-sig")):
        eid, nm = r["id"].strip(), r["正名"].strip()
        name2eid[nm] = eid
        for a in (r["别名"] or "").split("|"):
            if a.strip():
                name2eid.setdefault(a.strip(), eid)

    chapters = [json.loads(l) for l in open(CORPUS / f"{book}.jsonl", encoding="utf-8") if l.strip()]
    if limit:
        chapters = chapters[:limit]

    OUT.mkdir(parents=True, exist_ok=True)
    out_path = OUT / f"triples_llm{os.getenv('OUT_TAG', '')}_{book}.jsonl"
    stats = Counter()
    rows = []
    t0 = time.time()

    for ch in chapters:
        for win in windows(ch["paras"]):
            prompt, text = build_prompt(book, win, name2eid)
            if dry_run:
                print("=" * 60)
                print(prompt[:1200], "…")
                print(f"[窗口] 第{ch['chapter']}回 {len(win)} 段 {len(text)} 字 "
                      f"| prompt 约 {len(prompt)} 字")
                return
            content = call_llm(prompt)
            good, note = parse_and_check(content, text, name2eid, book,
                                         ch["chapter"], win[0]["pid"])
            rows.extend(good)
            stats["windows"] += 1
            stats["kept"] += len(good)
            print(f"  第{ch['chapter']:>3}回 {win[0]['pid']} {note}", flush=True)

                                   
    uniq, keys = [], {}
    for r in rows:
        k = (f"{r['rel']}|" + "+".join(sorted([r["head"], r["tail"]]))
             if r["rel"] in SYMMETRIC
             else f"{r['rel']}|{r['head']}|{r['tail']}")
        if k in keys:
            keys[k]["count"] += 1
            continue
        r["count"] = 1
        keys[k] = r
        uniq.append(r)

    with open(out_path, "w", encoding="utf-8") as w:
        for r in uniq:
            w.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\n[{book}] {stats['windows']} 窗 / 校验后 {stats['kept']} 条 / "
          f"去重后 {len(uniq)} 条 / 耗时 {time.time() - t0:.0f}s -> {out_path}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    book = args[0] if args else "红楼梦"
    lim = None
    if "--limit" in sys.argv:
        lim = int(sys.argv[sys.argv.index("--limit") + 1])
    main(book, lim, "--dry-run" in sys.argv)
