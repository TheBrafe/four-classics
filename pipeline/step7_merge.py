"""
工序 7 · 证据校验与合并
========================
规则路（精度 1.0、覆盖窄）与 LLM 路（覆盖广、精度约 0.8）在这里合流。

合并策略 —— 用「来源一致性」给置信度定级，而不是凭感觉给个 0.8：

    两路都抽到    →  0.95   （最强的边，几乎不可能错）
    仅规则抽到    →  0.90
    仅 LLM 抽到   →  0.70   （进人工复核队列）

另外做四件事：
  1. 对称关系归一，避免「夫妻」出现两条反向边
  2. 方向冲突检测：同一对人出现 A→B 与 B→A 的非对称关系，标出来人工判
  3. 别名归一后的自环清理
  4. 输出复核队列 CSV，按风险排序 —— 让人只看该看的

输出：图谱/graph_{书名}.jsonl
      图谱/review_{书名}.csv
"""
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import ontology as OT

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "图谱"

SYMMETRIC = {"SPOUSE", "SIBLING", "IN_LAW", "CLAN", "SWORN_BROTHER", "ALLY", "ENEMY"}
                          
DROP_REL = {"ALIAS_OF", "CLAN", "MENTION_IN", "NICKNAME", "APPEAR_IN", "VERSE_IN"}
RISKY = {"MASTER_SERVANT", "IN_LAW", "ALLY", "ENEMY", "SIBLING", "UNCLE", "GIVE"}

              
                                      
                                             
GATE = {
    "MASTER_SERVANT": ("丫鬟", "丫头", "丫环", "婢", "小厮", "仆人", "门下",
                       "伺候", "伏侍", "服侍", "乳母", "陪房", "屋里人"),
    "SIBLING": ("胞", "兄", "弟", "姐", "妹", "一母"),
    "SPOUSE": ("妻", "妾", "嫁", "娶", "夫人", "媳妇", "二房", "正室", "娘子"),
    "FATHER": ("子", "女", "生", "父"),
    "MOTHER": ("母", "生", "养"),
    "CONCUBINE": ("妾", "二房", "收房", "屋里"),
    "SWORN_BROTHER": ("结拜", "结义", "义结", "盟誓"),
}


def gate_pass(r: dict) -> bool:
    kws = GATE.get(r["rel"])
    if not kws:
        return True
    return any(k in r["span"] for k in kws)


def key_of(r):
    if r["rel"] in SYMMETRIC:
        a, b = sorted([r["head"], r["tail"]])
        return f"{r['rel']}|{a}|{b}"
    return f"{r['rel']}|{r['head']}|{r['tail']}"


def load(name):
    p = OUT / name
    if not p.exists():
        return []
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def main(book="红楼梦"):
    rule = load(f"triples_{book}.jsonl")
    llm = load(f"triples_llm_{book}.jsonl")
    print(f"规则路 {len(rule)} 条 | LLM 路 {len(llm)} 条")

    dropped = Counter()

    def gated(rows):
        keep = []
        for r in rows:
            if r["rel"] in DROP_REL:
                dropped["__直接剔除__"] += 1
                continue
            if gate_pass(r):
                keep.append(r)
            else:
                dropped[r["rel"]] += 1
        return keep

    rule, llm = gated(rule), gated(llm)
    if dropped:
        print(f"关键词闸门拦下 {sum(dropped.values())} 条：" +
              "、".join(f"{k}×{v}" for k, v in dropped.most_common()))
    print(f"闸门后 规则路 {len(rule)} 条 | LLM 路 {len(llm)} 条")

    merged: dict[str, dict] = {}
    for src, rows, conf, label in (("rule", rule, 0.90, "rule"),
                                   ("llm", llm, 0.70, "llm")):
        for r in rows:
            k = key_of(r)
            if r["head"] == r["tail"]:
                continue
            if k in merged:
                merged[k]["confidence"] = 0.95
                merged[k]["source"] = "rule+llm"
                merged[k]["support"] += 1
                continue
            rec = dict(r)
            rec["confidence"] = conf
            rec["source"] = label
            rec["support"] = 1
            merged[k] = rec

    triples = sorted(merged.values(), key=lambda r: (-r["confidence"], r["rel"]))

                                    
    pair_dir = defaultdict(set)
    for r in triples:
        if r["rel"] not in SYMMETRIC:
            pair_dir[tuple(sorted([r["head"], r["tail"]]))].add((r["head"], r["rel"], r["tail"]))
    conflicts = {f"{a}|{b}": sorted(v) for (a, b), v in pair_dir.items()
                 if len({x[1] for x in v}) > 1}

    with open(OUT / f"graph_{book}.jsonl", "w", encoding="utf-8") as w:
        for r in triples:
            w.write(json.dumps(r, ensure_ascii=False) + "\n")

                               
    review = [r for r in triples if r["source"] == "llm" and r["rel"] in RISKY]
    with open(OUT / f"review_{book}.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["可信度判定", "头", "关系", "尾", "回次", "原文证据", "处置"])
        for r in review:
            w.writerow(["待核", r["head_name"], r["rel"], r["tail_name"],
                        r["chapter"], r["span"], ""])

        
    by_src = Counter(r["source"] for r in triples)
    by_rel = Counter(r["rel"] for r in triples)
    deg = Counter()
    for r in triples:
        deg[r["head_name"]] += 1
        deg[r["tail_name"]] += 1

    stats = {"book": book, "total": len(triples), "by_source": by_src.most_common(),
             "by_rel": by_rel.most_common(), "top_degree": deg.most_common(15),
             "direction_conflicts": conflicts, "review_queue": len(review)}
    (OUT / f"_stats_graph_{book}.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n合并后 {len(triples)} 条")
    for s, c in by_src.most_common():
        print(f"   来源 {s:<10}{c:>5}")
    print("\n按关系：")
    for rel, c in by_rel.most_common():
        print(f"   {rel:<16}{c:>5}")
    print("\n关系最多的节点：")
    print("   " + "、".join(f"{n}({c})" for n, c in deg.most_common(10)))
    if conflicts:
        print(f"\n⚠ 方向冲突 {len(conflicts)} 组，已记入 stats，需人工判")
    print(f"\n复核队列 {len(review)} 条 -> {OUT / f'review_{book}.csv'}")
    print(f"图数据 -> {OUT / f'graph_{book}.jsonl'}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "红楼梦")
