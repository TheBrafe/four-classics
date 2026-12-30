"""Extract, validate and deduplicate a versioned Neo4j snapshot."""
import argparse
import csv
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re

from rules import BOOKS, PERSON_RELATIONS, RELATIONS, RELATION_ALIASES, REVERSIBLE_ACTIONS, TYPES, edge_key, normalize
from storage import ROOT

DATA = ROOT / "数据"
                                                                              
GENERIC = {"老太太", "老祖宗", "大老爷", "大奶奶", "二奶奶", "奶奶", "姑娘",
           "宝玉", "李氏", "清风", "明月", "行者", "佛祖", "卧龙", "西海", "铁扇"}
ALIAS_ADDITIONS = {"甄宝玉": ("宝玉",), "侍书": ("待书",)}
EXPLICIT = {
    "父亲": ("FATHER", True), "之父": ("FATHER", True),
    "母亲": ("MOTHER", True), "之母": ("MOTHER", True),
    "之妻": ("SPOUSE", False), "妻子": ("SPOUSE", False),
    "丫鬟": ("MASTER_SERVANT", False), "丫头": ("MASTER_SERVANT", False),
    "徒弟": ("MASTER_DISCIPLE", False), "师父": ("MASTER_DISCIPLE", True),
}


def inputs(name):
    for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            yield line.split("|")


def jsonl(path):
    with path.open(encoding="utf-8-sig") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle)


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def evidence_slice(text, start, end, margin=38):
    return text[max(0, start - margin):min(len(text), end + margin)]


def build(source, review_limit=20):
    nodes = {}
    terms = defaultdict(lambda: defaultdict(set))
    names = {}
    report = Counter()

    def entity(book, kind, name, aliases=(), eid=None, title=""):
        name = normalize(name)
        key = (book, name)
        if kind not in TYPES or book not in BOOKS:
            raise ValueError((book, kind, name))
        if key in names:
            if nodes[names[key]]["kind"] != kind:
                raise ValueError(key)
            return names[key]
        if eid is None:
            tag = hashlib.sha256(f"{book}|{kind}|{name}".encode()).hexdigest()[:14]
            eid = f"{book}-{tag}"
        aliases = sorted({normalize(alias) for alias in aliases if alias.strip()} - {name})
        nodes[eid] = dict(id=eid, name=name, book=book, kind=kind, aliases=aliases, title=title)
        names[key] = eid
        if kind != "Chapter":
            for alias in [name, *aliases]:
                terms[book][alias].add(eid)
        return eid

    for row in csv_rows(source / "词典" / "红楼梦_人物.csv"):
        variants = [*row["别名"].split("|"), *ALIAS_ADDITIONS.get(row["正名"], ())]
        entity("HLM", row["类型"], row["正名"], variants, row["id"])
    for book, kind, items in inputs("词表.txt"):
        for item in items.split():
            name, *aliases = item.split("/")
            entity(book, kind, name, aliases)

    all_paras = {}
    chapter_paras = defaultdict(list)
    matchers = {}
    for book, (title, expected, _) in BOOKS.items():
        lexicon = terms[book]
        allowed = sorted(
            (alias for alias, ids in lexicon.items() if len(ids) == 1 and alias not in GENERIC),
            key=lambda alias: (-len(alias), alias),
        )
        person = [a for a in allowed if nodes[next(iter(lexicon[a]))]["kind"] == "Person"]
        pe = "|".join(map(re.escape, person))
        explicit = re.compile(
            f"(?=({pe})(?:的)?({'|'.join(EXPLICIT)})(?:是|乃是|叫做)?({pe})(?![氏家道曰]))"
        )
        mention = re.compile("|".join(map(re.escape, allowed)))
        matchers[book] = explicit, mention
        seen_chapters = set()
        for row in jsonl(source / "语料" / f"{title}.jsonl"):
            chapter = row["chapter"]
            if row["code"] != book or chapter in seen_chapters:
                raise ValueError(f"{title} 第{chapter}回重复或书名不符")
            seen_chapters.add(chapter)
            entity(book, "Chapter", f"第{chapter}回", eid=f"{book}-C-{chapter:03}", title=row["title"])
            all_paras[book, chapter, f"{book}-{chapter:03}-TITLE"] = row["title"]
            for para in row["paras"]:
                pid, passage = para["pid"], para["text"]
                all_paras[book, chapter, pid] = passage
                chapter_paras[book, chapter].append((pid, passage))
        if seen_chapters != set(range(1, expected + 1)):
            raise ValueError(f"{title}回次不全")

    accepted = {}
    seen_evidence = defaultdict(set)
    pending = {}

    def record(book, head, relation, tail, chapter, para, span, origin, model="", reason=""):
        relation = RELATION_ALIASES.get(relation, relation)
        if relation not in RELATIONS:
            report["关系不在白名单"] += 1
            return
        if not isinstance(head, str) or not isinstance(tail, str):
            report["实体未登记或别名歧义"] += 1
            return
        def resolve(ref):
            if ref in nodes and nodes[ref]["book"] == book:
                return ref
            candidates = terms[book].get(normalize(ref), set())
            return next(iter(candidates)) if len(candidates) == 1 else None

        a, b = resolve(head), resolve(tail)
        if not a or not b:
            report["实体未登记或别名歧义"] += 1
            return
        if a == b:
            report["别名合并后自环"] += 1
            return
        _, kind_a, kind_b, _ = RELATIONS[relation]
        if (kind_a != "*" and nodes[a]["kind"] != kind_a or
                kind_a == "*" and nodes[a]["kind"] == "Chapter" or nodes[b]["kind"] != kind_b):
            report["关系两端类型不符"] += 1
            return
        if not span or span not in all_paras.get((book, chapter, para), ""):
            report["引文未通过原段校验"] += 1
            return
        key = edge_key(a, relation, b)
        row = dict(head=key[0], rel=relation, tail=key[2], chapter=chapter, para=para,
                   span=span, source=origin, support=1)
        if reason:
            row["review_reason"] = reason
        if model:
            row["review_model"] = model
        if origin in {"legacy", "review_candidate"}:
            if key in accepted or key in pending:
                report["重复候选"] += 1
            else:
                pending[key] = row
            return
        signature = (chapter, para)
        if key in accepted:
            report["合并重复证据"] += 1
            seen_evidence[key].add(signature)
            accepted[key]["support"] = len(seen_evidence[key])
            return
        accepted[key] = row
        seen_evidence[key].add(signature)

    missing_seeds = []
    anchors = [(*row, "") for row in inputs("线索.txt")]
    for filename in ("人物关系线索.txt", "配角关系线索.txt"):
        if (ROOT / filename).is_file():
            anchors.extend((*row[:6], row[6] if len(row) == 7 else "") for row in inputs(filename))
    for book, rel, head, tail, chapter, pattern, reason in anchors:
        chapter = int(chapter)
        fragments = pattern.split("~")
        title_id = f"{book}-{chapter:03}-TITLE"
        title = all_paras.get((book, chapter, title_id), "")
        paragraphs = chapter_paras[book, chapter]
        if pattern.startswith("@"):
            fragments = [pattern[1:]]
            paragraphs = [(title_id, title)]
        evidence = next(((pid, para) for pid, para in paragraphs
                         if all(fragment in para for fragment in fragments)), None)
        if not evidence or (book, head) not in names or (book, tail) not in names:
            missing_seeds.append([book, rel, head, tail, chapter, pattern])
            continue
        pid, para = evidence
        start = min(para.index(fragment) for fragment in fragments)
        end = max(para.index(fragment) + len(fragment) for fragment in fragments)
        span = para[start:end] if pid == title_id else evidence_slice(para, start, end)
        record(book, names[book, head], rel, names[book, tail], chapter, pid, span,
               "review_candidate" if reason else "source_anchor", reason=reason)

    for (book, chapter, pid), para in all_paras.items():
        explicit, mention = matchers[book]
        chapter_id = f"{book}-C-{chapter:03}"
        for hit in mention.finditer(para):
            record(book, hit.group(), "MENTION_IN", chapter_id, chapter, pid,
                   evidence_slice(para, hit.start(), hit.end()), "dictionary")
        for hit in explicit.finditer(para):
            a, keyword, b = hit.groups()
            relation, reverse = EXPLICIT[keyword]
            if reverse:
                a, b = b, a
            record(book, a, relation, b, chapter, pid,
                   evidence_slice(para, hit.start(1), hit.end(3)), "strict_rule")

                                                                                
    for book, (title, _, _) in BOOKS.items():
        folder = source / "图谱"
        candidates = sorted(folder.glob(f"triples*_{title}.jsonl"))
        if not candidates and (folder / f"graph_{title}.jsonl").is_file():
            candidates = [folder / f"graph_{title}.jsonl"]
        for path in candidates:
            for row in jsonl(path):
                report["现成三元组输入"] += 1
                ev = row.get("evidence") or row
                record(book, row.get("head"), row.get("rel"), row.get("tail"),
                       ev.get("chapter"), ev.get("para"), ev.get("span"), "legacy")

    chapter_events = DATA / "回目事件判定.jsonl"
    if chapter_events.is_file():
        for row in jsonl(chapter_events):
            book, chapter, clause = row["book"], row["chapter"], row["clause"]
            pid = f"{book}-{chapter:03}-TITLE"
            title = all_paras.get((book, chapter, pid), "")
            if not row["people"] or clause not in title.split():
                report["回目事件未通过原文校验"] += 1
                continue
            event = entity(book, "Event", row["event"])
            for person in row["people"]:
                record(book, person, "PARTICIPATE", event, chapter, pid, clause, "llm_review",
                       row["model"], "回目明确描写该人物参与此事。")
            for place in row["places"]:
                record(book, event, "OCCUR_AT", place, chapter, pid, clause, "llm_review",
                       row["model"], "回目明确写出事件发生地点。")

    def row_id(key):
        return hashlib.sha256("|".join(key).encode()).hexdigest()[:14]

    judgments = {}
    for audit in (DATA / "大模型首轮判定.jsonl", DATA / "大模型批量判定.jsonl"):
        if not audit.is_file():
            continue
        for row in jsonl(audit):
            if (row["rel"] not in RELATIONS or row["rel"] == "MENTION_IN"
                    or row["head"] not in nodes or row["tail"] not in nodes):
                report["模型输出未通过图谱校验"] += 1
                continue
            book = nodes[row["head"]]["book"]
            key = edge_key(row["head"], row["rel"], row["tail"])
            status = row["decision"]
            report[f"模型判定_{status}"] += 1
            if status == "accept" and row.get("model") and row.get("reason"):
                record(book, *key, row["chapter"], row["para"], row["span"],
                       "llm_review", row["model"], row["reason"])
                if accepted.get(key, {}).get("source") == "llm_review":
                    judgments[key] = status
            elif status in {"reject", "uncertain"} and key not in judgments:
                judgments[key] = status
                if status == "uncertain":
                    record(book, *key, row["chapter"], row["para"], row["span"],
                           "legacy", row.get("model", ""), row.get("reason", ""))
                    if key in pending and pending[key]["source"] != "review_candidate":
                        pending[key]["review_reason"] = row.get("reason", "")

    decisions_path = DATA / "人工复核.csv"
    previous = {row["编号"]: row for row in csv_rows(decisions_path)} if decisions_path.exists() else {}
    decisions = {key: row["决定"].strip() for key, row in previous.items()}
    for key in list(accepted):
        if row_id(key) in decisions and decisions[row_id(key)] == "驳回":
            del accepted[key]
            report["人工驳回"] += 1
    for key, row in list(pending.items()):
        if decisions.get(row_id(key)) == "通过":
            accepted[key] = {**row, "source": "human"}
        elif decisions.get(row_id(key)) == "驳回":
            report["人工驳回"] += 1

    parents = defaultdict(list)
    for key, row in accepted.items():
        if row["rel"] in {"FATHER", "MOTHER"}:
            parents[row["rel"], row["tail"]].append(key)

    conflicts = set()
    for key, row in accepted.items():
        a, rel, b = key
        reverse = (b, rel, a)
        if (rel in {"FATHER", "MOTHER"} and len(parents[rel, b]) > 1 or
                rel not in REVERSIBLE_ACTIONS and not RELATIONS[rel][3] and reverse in accepted):
            conflicts.add(key)
    for key in conflicts:
        pending[key] = accepted.pop(key)
        report["关系方向或父母记录冲突"] += 1

    def review_score(row):
        span, relation = row["span"], row["rel"]
        hits = sum(any(alias in span for alias in [nodes[eid]["name"], *nodes[eid]["aliases"]]
                       if len(alias) >= 2 and alias not in GENERIC)
                   for eid in (row["head"], row["tail"]))
        clue = int(RELATIONS[relation][0] in span)
        return (-int(row["source"] != "legacy"), -hits, -clue, row["chapter"], row["head"], row["tail"], relation)

    all_reviews = []
    queue = []
    for key, row in sorted(pending.items(), key=lambda item: review_score(item[1])):
        if key in accepted or (row["source"] != "review_candidate"
                               and judgments.get(key) == "reject" and not decisions.get(row_id(key))):
            continue
        head, tail = (nodes[row[side]] for side in ("head", "tail"))
        all_reviews.append({
            "编号": row_id(key), "书名": BOOKS[head["book"]][0], "起点": head["name"],
            "关系": RELATIONS[row["rel"]][0], "终点": tail["name"], "回次": row["chapter"],
            "原文段号": row["para"], "引文": row["span"],
            "原因": ("关系存在冲突" if key in conflicts else
                     row.get("review_reason") or "需确认引文支持关系和方向"),
            "决定": decisions.get(row_id(key), ""),
        })
        if not decisions.get(row_id(key)):
            queue.append({
                "id": row_id(key), "book": head["book"], "head": head["id"],
                "head_name": head["name"], "rel": row["rel"], "tail": tail["id"],
                "tail_name": tail["name"], "chapter": row["chapter"], "para": row["para"],
                "span": row["span"], "reason": all_reviews[-1]["原因"],
            })
    queue_path = DATA / "待审队列.json"
    draft = queue_path.with_suffix(".tmp")
    draft.write_text(json.dumps(queue, ensure_ascii=False), encoding="utf-8")
    draft.replace(queue_path)
    resolved = [row for row in all_reviews if row["决定"]]
    todo = [row for row in all_reviews if not row["决定"]]
    extra_decisions = [{**previous[key], "决定": value} for key, value in decisions.items()
                       if value and all(row["编号"] != key for row in resolved)]
    report["模型确认入库"] = sum(row["source"] == "llm_review" for row in accepted.values())
    report["待核候选"] = len(todo)
    report["本轮人工待核"] = min(len(todo), review_limit)
    fields = ["编号", "书名", "起点", "关系", "终点", "回次", "原文段号", "引文", "原因", "决定"]
    write_csv(decisions_path, fields, [*resolved, *extra_decisions, *todo[:review_limit]])
    edges = sorted(accepted.values(), key=lambda row: (row["head"], row["rel"], row["tail"]))
    node_rows = sorted(nodes.values(), key=lambda row: row["id"])
    (DATA / "图谱.json").write_text(json.dumps(dict(nodes=node_rows, edges=edges),
                                             ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    by_book = {}
    for book, (title, _, _) in BOOKS.items():
        counts = Counter(n["kind"] for n in node_rows if n["book"] == book)
        rels = Counter(e["rel"] for e in edges if nodes[e["head"]]["book"] == book)
        by_book[title] = {"节点": dict(counts), "关系": dict(rels),
                         "事实关系": sum(n for rel, n in rels.items() if rel != "MENTION_IN")}
    facts = [edge for edge in edges if edge["rel"] != "MENTION_IN"]
    fact_entities = {edge[endpoint] for edge in facts for endpoint in ("head", "tail")}
    book_metrics = {}
    for book, (title, _, _) in BOOKS.items():
        book_metrics[title] = {
            "事实三元组": by_book[title]["事实关系"],
            "参与事实关系的实体": sum(nodes[eid]["book"] == book for eid in fact_entities),
        }
    metrics = {
        "去重事实三元组": len(facts),
        "参与事实关系的去重实体": len(fact_entities),
        "事实关系边": len(facts),
        "事实关系类型": len({edge["rel"] for edge in facts}),
        "以回目作原文依据的事实三元组": sum(edge["para"].endswith("-TITLE") for edge in facts),
        "章回提及边": len(edges) - len(facts),
        "各书": book_metrics,
    }
    mentions = Counter(edge["head"] for edge in edges if edge["rel"] == "MENTION_IN")
    neighbors = defaultdict(set)
    for edge in facts:
        if edge["rel"] in PERSON_RELATIONS:
            neighbors[edge["head"]].add(edge["tail"])
            neighbors[edge["tail"]].add(edge["head"])
    waiting = Counter(eid for row in queue if row["rel"] in PERSON_RELATIONS
                      for eid in (row["head"], row["tail"]))
    coverage = {}
    for book, (title, _, _) in BOOKS.items():
        people = sorted((node for node in node_rows if node["book"] == book and node["kind"] == "Person"),
                        key=lambda node: (-mentions[node["id"]], node["name"]))
        coverage[title] = [{
            "人物": node["name"], "提及回数": mentions[node["id"]],
            "直接关联人物数": len(neighbors[node["id"]]), "待审关系数": waiting[node["id"]],
        } for node in people]
    summary = {"验收统计": metrics, "四书": by_book, "人物覆盖（按提及回数排序）": coverage,
               "清洗": dict(report),
               "失配线索": missing_seeds}
    (DATA / "清洗报告.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(os.getenv("KG_SOURCE_PATH", Path(__file__).resolve().parent)))
    parser.add_argument("--review-limit", type=int, default=20)
    args = parser.parse_args()
    if args.review_limit < 0:
        parser.error("--review-limit 必须为非负数")
    print(json.dumps(build(args.source, args.review_limit), ensure_ascii=False, indent=2))

