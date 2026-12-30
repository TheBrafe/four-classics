"""
工序 5 · 规则关系抽取
======================
思路：不去正则匹配"人名"，而是利用工序 4 已经定位好的实体，
只看**两个相邻实体中间的那几个字**是什么。

    「贾赦之子贾琏」  →  实体1=贾赦  gap=之子  实体2=贾琏  →  FATHER
    「林黛玉之母贾敏」→  实体1=林黛玉 gap=之母  实体2=贾敏  →  MOTHER（方向反转）

这样做的好处：
  * 两端都是词典里的实体，不可能抽出"野实体"
  * gap 是枚举的，不可能抽出"野关系"
  * 证据 span = 从实体1开头到实体2结尾，天然是原文连续子串
  → 精度高，且每条都能溯源

输出：图谱/triples_{书名}.jsonl
"""
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "语料"
MENTION = ROOT / "提及"
OUT = ROOT / "图谱"

                    
                    
                                          
GAP_RULES = {
    "之子": ("FATHER", "fwd"), "之子也": ("FATHER", "fwd"),
    "之女": ("FATHER", "fwd"), "的儿子": ("FATHER", "fwd"),
    "的女儿": ("FATHER", "fwd"),
    "之孙": ("GRANDPARENT", "fwd"), "的孙子": ("GRANDPARENT", "fwd"),
    "之妻": ("SPOUSE", "fwd"), "的妻子": ("SPOUSE", "fwd"),
    "之妾": ("CONCUBINE", "fwd"),
    "之母": ("MOTHER", "rev"), "的母亲": ("MOTHER", "rev"),
    "之父": ("FATHER", "rev"), "的父亲": ("FATHER", "rev"),
    "之弟": ("SIBLING", "fwd"), "之兄": ("SIBLING", "fwd"),
    "之妹": ("SIBLING", "fwd"), "之姊": ("SIBLING", "fwd"),
    "之姐": ("SIBLING", "fwd"),
    "的弟弟": ("SIBLING", "fwd"), "的哥哥": ("SIBLING", "fwd"),
    "的妹妹": ("SIBLING", "fwd"), "的姐姐": ("SIBLING", "fwd"),
    "的丫鬟": ("MASTER_SERVANT", "fwd"), "的丫头": ("MASTER_SERVANT", "fwd"),
    "的丫环": ("MASTER_SERVANT", "fwd"),
    "的徒弟": ("MASTER_DISCIPLE", "fwd"), "的师父": ("MASTER_DISCIPLE", "rev"),
    "的侄子": ("UNCLE", "fwd"), "的侄儿": ("UNCLE", "fwd"),
    "的侄女": ("UNCLE", "fwd"), "的外甥": ("UNCLE", "fwd"),
                    
    "的陪房": ("MASTER_SERVANT", "fwd"), "房里的": ("MASTER_SERVANT", "fwd"),
    "屋里的": ("MASTER_SERVANT", "fwd"),
    "的长子": ("FATHER", "fwd"), "的次子": ("FATHER", "fwd"),
    "的长女": ("FATHER", "fwd"), "的次女": ("FATHER", "fwd"),
}

                                    
TAIL_NOISE = ("名", "名叫", "叫作", "叫做", "叫")

                            
POST_RULES = {
    "之子": ("FATHER", "rev"), "之女": ("FATHER", "rev"),
    "之妻": ("SPOUSE", "fwd"), "之母": ("MOTHER", "fwd"),
    "之父": ("FATHER", "fwd"), "之弟": ("SIBLING", "fwd"),
    "之兄": ("SIBLING", "fwd"), "之妹": ("SIBLING", "fwd"),
}
COPULA = {"乃", "是", "即", "本"}

SYMMETRIC = {"SPOUSE", "SIBLING", "IN_LAW", "CLAN", "SWORN_BROTHER", "ALLY", "ENEMY"}
MAX_GAP = 4


def load_paras(book: str) -> dict[str, tuple[int, str]]:
    """pid -> (回次, 正文)"""
    out = {}
    for line in open(CORPUS / f"{book}.jsonl", encoding="utf-8"):
        if not line.strip():
            continue
        ch = json.loads(line)
        for p in ch["paras"]:
            out[p["pid"]] = (ch["chapter"], p["text"])
    return out


def load_mentions(book: str) -> dict[str, list[dict]]:
    g = defaultdict(list)
    for line in open(MENTION / f"mentions_{book}.jsonl", encoding="utf-8"):
        if line.strip():
            m = json.loads(line)
            g[m["pid"]].append(m)
    for pid in g:
        g[pid].sort(key=lambda x: x["start"])
    return g


def dedup_key(head, rel, tail):
    if rel in SYMMETRIC:
        a, b = sorted([head, tail])
        return f"{rel}|{a}|{b}"
    return f"{rel}|{head}|{tail}"


def main(book="红楼梦"):
    paras = load_paras(book)
    mentions = load_mentions(book)
    OUT.mkdir(parents=True, exist_ok=True)

    triples, seen, raw_hits = [], {}, 0
    for pid, ms in mentions.items():
        chapter, text = paras[pid]
        for a, b in zip(ms, ms[1:]):
            if a["eid"] == b["eid"]:
                continue
            gap = text[a["end"]:b["start"]]
            if len(gap) > MAX_GAP:
                continue

            rel = direction = None
            span_end = b["end"]

                         
            g = gap
            for noise in TAIL_NOISE:
                if g.endswith(noise) and len(g) > len(noise):
                    g = g[: -len(noise)]
                    break
            rule = GAP_RULES.get(g) or GAP_RULES.get(gap)
            if rule:
                rel, direction = rule

                                     
            elif gap in COPULA:
                after = text[b["end"]: b["end"] + 2]
                rule2 = POST_RULES.get(after)
                if rule2:
                    rel, direction = rule2
                    span_end = b["end"] + len(after)

            if not rel:
                continue
            h, t = (a, b) if direction == "fwd" else (b, a)
            raw_hits += 1
            key = dedup_key(h["eid"], rel, t["eid"])
            if key in seen:
                seen[key]["count"] += 1
                continue
            rec = {
                "head": h["eid"], "head_name": h["name"],
                "rel": rel, "rel_cn": rel,
                "tail": t["eid"], "tail_name": t["name"],
                "book": book, "chapter": chapter, "para": pid,
                "span": text[a["start"]:span_end],
                "confidence": 0.9, "source": "rule", "count": 1,
            }
            seen[key] = rec
            triples.append(rec)

    triples.sort(key=lambda r: (-r["count"], r["rel"]))
    with open(OUT / f"triples_{book}.jsonl", "w", encoding="utf-8") as w:
        for t in triples:
            w.write(json.dumps(t, ensure_ascii=False) + "\n")

    by_rel = Counter(t["rel"] for t in triples)
    stats = {"book": book, "raw_hits": raw_hits, "unique_triples": len(triples),
             "by_rel": by_rel.most_common(),
             "file": str(OUT / f"triples_{book}.jsonl")}
    (OUT / f"_stats_{book}.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[{book}] 原始命中 {raw_hits} 条 → 去重后 {len(triples)} 条关系\n")
    print("按关系类型：")
    for rel, c in by_rel.most_common():
        print(f"   {rel:<16}{c:>5}")
    print("\n随机抽 12 条人工看：")
    random.seed(7)
    for t in random.sample(triples, min(12, len(triples))):
        print(f"   第{t['chapter']:>3}回  {t['head_name']} --{t['rel']}--> "
              f"{t['tail_name']}   「{t['span']}」")
    print(f"\n产出 -> {OUT / f'triples_{book}.jsonl'}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "红楼梦")
