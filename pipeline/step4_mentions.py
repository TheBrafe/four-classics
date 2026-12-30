"""
工序 4 · 实体识别与链接
========================
用别名词典做「最长优先匹配」，不用预训练模型。

为什么不用 NER 模型：
  古文里「却说」「且说」「某某道」这类结构会让模型大量误报；
  词典匹配零幻觉、精度接近 1.0，代价是召回受词典覆盖度限制。
  本项目的取舍是——宁可少抽，不可抽错。

三个工程细节：
  1. 最长优先：「贾宝玉」不会被切成「宝玉」，「凤姐儿」不会被切成「凤姐」
  2. 匹配不重叠：一处文字只归属一个实体
  3. 全部落 pid + 字符偏移：后面每条关系都要靠它回指原文

输出：提及/mentions_{书名}.jsonl
"""
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "语料"
DICT = ROOT / "词典"
OUT = ROOT / "提及"


class Trie:
    __slots__ = ("ch", "eid")

    def __init__(self):
        self.ch: dict[str, "Trie"] = {}
        self.eid: str | None = None

    def add(self, s: str, eid: str):
        node = self
        for c in s:
            node = node.ch.setdefault(c, Trie())
        node.eid = eid

    def longest(self, text: str, i: int):
        """返回 (结束位置, 实体ID)；没有命中返回 None。"""
        node, best, j = self, None, i
        n = len(text)
        while j < n and text[j] in node.ch:
            node = node.ch[text[j]]
            j += 1
            if node.eid:
                best = (j, node.eid)
        return best


def load_dict(book: str):
    path = DICT / f"{book}_人物.csv"
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    trie = Trie()
    meta = {}
    for r in rows:
        eid, name = r["id"].strip(), r["正名"].strip()
        aliases = [a.strip() for a in (r["别名"] or "").split("|") if a.strip()]
        meta[eid] = {"name": name, "type": r["类型"].strip() or "Person",
                     "aliases": aliases}
        for s in [name] + aliases:
            trie.add(s, eid)
    return trie, meta


def scan(text: str, trie: Trie):
    """最长优先、不重叠扫描，返回 [(start, end, eid)]。"""
    hits, i, n = [], 0, len(text)
    while i < n:
        m = trie.longest(text, i)
        if m:
            end, eid = m
            hits.append((i, end, eid))
            i = end
        else:
            i += 1
    return hits


def main(book="红楼梦"):
    trie, meta = load_dict(book)
    OUT.mkdir(parents=True, exist_ok=True)
    out_path = OUT / f"mentions_{book}.jsonl"

    total, per_entity, per_chapter = 0, Counter(), Counter()
    with open(out_path, "w", encoding="utf-8") as w:
        for line in open(CORPUS / f"{book}.jsonl", encoding="utf-8"):
            if not line.strip():
                continue
            ch = json.loads(line)
            for p in ch["paras"]:
                text = p["text"]
                hits = scan(text, trie)
                if not hits:
                    continue
                for s, e, eid in hits:
                    w.write(json.dumps({
                        "pid": p["pid"], "book": book, "chapter": ch["chapter"],
                        "start": s, "end": e, "surface": text[s:e],
                        "eid": eid, "name": meta[eid]["name"],
                        "type": meta[eid]["type"],
                    }, ensure_ascii=False) + "\n")
                total += len(hits)
                per_chapter[ch["chapter"]] += len(hits)
                for _, _, eid in hits:
                    per_entity[meta[eid]["name"]] += 1

    stats = {
        "book": book,
        "mentions": total,
        "entities_hit": len(per_entity),
        "entities_total": len(meta),
        "avg_per_chapter": round(total / max(len(per_chapter), 1), 1),
        "top20": per_entity.most_common(20),
        "never_matched": [m["name"] for eid, m in meta.items()
                          if m["name"] not in per_entity],
        "file": str(out_path),
    }
    (OUT / f"_stats_{book}.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[{book}] 提及 {total:,} 处 | 命中人物 {len(per_entity)}/{len(meta)} | "
          f"均 {stats['avg_per_chapter']} 处/回")
    print("\n出现最多：")
    for name, c in per_entity.most_common(12):
        print(f"   {name:<8}{c:>6}")
    if stats["never_matched"]:
        print(f"\n未命中的实体 {len(stats['never_matched'])} 个："
              f"{'、'.join(stats['never_matched'][:12])}")
    print(f"\n产出 -> {out_path}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "红楼梦")
