"""
工序 1 · 语料结构化
=====================
输入：原文/{书名}/第NNN回.txt      （工序 0 的产物）
输出：语料/{书名}.jsonl            一回一行，段落带稳定 ID
      语料/_stats.json             体检数据

为什么要有 para_id：
  后面每一条三元组都要靠「书-回-段」定位到原文某一句话。
  没有稳定段落编号，证据链就是断的，图谱也就没法溯源。

段落 ID 格式：HLM-003-0012
                  │    │    └ 段内序号（0 起）
                  │    └────── 回次
                  └─────────── 书代号
"""
import json
import re
import sys
from pathlib import Path

import ontology as OT

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "原文"
OUT = ROOT / "语料"

TITLE = re.compile(r"^第(\d{3})回\s*(.*)$")


def parse_chapter(fp: Path, code: str) -> dict:
    text = fp.read_text(encoding="utf-8")
    lines = text.split("\n", 1)
    m = TITLE.match(lines[0].strip())
    if not m:
        raise ValueError(f"{fp.name} 首行不是回目: {lines[0][:40]}")
    chapter, title = int(m.group(1)), m.group(2).strip()

    body = lines[1] if len(lines) > 1 else ""
                        
    chunks = re.split(r"\n\s*\n", body)
    paras, no = [], 0
    for c in chunks:
                                      
        t = re.sub(r"\s*\n\s*", "", c).strip()
        if not t:
            continue
        paras.append({"pid": f"{code}-{chapter:03d}-{no:04d}",
                      "idx": no, "text": t})
        no += 1

    return {"book": OT.BOOKS[code]["cn"], "code": code,
            "chapter": chapter, "title": title, "paras": paras}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    stats, problems = {}, []

    for code, meta in OT.BOOKS.items():
        cn, expect = meta["cn"], meta["chapters"]
        files = sorted((RAW / cn).glob("第*回.txt"))
        if not files:
            problems.append(f"{cn}: 原文目录为空")
            continue

        rows = []
        for fp in files:
            try:
                rows.append(parse_chapter(fp, code))
            except Exception as e:
                problems.append(f"{cn}/{fp.name}: {e}")

                            
        nums = [r["chapter"] for r in rows]
        missing = sorted(set(range(1, expect + 1)) - set(nums))
        empty = [r["chapter"] for r in rows if len(r["paras"]) < 3]
        if missing:
            problems.append(f"{cn}: 缺回 {missing[:10]}")
        if empty:
            problems.append(f"{cn}: 段落异常少的回 {empty[:10]}")

        out = OUT / f"{cn}.jsonl"
        with open(out, "w", encoding="utf-8") as w:
            for r in rows:
                w.write(json.dumps(r, ensure_ascii=False) + "\n")

        n_paras = sum(len(r["paras"]) for r in rows)
        n_chars = sum(len(p["text"]) for r in rows for p in r["paras"])
        lens = [len(p["text"]) for r in rows for p in r["paras"]]
        stats[cn] = {
            "code": code, "chapters": len(rows), "chapters_expected": expect,
            "paras": n_paras, "chars": n_chars,
            "avg_para_chars": round(n_chars / max(n_paras, 1), 1),
            "max_para_chars": max(lens) if lens else 0,
            "short_paras_lt10": sum(1 for x in lens if x < 10),
            "file": str(out),
        }
        print(f"[{cn}] {len(rows)}/{expect} 回 | {n_paras:,} 段 | "
              f"{n_chars:,} 字 | 段均 {stats[cn]['avg_para_chars']} 字")

    (OUT / "_stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    total_p = sum(s["paras"] for s in stats.values())
    total_c = sum(s["chars"] for s in stats.values())
    print(f"\n合计 {len(stats)} 本 / {total_p:,} 段 / {total_c:,} 字")
    print(f"产出 -> {OUT}")

    if problems:
        print("\n⚠ 发现问题：")
        for p in problems:
            print("  -", p)
        sys.exit(1)
    print("完整性校验通过")


if __name__ == "__main__":
    main()
