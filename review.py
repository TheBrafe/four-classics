"""Serve the review queue and apply human decisions to the live graph."""
import hashlib
import json
import os
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from rules import BOOKS, RELATIONS, REVERSIBLE_ACTIONS, edge_key
from storage import DATASET, ROOT
from ai_audit import eligible, stamp

def ai_report():
    try:
        data = json.loads((ROOT / "数据" / "AI复核.json").read_text(encoding="utf8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}

QUEUE = ROOT / "数据" / "待审队列.json"
DEFAULT_SOURCE = Path(os.getenv("KG_SOURCE_PATH", Path(__file__).resolve().parent))
LOCK = """MERGE (l:ClassicReviewLock {dataset:$dataset})
          SET l.revision=coalesce(l.revision,0)+1"""
PARAMS = {"dataset": DATASET}


class ReviewError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def candidate_id(key):
    return hashlib.sha256("|".join(key).encode()).hexdigest()[:14]


@lru_cache(maxsize=128)
def source_chapter(source, book, chapter):
    with (source / "语料" / f"{BOOKS[book][0]}.jsonl").open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                row = json.loads(line)
                if row["chapter"] == chapter:
                    return row
    return None


def context(candidate, source):
    try:
        chapter = source_chapter(source, candidate["book"], candidate["chapter"])
    except FileNotFoundError:
        return None
    if not chapter:
        return None
    if candidate["para"].endswith("-TITLE"):
        return {"before": "", "text": chapter["title"], "after": "", "title": chapter["title"]}
    paragraphs = chapter["paras"]
    for index, paragraph in enumerate(paragraphs):
        if paragraph["pid"] == candidate["para"]:
            return {"before": paragraphs[index - 1]["text"] if index else "",
                    "text": paragraph["text"],
                    "after": paragraphs[index + 1]["text"] if index + 1 < len(paragraphs) else "",
                    "title": chapter["title"]}
    return None


def published_review_statements():
    removals = ("""
        MATCH (v:ClassicReview {dataset:$dataset,status:'rejected'})
        MATCH (:ClassicEntity {dataset:$dataset,id:v.head})-[r]->(:ClassicEntity {dataset:$dataset,id:v.tail})
        WHERE type(r)=v.rel
        DELETE r
    """, PARAMS)
    yield removals
    for rel in RELATIONS:
        if rel == "MENTION_IN":
            continue
                                                                              
        suppress = ""
        if rel in {"FATHER", "MOTHER"}:
            suppress += f"""OPTIONAL MATCH (other:ClassicEntity {{dataset:$dataset}})-[conflict:{rel}]->(b)
                           WHERE other<>a
                           DELETE conflict
                           WITH DISTINCT v,a,b
                        """
        if not RELATIONS[rel][3] and rel not in REVERSIBLE_ACTIONS:
            suppress += f"""OPTIONAL MATCH (b)-[reverse:{rel}]->(a)
                           DELETE reverse
                           WITH DISTINCT v,a,b
                        """
        yield (f"""
            MATCH (v:ClassicReview {{dataset:$dataset,status:'approved',rel:$rel}})
            MATCH (a:ClassicEntity {{dataset:$dataset,id:v.head,book:v.book}})
            MATCH (b:ClassicEntity {{dataset:$dataset,id:v.tail,book:v.book}})
            {suppress}
            MERGE (a)-[r:{rel}]->(b)
            SET r.chapter=v.chapter,r.para=v.para,r.span=v.span,r.source='human',
                r.support=coalesce(r.support,1),r.review_model=null,r.review_reason=null
        """, {**PARAMS, "rel": rel})


class Review:
    def __init__(self, graph, source=DEFAULT_SOURCE):
        self.graph = graph
        self.source = source
        self.graph.query("""CREATE CONSTRAINT classics_review IF NOT EXISTS
                            FOR (v:ClassicReview) REQUIRE (v.dataset,v.id) IS UNIQUE""")
        self.graph.query("""CREATE CONSTRAINT classics_review_lock IF NOT EXISTS
                            FOR (l:ClassicReviewLock) REQUIRE l.dataset IS UNIQUE""")

    def queue(self, *, key=None, summary=False):
        candidates = json.loads(QUEUE.read_text(encoding="utf-8")) if QUEUE.exists() else []
        queue = {item["id"]: {**item, "status": "pending"} for item in candidates
                 if key is None or item["id"] == key}
        match = "MATCH (v:ClassicReview {dataset:$dataset}) "
        if key is not None:
            match += "WHERE v.id=$key "
        fields = ("v{.id,.head,.tail,.head_name,.tail_name,.book,.status,.needs_review,"
                  ".origin,.scope,.rel,.extract_run,.reason}" if summary else "properties(v)")
        report = ai_report()
        if summary and report:
            fields = "CASE WHEN v.id IN $sample THEN properties(v) ELSE "+fields+" END"
        rows = self.graph.query(match+"RETURN "+fields+" AS item", key=key, sample=list(report))
        for row in rows:
            item = row["item"]
            queue[item["id"]] = {**queue.get(item["id"], {}), **item}
            if item.get("needs_review"):
                queue[item["id"]]["status"] = "pending"
        people = {row["id"]: row["name"] for row in self.graph.query(
            "MATCH (n:ClassicEntity {dataset:$dataset}) RETURN n.id AS id,n.name AS name")}
        for item in queue.values():
            item["head_name"] = people.get(item["head"], item["head_name"])
            item["tail_name"] = people.get(item["tail"], item["tail_name"])
            relation = RELATIONS[item["rel"]]
            item.update(book_title=BOOKS[item["book"]][0], label=relation[0], symmetric=relation[3])
            result = report.get(item["id"])
            if result and eligible(item) and result.get("stamp") == stamp(item):
                item["ai_suggestion"] = result["suggestion"]
                if not summary:
                    item["ai_rounds"] = result["rounds"]
                    item["ai_flag"] = result.get("flag","")
            if summary:
                if item.get("extract_run"):
                    item["phase"] = "check" if "DeepSeek 二次查漏" in item.get("reason","") else "read"
                for field in ("span","evidence","note","reason"):
                    item.pop(field,None)
        return [item for item in queue.values() if item["status"] != "pending"
                or item["head"] in people and item["tail"] in people]

    def detail(self, key):
        candidate = next(iter(self.queue(key=key)), None)
        if candidate is None:
            raise ReviewError("这条候选关系已移出队列。", 404)
        data = {**candidate, "context": context(candidate, self.source)}
        if candidate.get("origin") == "patrol":
            data["references"] = []
            for ref in json.loads(candidate["evidence"]):
                passage = context({**ref,"book":candidate["book"]}, self.source)
                data["references"].append({**ref,"context":passage})
        return data

    def flag(self, payload):
        head, relation, tail = [payload.get(field) for field in ("head", "rel", "tail")]
        if (not all(isinstance(value, str) and len(value) <= 64 for value in (head, relation, tail))
                or relation not in RELATIONS or relation == "MENTION_IN" or head == tail):
            raise ReviewError("请选择一条事实关系。")
        head, relation, tail = edge_key(head, relation, tail)
        key = candidate_id((head, relation, tail))
        with_lock = self.graph.run((LOCK, PARAMS), ("""
            MATCH (a:ClassicEntity {dataset:$dataset,id:$head})-[r]->(b:ClassicEntity {dataset:$dataset,id:$tail})
            WHERE type(r)=$rel AND a.book=b.book
            MERGE (v:ClassicReview {dataset:$dataset,id:$id})
            ON CREATE SET v += {head:a.id,head_name:a.name,tail:b.id,tail_name:b.name,book:a.book,
                rel:type(r),chapter:r.chapter,para:r.para,span:r.span,reason:'图谱中标记为存疑',
                status:'pending'}
            WITH a,b,r,v
            WHERE v.status IN ['pending','approved']
            SET v.needs_review=true, v.chapter=r.chapter,v.para=r.para,v.span=r.span,
                v.reason='图谱中标记为存疑'
            RETURN v.id AS id,'pending' AS status
        """, {**PARAMS, "head": head, "tail": tail, "rel": relation, "id": key}))[1]
        if not with_lock:
            raise ReviewError("这条关系已无法从图谱读取。", 404)
        return with_lock[0]

    def decide(self, key, status, note, account=None):
        if status not in ("approved", "rejected") or not isinstance(note, str) or len(note) > 500:
            raise ReviewError("请选择通过或驳回，备注最多 500 字。")
        item = self.detail(key)
        if item["status"] == status:
            return {"id": key, "status": status}
        if item["status"] != "pending":
            raise ReviewError("这条关系已审查。", 409)
        passage = item["context"]
        if status == "approved" and (not passage or not item["span"] or item["span"] not in passage["text"]):
            raise ReviewError("引文与原文段落无法对应。", 409)

        rel = item["rel"]
        if status == "approved":
            for ref in item.get("references",[]):
                if not ref["context"] or ref["span"] not in ref["context"]["text"]:
                    raise ReviewError("补充证据已变化，请核对原文。",409)
        _, head_kind, tail_kind, symmetric = RELATIONS[rel]
        props = {field: item[field] for field in ("book", "head", "head_name", "tail", "tail_name",
                 "rel", "chapter", "para", "span", "reason")}
        props.update(status=status, note=note.strip(), decided_at=datetime.now(timezone.utc).isoformat())
        constraint = ""
        if item.get("origin") == "patrol" and not item.get("needs_review"):
            constraint += f" AND NOT EXISTS {{ MATCH (a)-[:{rel}]->(b) }}"
        if status == "approved":
            if rel in {"FATHER", "MOTHER"}:
                constraint += f" AND NOT EXISTS {{ MATCH (other:ClassicEntity {{dataset:$dataset}})-[:{rel}]->(b) WHERE other<>a }}"
            if not symmetric and rel not in REVERSIBLE_ACTIONS:
                constraint += f" AND NOT EXISTS {{ MATCH (b)-[:{rel}]->(a) }}"
            action = f"""MERGE (a)-[r:{rel}]->(b)
                         SET r.chapter=v.chapter,r.para=v.para,r.span=v.span,r.source='human',
                             r.support=coalesce(r.support,1),r.review_model=null,r.review_reason=null"""
        else:
            action = f"OPTIONAL MATCH (a)-[r:{rel}]->(b) DELETE r"
        result = self.graph.run((LOCK, PARAMS), (f"""
            MATCH (a:ClassicEntity:{head_kind} {{dataset:$dataset,id:$head,book:$book}})
            MATCH (b:ClassicEntity:{tail_kind} {{dataset:$dataset,id:$tail,book:$book}})
            OPTIONAL MATCH (old:ClassicReview {{dataset:$dataset,id:$id}})
            WITH a,b,old
            WHERE (old IS NULL OR old.status='pending' OR old.needs_review){constraint}
            MERGE (v:ClassicReview {{dataset:$dataset,id:$id}})
            SET v += $props
            REMOVE v.needs_review
            WITH a,b,v
            {action}
            WITH DISTINCT v
            FOREACH (_ IN CASE WHEN $account_id IS NULL THEN [] ELSE [1] END |
                MERGE (credit:ClassicReviewCredit {{
                    dataset:$dataset,account_id:$account_id,review_id:$id
                }})
                SET credit.status=v.status,credit.decided_at=v.decided_at
            )
            RETURN DISTINCT v.id AS id,v.status AS status
        """, {**PARAMS, "head": item["head"], "tail": item["tail"], "book": item["book"],
               "id": key, "props": props, "account_id": account["account_id"] if account else None}))[1]
        if not result:
            if self.detail(key)["status"] == status:
                return {"id": key, "status": status}
            raise ReviewError("关系已被处理，或与现有关系的方向、父母记录冲突。请核对现有关系后重试。", 409)
        return result[0]

