"""
工序 3 · 别名词典体检
======================
词典是人写的，人一定会记错。这个脚本不靠"我觉得"，而是拿词典去原文里数：

  1. 哪些别名在原文里一次都没出现        → 多半记错，或写法不同（异体字、简体差异）
  2. 哪些别名同时指向两个人物            → 必须先解决，否则实体识别直接错并
  3. 哪些别名太短且高频                  → 误匹配风险，考虑降级为弱别名
  4. 哪些别名是另一个别名的子串          → 确认最长匹配能处理

输出：词典/_check_{书名}.json + 终端报告
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "语料"
DICT = ROOT / "词典"


def load_dict(book: str):
    path = DICT / f"{book}_人物.csv"
                                  
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    entities, alias2ids = {}, defaultdict(set)
    for r in rows:
        eid = r["id"].strip()
        name = r["正名"].strip()
        etype = r["类型"].strip() or "Person"
        aliases = [a.strip() for a in (r["别名"] or "").split("|") if a.strip()]
        entities[eid] = {"id": eid, "name": name, "type": etype,
                         "aliases": aliases, "desc": (r["说明"] or "").strip()}
        for a in [name] + aliases:
            alias2ids[a].add(eid)
    return rows, entities, alias2ids


def load_text(book: str) -> str:
    path = CORPUS / f"{book}.jsonl"
    parts = []
    for line in open(path, encoding="utf-8"):
        if line.strip():
            d = json.loads(line)
            parts.extend(p["text"] for p in d["paras"])
    return "\n".join(parts)


def main(book="红楼梦"):
    rows, entities, alias2ids = load_dict(book)
    text = load_text(book)
    print(f"词典 {len(rows)} 人 / 别名 {len(alias2ids)} 个 | 语料 {len(text):,} 字\n")

                    
    counts = {a: text.count(a) for a in alias2ids}
    zero = sorted([a for a, c in counts.items() if c == 0])
    weak = sorted([a for a, c in counts.items() if 0 < c < 3])

                                              
    alias_only_missing = []
    entity_missing = []
    for eid, e in entities.items():
        forms = [e["name"]] + e["aliases"]
        if counts.get(e["name"], 0) == 0:
            if any(counts.get(a, 0) > 0 for a in e["aliases"]):
                alias_only_missing.append(e["name"])
            else:
                entity_missing.append(e["name"])

                   
    conflicts = {a: sorted(ids) for a, ids in alias2ids.items() if len(ids) > 1}

                             
    risky = sorted([(a, counts[a]) for a in alias2ids
                    if len(a) <= 2 and counts[a] >= 100],
                   key=lambda x: -x[1])

                          
    substr = []
    keys = sorted(alias2ids, key=len)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if len(b) > len(a) and a in b:
                substr.append(f"{a} ⊂ {b}")
                break

    report = {"book": book, "entities": len(entities), "aliases": len(alias2ids),
              "never_appear": zero, "rare_lt3": weak,
              "entity_completely_missing": entity_missing,
              "name_missing_but_alias_ok": alias_only_missing,
              "conflicts": {a: [entities[i]["name"] for i in ids]
                            for a, ids in conflicts.items()},
              "risky_short": [{"alias": a, "count": c} for a, c in risky[:15]],
              "substring_pairs": substr[:30]}

    (DICT / f"_check_{book}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    def show(title, items, limit=25):
        print(f"【{title}】{len(items)}")
        for x in items[:limit]:
            print("   ", x)
        if len(items) > limit:
            print(f"    … 另有 {len(items) - limit} 项，见 _check_{book}.json")
        print()

    show("整个实体在原文中查无此人（必须处理）", entity_missing)
    show("正名未出现但别名命中（正常，正名只是规范标签）", alias_only_missing)
    show("别名在原文从未出现（可删，不影响正确性）", zero)
    show("出现不足 3 次（弱别名，可考虑删）", weak)
    show("一别名多人物（必须解决）",
         [f"{a} -> {'/'.join(entities[i]['name'] for i in ids)}"
          for a, ids in conflicts.items()])
    show("双字高频别名（误匹配风险）", [f"{a} ×{c}" for a, c in risky[:15]])

    print(f"体检报告 -> {DICT / f'_check_{book}.json'}")
    if conflicts:
        print("\n⚠ 存在别名冲突，工序 4 之前必须清理")
        sys.exit(1)
    print("\n无别名冲突，可进入工序 4")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "红楼梦")
