#!/usr/bin/env python3
"""
下载后处理：
  1. 修正标题行（去掉「第001回 第一回 ...」的重复回次）
  2. 清理站内高亮切分造成的汉字间残余空格（回目行除外）
  3. 重建合并全文
  4. 重建总 MANIFEST.json（四本合一份）+ 质量体检报告

用法：python postprocess.py
"""
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

ROOT = Path(os.getenv("KG_SOURCE_PATH", Path(__file__).resolve().parent.parent))
RAW = ROOT / "原文"
MERGED = ROOT / "合并"

EXPECT = {"红楼梦": 120, "三国演义": 120, "水浒传": 120, "西游记": 100}
SOURCE_URLS = {
    "红楼梦":   "https://hongloumeng.5000yan.com/",
    "三国演义": "https://sanguo.5000yan.com/",
    "水浒传":   "https://shuihu.5000yan.com/",
    "西游记":   "https://xiyouji.5000yan.com/",
}
EDITIONS = {
    "红楼梦":   "通行本 120 回（程乙本系统）",
    "三国演义": "毛宗岗批评本 120 回",
    "水浒传":   "120 回全本",
    "西游记":   "世德堂本系统 100 回",
}
CJK = r"\u3400-\u4dbf\u4e00-\u9fff"
CHAP_HEAD = re.compile(rf"^第\s*[零一二三四五六七八九十百\d]+\s*回\s*")
                                                 
ANNOT = re.compile(r"[（(][^（()）\n]{0,80}[）)]")
HAS_LATIN = re.compile(r"[a-zA-Zāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜüńňǹ]")


def split_annotation(line: str, bucket: list):
    """把「字（pīn yīn，释义）」拆成正文「字」，注释放进 bucket。"""
    def rep(m):
        t = m.group(0)
        if HAS_LATIN.search(t):
            bucket.append(t)
            return ""
        return t                                      
    return ANNOT.sub(rep, line)


def fix_title(line: str) -> str:
    """'第001回 第一回 甄士隐…' -> '第001回 甄士隐…'"""
    m = re.match(r"^(第\d{3}回)\s*(.*)$", line)
    if not m:
        return line
    no, rest = m.group(1), m.group(2).strip()
    rest = CHAP_HEAD.sub("", rest).strip()
    return f"{no} {rest}"


def clean_body(text: str, bucket: list) -> str:
    """清洗正文：抽注音释义、删汉字间残余空格；标题行原样保留。"""
    lines = text.split("\n")
    out = []
    for i, ln in enumerate(lines):
        if i == 0:                                     
            out.append(ln)
        else:
            ln = split_annotation(ln, bucket)
            out.append(re.sub(rf"(?<=[{CJK}])[ \t]+(?=[{CJK}])", "", ln))
    return "\n".join(out)


def main():
    MERGED.mkdir(parents=True, exist_ok=True)
    books = []

    for book, expect in EXPECT.items():
        chdir = RAW / book
        files = sorted(chdir.glob("第*回.txt"))
        if not files:
            print(f"[{book}] 目录为空，跳过")
            continue

        chapters, lens, annot_all = [], [], 0
        annot_lines = []
        for fp in files:
            text = fp.read_text(encoding="utf-8")
            body = text.split("\n", 1)
            title = fix_title(body[0])
            rest = body[1] if len(body) > 1 else ""
            bucket: list[str] = []
            new = clean_body(f"{title}\n{rest}", bucket)
            if bucket:
                annot_all += len(bucket)
                annot_lines.append(f"第{int(fp.stem[1:4]):03d}回\n" + "\n".join(bucket) + "\n")
            if new != text:
                fp.write_text(new, encoding="utf-8")
            n = len(re.sub(r"\s", "", new))
            lens.append(n)
            chapters.append({"no": int(fp.stem[1:4]), "file": fp.name, "chars": n,
                             "sha256": hashlib.sha256(fp.read_bytes()).hexdigest()})

        if annot_lines:
            adir = ROOT / "注释"
            adir.mkdir(parents=True, exist_ok=True)
            (adir / f"{book}_注音释义.txt").write_text(
                "\n".join(annot_lines), encoding="utf-8")

        merged = MERGED / f"{book}.txt"
        merged.write_text("\n\n\n".join(
            (chdir / c["file"]).read_text(encoding="utf-8").strip() for c in chapters) + "\n",
            encoding="utf-8")

        total = sum(lens)
        short = [c["no"] for c, n in zip(chapters, lens) if n < 2000]
        books.append({
            "book": book, "source": SOURCE_URLS.get(book, ""),
            "edition": EDITIONS.get(book, ""),
            "chapters_expected": expect, "chapters_fetched": len(chapters),
            "chars_no_ws": total, "avg_chars_per_chapter": total // len(chapters),
            "min_chapter": min(lens), "max_chapter": max(lens),
            "suspicious_short_chapters": short,
            "status": "OK" if len(chapters) == expect and not short else "REVIEW",
            "annotations_removed": annot_all,
            "merged_file": str(merged),
            "merged_sha256": hashlib.sha256(merged.read_bytes()).hexdigest(),
            "chapters": chapters,
        })
        print(f"[{book}] {len(chapters)}/{expect} 回 | {total:,} 字 | "
              f"均 {total//len(chapters)} 字/回 | 最短 {min(lens)} 最长 {max(lens)}"
              + (f" | ⚠ 偏短回目 {short}" if short else ""))

    manifest = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_site": "5000言（https://www.5000yan.com）",
        "editions": EDITIONS,
        "total_chars": sum(b["chars_no_ws"] for b in books),
        "note": "原文属公版古籍。此处为网络通行本的数字化文本，已逐回核对回数与篇幅。"
                "正式研究引用前建议抽样与影印本对读。",
        "books": books,
    }
    (ROOT / "MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n合计 {manifest['total_chars']:,} 字")
    print(f"清单 -> {ROOT / 'MANIFEST.json'}")


if __name__ == "__main__":
    main()

