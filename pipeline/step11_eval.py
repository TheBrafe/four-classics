"""
工序 11 · 评测（P / R / F1）
=============================
没有标准答案的"准确率"是自欺欺人。这个脚本做三件事：

  1. 拿人工标注的 gold 当作真值，算 P / R / F1
  2. 按关系类型分组算，找出哪一类最不可靠
  3. 把「漏了什么」「错成什么」逐条列出来 —— 这比一个数字有用得多

匹配规则：
  对称关系按无序对匹配（夫妻、兄弟等），非对称按有向匹配。
  只比 (关系, 头, 尾)，不比对证据文本 —— 证据由另一套断言管。

用法：
    python step11_eval.py --gold ../评测/gold_红楼梦_002回.csv \
                          --pred ../图谱/graph_红楼梦.jsonl --chapter 2
"""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

SYMMETRIC = {"SPOUSE", "SIBLING", "IN_LAW", "CLAN", "SWORN_BROTHER", "ALLY", "ENEMY"}


def k(rel, h, t):
    if rel in SYMMETRIC:
        a, b = sorted([h, t])
        return (rel, a, b)
    return (rel, h, t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", required=True)
    ap.add_argument("--pred", required=True)
    ap.add_argument("--chapter", type=int)
    a = ap.parse_args()

    gold = set()
    gold_rows = []
    for r in csv.DictReader(open(a.gold, encoding="utf-8-sig")):
        kk = k(r["rel"], r["head"].strip(), r["tail"].strip())
        gold.add(kk)
        gold_rows.append(kk)

    preds = []
    for line in open(a.pred, encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        if a.chapter and r.get("chapter") != a.chapter:
            continue
        preds.append(r)

    pred_set = {k(r["rel"], r["head_name"], r["tail_name"]) for r in preds}
    tp = gold & pred_set
    fp = pred_set - gold
    fn = gold - pred_set

    P = len(tp) / len(pred_set) if pred_set else 0.0
    R = len(tp) / len(gold) if gold else 0.0
    F1 = 2 * P * R / (P + R) if (P + R) else 0.0

    print(f"评测范围：{'第%d回' % a.chapter if a.chapter else '全书'}")
    print(f"gold {len(gold)} 条 | 预测 {len(pred_set)} 条")
    print(f"命中 {len(tp)} | 误抽 {len(fp)} | 漏抽 {len(fn)}")
    print(f"\n  Precision = {P:.3f}")
    print(f"  Recall    = {R:.3f}")
    print(f"  F1        = {F1:.3f}")

    if fn:
        print(f"\n【漏抽 {len(fn)} 条】")
        for kk in sorted(fn):
            print(f"   {kk[0]:<16}{kk[1]} → {kk[2]}")
    if fp:
        print(f"\n【误抽 {len(fp)} 条】")
        for kk in sorted(fp):
            print(f"   {kk[0]:<16}{kk[1]} → {kk[2]}")

           
    by = Counter(kk[0] for kk in gold)
    print("\n【按关系类型】")
    print(f"   {'关系':<16}{'gold':>6}{'命中':>6}{'召回':>8}")
    for rel, n in by.most_common():
        hit = sum(1 for kk in tp if kk[0] == rel)
        print(f"   {rel:<16}{n:>6}{hit:>6}{hit / n:>7.0%}")


if __name__ == "__main__":
    main()
