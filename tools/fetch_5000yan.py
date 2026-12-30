#!/usr/bin/env python3
"""
四大名著全文下载器（5000言 · 通行本逐回抓取）

特点：
  * 纯标准库，无需 pip 安装任何依赖
  * 逐回抓取 + 断点续传（已存在的文件跳过，可反复重跑）
  * 自动核对回数（三国120 / 水浒120 / 西游100 / 红楼120）
  * 生成 MANIFEST.json：来源 URL、回数、字数、每章 sha256，便于日后校验与引用
  * 限速 0.4s，不并发，避免给站点造成压力

用法：
    python fetch_5000yan.py                 # 四本全下
    python fetch_5000yan.py --book 红楼梦     # 只下一本
    python fetch_5000yan.py --delay 0.8     # 放慢速度
"""
import argparse
import gzip
import hashlib
import html as htmllib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

                         
BOOKS = {
    "红楼梦":   ("https://hongloumeng.5000yan.com/", 120, "通行本 120 回（程乙本系统）"),
    "三国演义": ("https://sanguo.5000yan.com/",      120, "毛宗岗批评本 120 回"),
    "水浒传":   ("https://shuihu.5000yan.com/",      120, "120 回全本"),
    "西游记":   ("https://xiyouji.5000yan.com/",     100, "世德堂本系统 100 回"),
}

CN_DIGIT = {c: i for i, c in enumerate("零一二三四五六七八九")}
CN_CHARS = "零一二三四五六七八九十百"
BASE = ""                               


def cn2int(s: str) -> int:
    if not s:
        return 0
    if s == "十":
        return 10
    total = section = num = 0
    for ch in s:
        if ch in CN_DIGIT:
            num = CN_DIGIT[ch]
        elif ch == "十":
            section += (num or 1) * 10
            num = 0
        elif ch == "百":
            section += (num or 1) * 100
            num = 0
    return total + section + num


def fetch(url: str, retries: int = 3) -> str:
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Referer": BASE or url,
            })
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            if raw[:3] == b"\xef\xbb\xbf":
                raw = raw[3:]
            return raw.decode("utf-8", errors="replace")
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"请求失败 {url}: {last}")


def parse_toc(index_html: str) -> list[tuple[int, str, str]]:
    """从目录页解析 [(回号, 回目, 章节URL)]，按回号去重排序。"""
    links = re.findall(r'<a[^>]+href="([^"]+)"[^>]*>\s*([^<]{2,60}?)\s*</a>', index_html)
    found: dict[int, tuple[str, str]] = {}
    for href, text in links:
        text = re.sub(r"\s+", " ", htmllib.unescape(text)).strip()
        m = re.match(r"^第\s*(\d+)\s*回", text) or re.match(rf"^第\s*([{CN_CHARS}]+)\s*回", text)
        if not m:
            continue
        raw = m.group(1)
        no = int(raw) if raw.isdigit() else cn2int(raw)
        if not (1 <= no <= 200):
            continue
        if href.startswith("/"):
            href = BASE.rstrip("/") + href
        elif href.startswith("http"):
            pass
        else:
            href = BASE + href
        found.setdefault(no, (text, href))
    return [(no, t, u) for no, (t, u) in sorted(found.items())]


def extract_body(page_html: str) -> list[str]:
    """抽取 <article> 内的段落文本，去掉站内高亮 span 等标签。"""
    m = re.search(r"<article[^>]*>(.*?)</article>", page_html, re.S)
    body = m.group(1) if m else page_html
    paras = re.findall(r"<p[^>]*>(.*?)</p>", body, re.S)
    out = []
    for p in paras:
        t = re.sub(r"<br\s*/?>", "\n", p, flags=re.I)
        t = re.sub(r"<[^>]+>", "", t)
        t = htmllib.unescape(t)
        t = t.replace("\u3000", " ")
        t = re.sub(r"[ \t]+", " ", t).strip()
        if not t:
            continue
        if any(k in t for k in ("5000言", "本站", "转载请注明", "扫码", "微信公众号")):
            continue
        out.append(t)
    return out


def run(book: str, out_root: Path, delay: float) -> dict:
    global BASE
    url, expect, edition = BOOKS[book]
    BASE = url

    print(f"\n{'=' * 54}\n[{book}] 目录页 {url}")
    toc = parse_toc(fetch(url))
    print(f"[{book}] 解析到 {len(toc)} 回（预期 {expect}）")
    if not toc:
        raise RuntimeError("目录解析为空，页面结构可能已变")

    chdir = out_root / book
    chdir.mkdir(parents=True, exist_ok=True)
    files, total_chars, bad = [], 0, []

    for i, (no, title, curl) in enumerate(toc, 1):
        fp = chdir / f"第{no:03d}回.txt"
        if fp.exists() and fp.stat().st_size > 300:
            text = fp.read_text(encoding="utf-8")
        else:
            try:
                paras = extract_body(fetch(curl))
            except Exception as e:
                print(f"  ! 第{no}回 失败: {e}")
                bad.append(no)
                continue
            if len("".join(paras)) < 300:
                print(f"  ! 第{no}回 正文过短（{len(''.join(paras))} 字），跳过")
                bad.append(no)
                continue
            text = f"第{no:03d}回 {title}\n\n" + "\n\n".join(paras)
            fp.write_text(text, encoding="utf-8")
            time.sleep(delay)

        n = len(text)
        total_chars += n
        files.append({"no": no, "file": fp.name, "chars": n,
                      "sha256": hashlib.sha256(fp.read_bytes()).hexdigest()})
        if i % 20 == 0 or i == len(toc):
            print(f"  进度 {i}/{len(toc)}  （累计 {total_chars:,} 字）")

    merged = out_root.parent / "合并" / f"{book}.txt"
    merged.parent.mkdir(parents=True, exist_ok=True)
    parts = [(chdir / f["file"]).read_text(encoding="utf-8").strip()
             for f in sorted(files, key=lambda x: x["no"])]
    merged.write_text("\n\n\n".join(parts) + "\n", encoding="utf-8")

    status = "OK" if len(files) == expect else "COUNT_MISMATCH"
    print(f"[{book}] {len(files)}/{expect} 回，{total_chars:,} 字 -> {merged}")
    return {"book": book, "source": url, "edition": edition,
            "chapters_expected": expect, "chapters_fetched": len(files),
            "chars": total_chars, "status": status,
            "missing": bad, "merged": str(merged), "chapters": files}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", choices=list(BOOKS))
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "原文"))
    ap.add_argument("--delay", type=float, default=0.4)
    a = ap.parse_args()

    out_root = Path(a.out)
    out_root.mkdir(parents=True, exist_ok=True)
    targets = [a.book] if a.book else list(BOOKS)

    report, t0 = [], time.time()
    for b in targets:
        try:
            report.append(run(b, out_root, a.delay))
        except Exception as e:
            print(f"[{b}] 失败: {e}")
            report.append({"book": b, "status": "ERROR", "error": str(e)})

    manifest = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_site": "5000言（https://www.5000yan.com）",
        "note": "原文为公版古籍；此处为网络通行本的数字化文本，已逐回核对回数。"
                "用于正式研究前建议抽样与影印本对读。",
        "books": report,
    }
    mf = out_root.parent / "MANIFEST.json"
    mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n总耗时 {time.time() - t0:.0f}s，清单已写入 {mf}")

    if any(r.get("status") != "OK" for r in report):
        sys.exit(1)


if __name__ == "__main__":
    main()
