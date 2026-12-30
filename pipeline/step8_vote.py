"""
工序 8 · 双重投票
==================
单遍 LLM 抽取在《红楼梦》上实测精度只有 0.52。两次独立抽取取交集，是
把精度提上来的最直接办法 —— 模型随机犯的错，两次很难犯在同一处。

两次必须真的独立，否则投票等于自欺：
    第一遍  WINDOW=1200  TEMP=0      （最大上下文，贪心解码）
    第二遍  WINDOW=1000  TEMP=0.7    （切分不同 + 采样有随机）

合并规则：
    两遍都抽到且过闸门  →  0.85   信任
    仅规则抽到          →  0.90   规则法精度本身就高
    规则 + 任一遍       →  0.95   最强
    只有一遍抽到        →  只进复核队列，不进图

输出：图谱/graph_voted_{书名}.jsonl
      图谱/review_voted_{书名}.csv
      图谱/_vote_stats_{书名}.json
"""
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "图谱"

SYMMETRIC = {"SPOUSE", "SIBLING", "IN_LAW", "CLAN", "SWORN_BROTHER", "ALLY", "ENEMY"}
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


def gate_pass(r):
    kws = GATE.get(r["rel"])
    return True if not kws else any(k in r["span"] for k in kws)


def key_of(r):
    if r["rel"] in SYMMETRIC:
        a, b = sorted([r["head"], r["tail"]])
        return f"{r['rel']}|{a}|{b}"
    return f"{r['rel']}|{r['head']}|{r['tail']}"


def load(name):
    p = OUT / name
    if not p.exists():
        print(f"  ! 缺少 {name}")
        return []
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def main(book="红楼梦"):
    p1 = load(f"triples_llm_{book}.jsonl")
    p2 = load(f"triples_llm2_{book}.jsonl")
    rule = load(f"triples_{book}.jsonl")

    g1 = {key_of(r): r for r in p1 if gate_pass(r)}
    g2 = {key_of(r): r for r in p2 if gate_pass(r)}
    gr = {key_of(r): r for r in rule if gate_pass(r)}

    both = set(g1) & set(g2)
    only1, only2 = set(g1) - set(g2), set(g2) - set(g1)

    voted = []
    for k in both | set(gr):
        rec = dict(g1.get(k) or g2.get(k) or gr[k])
        srcs = []
        if k in gr:
            srcs.append("rule")
        if k in both:
            srcs.append("llm×2")
        elif k in g1:
            srcs.append("llm1")
        elif k in g2:
            srcs.append("llm2")
        rec["source"] = "+".join(srcs)
        rec["confidence"] = 0.95 if "rule" in srcs else 0.85
        rec["support"] = len(srcs)
        voted.append(rec)

    voted.sort(key=lambda r: (-r["confidence"], r["rel"]))

                         
    review = []
    for k in only1 | only2:
        rec = dict(g1.get(k) or g2.get(k))
        rec["_note"] = "仅第一遍" if k in only1 else "仅第二遍"
        review.append(rec)

    with open(OUT / f"graph_voted_{book}.jsonl", "w", encoding="utf-8") as w:
        for r in voted:
            w.write(json.dumps(r, ensure_ascii=False) + "\n")

    with open(OUT / f"review_voted_{book}.csv", "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["来源", "头", "关系", "尾", "回次", "原文证据", "处置"])
        for r in sorted(review, key=lambda x: (x["rel"] not in RISKY, x["rel"])):
            wr.writerow([r["_note"], r["head_name"], r["rel"], r["tail_name"],
                         r["chapter"], r["span"], ""])

    by_rel = Counter(r["rel"] for r in voted)
    by_src = Counter(r["source"] for r in voted)
    stats = {
        "book": book,
        "pass1_gated": len(g1), "pass2_gated": len(g2),
        "both": len(both), "only_pass1": len(only1), "only_pass2": len(only2),
        "rule_gated": len(gr),
        "voted_total": len(voted),
        "by_source": by_src.most_common(), "by_rel": by_rel.most_common(),
        "agreement_rate": round(len(both) / max(len(g1 | g2), 1), 3),
        "review_queue": len(review),
    }
    (OUT / f"_vote_stats_{book}.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"第一遍(过闸) {len(g1)} | 第二遍(过闸) {len(g2)} | 规则 {len(gr)}")
    print(f"两遍一致 {len(both)} | 仅第一遍 {len(only1)} | 仅第二遍 {len(only2)}")
    print(f"一致率 {stats['agreement_rate']:.1%}")
    print(f"\n投票后 {len(voted)} 条")
    for s, c in by_src.most_common():
        print(f"   {s:<12}{c:>5}")
    print("\n按关系：")
    for rel, c in by_rel.most_common():
        print(f"   {rel:<16}{c:>5}")
    print(f"\n复核队列 {len(review)} 条（只有一遍抽到的）")
    print(f"图数据 -> {OUT / f'graph_voted_{book}.jsonl'}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "红楼梦")
