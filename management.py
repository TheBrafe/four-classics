"""Edit the live graph and keep editorial decisions across snapshot imports."""
from datetime import datetime, timezone
import re
from uuid import uuid4

from review import LOCK, PARAMS, ReviewError, candidate_id, source_chapter
from rules import BOOKS, RELATIONS, REVERSIBLE_ACTIONS, TYPES, edge_key, normalize

NODE_LABELS = "(n:ClassicEntity|ClassicArchivedEntity {dataset:$dataset})"
EDITABLE_RELATIONS = {key: value for key, value in RELATIONS.items() if key != "MENTION_IN"}


def restore_nodes():
    for kind in TYPES:
        yield (f"""
            MATCH (m:ClassicNodeEdit {{dataset:$dataset,kind:$kind}})
            MERGE (n:ClassicEntity {{id:m.id,dataset:$dataset}})
            SET n:{kind}, n.name=m.name,n.book=m.book,n.kind=m.kind,n.aliases=m.aliases,n.title=m.title
        """, {**PARAMS, "kind": kind})


def archive_nodes():
    return ("""
        MATCH (m:ClassicNodeEdit {dataset:$dataset,archived:true})
        MATCH (n:ClassicEntity {dataset:$dataset,id:m.id})
        SET n:ClassicArchivedEntity REMOVE n:ClassicEntity
    """, PARAMS)


def clean(value, limit, required=False):
    if not isinstance(value, str) or len(value) > limit or required and not value.strip():
        raise ReviewError(f"请输入有效内容，最多 {limit} 字。")
    return value.strip()


def relation_key(data):
    if not isinstance(data, dict):
        raise ReviewError("请选择关系起点、类型和终点。")
    head, rel, tail = (data.get(key) for key in ("head", "rel", "tail"))
    if (not all(isinstance(value, str) for value in (head, rel, tail))
            or rel not in EDITABLE_RELATIONS or head == tail
            or not all(re.fullmatch(r"[a-zA-Z0-9-]{1,40}", value) for value in (head, tail))):
        raise ReviewError("请选择两个不同的节点和有效的关系类型。")
    return edge_key(head, rel, tail)


class Management:
    def __init__(self, graph, source):
        self.graph = graph
        self.source = source
        self.graph.query("""CREATE CONSTRAINT classics_node_edit IF NOT EXISTS
                            FOR (n:ClassicNodeEdit) REQUIRE (n.dataset,n.id) IS UNIQUE""")

    def data(self, book, relationships):
        if book not in BOOKS:
            raise ReviewError("请选择作品。")
        nodes = self.graph.query(f"""
            MATCH {NODE_LABELS} WHERE n.book=$book
            OPTIONAL MATCH (n)-[r]-(b:ClassicEntity {{dataset:$dataset}})
            WHERE type(r)<>'MENTION_IN'
            WITH n, count(r) AS facts
            RETURN n {{.id,.name,.book,.kind,.aliases,.title, archived:n:ClassicArchivedEntity,
                       facts:facts}} AS node ORDER BY n.name,n.id
        """, book=book)
        edges = []
        if relationships:
            edges = self.graph.query("""
                MATCH (a:ClassicEntity {dataset:$dataset,book:$book})-[r]->(b:ClassicEntity {dataset:$dataset,book:$book})
                WHERE type(r)<>'MENTION_IN'
                RETURN a.id AS head,type(r) AS rel,b.id AS tail,r.chapter AS chapter,
                       r.para AS para,r.span AS span,r.source AS source,false AS withdrawn
                UNION ALL
                MATCH (v:ClassicReview {dataset:$dataset,book:$book,status:'rejected'})
                MATCH (:ClassicEntity {dataset:$dataset,id:v.head}),(:ClassicEntity {dataset:$dataset,id:v.tail})
                RETURN v.head AS head,v.rel AS rel,v.tail AS tail,v.chapter AS chapter,
                       v.para AS para,v.span AS span,'human' AS source,true AS withdrawn
            """, book=book)
        return {"nodes": [row["node"] for row in nodes], "edges": edges,
                "types": TYPES, "relations": EDITABLE_RELATIONS}

    def save_node(self, data):
        eid = clean(data.get("id", ""), 40)
        book, kind = data.get("book"), data.get("kind")
        name = normalize(clean(data.get("name"), 70, required=True))
        title = clean(data.get("title", ""), 200)
        raw_aliases = data.get("aliases", [])
        if (not isinstance(book, str) or book not in BOOKS or not isinstance(kind, str)
                or kind not in TYPES or not isinstance(raw_aliases, list) or len(raw_aliases) > 30):
            raise ReviewError("请核对作品、节点类型及别名。")
        if kind == "Chapter" and not eid:
            raise ReviewError("章回节点来自原文目录。")
        aliases = sorted({normalize(clean(alias, 40, required=True)) for alias in raw_aliases} - {name})
        props = {"id": eid or f"{book}-M-{uuid4().hex[:20]}", "book": book, "kind": kind,
                 "name": name, "aliases": aliases, "title": title}
        matched_node = "MATCH " + NODE_LABELS + " WHERE n.id=$props.id AND n.book=$props.book AND n.kind=$props.kind"
        create_node = f"CREATE (n:ClassicEntity:{kind} {{id:$props.id,dataset:$dataset}})"
        operation = matched_node if eid else create_node
        result = self.graph.run((LOCK, PARAMS), (f"""
            OPTIONAL MATCH {NODE_LABELS} WHERE n.book=$props.book AND n.name=$props.name AND n.id<>$props.id
            WITH count(n) AS duplicates WHERE duplicates=0
            CALL () {{
                {operation}
                RETURN n
            }}
            MERGE (m:ClassicNodeEdit {{id:n.id,dataset:$dataset}})
            SET n += $props, m += $props, m.archived=n:ClassicArchivedEntity
            WITH n
            OPTIONAL MATCH (v:ClassicReview {{dataset:$dataset}}) WHERE v.head=n.id OR v.tail=n.id
            SET v.head_name=CASE WHEN v.head=n.id THEN n.name ELSE v.head_name END,
                v.tail_name=CASE WHEN v.tail=n.id THEN n.name ELSE v.tail_name END
            RETURN DISTINCT n.id AS id
        """, {**PARAMS, "props": props}))[1]
        if not result:
            raise ReviewError("该作品已有同名节点，或所选节点的作品、类型已变化。", 409)
        return result[0]

    def set_archived(self, eid, archived):
        eid = clean(eid, 40, required=True)
        if not isinstance(archived, bool):
            raise ReviewError("请选择归档或恢复。")
        before, after = ("ClassicEntity", "ClassicArchivedEntity") if archived else ("ClassicArchivedEntity", "ClassicEntity")
        result = self.graph.run((LOCK, PARAMS), (f"""
            MATCH (n:{before} {{dataset:$dataset,id:$id}}) WHERE n.kind<>'Chapter'
            MERGE (m:ClassicNodeEdit {{dataset:$dataset,id:n.id}})
            SET m.name=n.name,m.book=n.book,m.kind=n.kind,m.aliases=n.aliases,m.title=n.title,m.archived=$archived
            SET n:{after} REMOVE n:{before}
            RETURN n.id AS id
        """, {**PARAMS, "id": eid, "archived": archived}))[1]
        if not result:
            raise ReviewError("节点已归档、恢复或属于原文目录。", 409)
        return result[0]

    def evidence(self, book, data):
        chapter = data.get("chapter")
        if type(chapter) is not int or not 1 <= chapter <= BOOKS[book][1]:
            raise ReviewError("请输入有效回次。")
        quote = clean(data.get("span"), 3000, required=True)
        para = clean(data.get("para", ""), 40)
        row = source_chapter(self.source, book, chapter)
        if not row:
            raise ReviewError("找不到这一回原文。", 404)
        paragraphs = [(f"{book}-{chapter:03}-TITLE", row["title"])]
        paragraphs.extend((p["pid"], p["text"]) for p in row["paras"])
        matches = [pid for pid, text in paragraphs if (not para or pid == para) and quote in text]
        if len(matches) != 1:
            raise ReviewError("引文必须逐字匹配原文。若同回有多处匹配，请补填原文段号。")
        return {"chapter": chapter, "para": matches[0], "span": quote}

    def save_edge(self, data):
        head, rel, tail = key = relation_key(data)
        book = data.get("book")
        if not isinstance(book, str) or book not in BOOKS:
            raise ReviewError("请选择作品。")
        evidence = self.evidence(book, data)
        _, start_kind, end_kind, symmetric = RELATIONS[rel]
        original = relation_key(data["original"]) if data.get("original") is not None else None
        replacing = original is not None and original != key
        prior = original if replacing else ("", "", "")
        checks = ""
        if rel in {"FATHER", "MOTHER"}:
            checks += f"""
                AND NOT EXISTS {{ MATCH (p:ClassicEntity|ClassicArchivedEntity {{dataset:$dataset}})-[c:{rel}]->(b)
                                 WHERE p<>a AND (old IS NULL OR c<>old) }}
            """
        if not symmetric and rel not in REVERSIBLE_ACTIONS:
            checks += f" AND NOT EXISTS {{ MATCH (b)-[c:{rel}]->(a) WHERE old IS NULL OR c<>old }}"
        now = datetime.now(timezone.utc).isoformat()
        rows = self.graph.run((LOCK, PARAMS), (f"""
            MATCH (a:ClassicEntity:{start_kind} {{dataset:$dataset,id:$head,book:$book}})
            MATCH (b:ClassicEntity:{end_kind} {{dataset:$dataset,id:$tail,book:$book}})
            OPTIONAL MATCH (c:ClassicEntity {{dataset:$dataset,id:$old_head,book:$book}})
                           -[old]->(d:ClassicEntity {{dataset:$dataset,id:$old_tail,book:$book}})
            WHERE type(old)=$old_rel
            WITH a,b,c,d,old
            WHERE (NOT $replacing OR old IS NOT NULL)
              AND (NOT $edit_in_place OR EXISTS {{ MATCH (a)-[:{rel}]->(b) }})
              AND ($edit_in_place OR NOT EXISTS {{ MATCH (a)-[:{rel}]->(b) }}) {checks}
            FOREACH (_ IN CASE WHEN old IS NULL THEN [] ELSE [1] END |
                MERGE (removed:ClassicReview {{dataset:$dataset,id:$old_id}})
                SET removed += {{book:$book,head:c.id,head_name:c.name,tail:d.id,tail_name:d.name,
                    rel:$old_rel,chapter:old.chapter,para:old.para,span:old.span,status:'rejected',
                    reason:'关系管理中已更正',decided_at:$now}}
                REMOVE removed.needs_review
                DELETE old
            )
            MERGE (v:ClassicReview {{dataset:$dataset,id:$id}})
            SET v += $evidence, v.status='approved', v.book=$book, v.head=a.id,v.head_name=a.name,
                v.tail=b.id,v.tail_name=b.name,v.rel=$rel,v.reason='关系管理中已确认',v.decided_at=$now
            REMOVE v.needs_review
            MERGE (a)-[r:{rel}]->(b)
            SET r += $evidence, r.source='human',r.support=coalesce(r.support,1),
                r.review_model=null,r.review_reason=null
            RETURN v.id AS id
        """, {**PARAMS, **dict(zip(("old_head", "old_rel", "old_tail"), prior)),
               "old_id": candidate_id(prior), "id": candidate_id(key), "book": book,
               "head": head, "tail": tail, "rel": rel, "replacing": replacing, "edit_in_place": original == key,
               "evidence": evidence, "now": now}))[1]
        if not rows:
            raise ReviewError("关系已存在、端点类型不符，或与方向或父母记录冲突。", 409)
        return rows[0]

    def withdraw_edge(self, data):
        head, rel, tail = key = relation_key(data)
        rows = self.graph.run((LOCK, PARAMS), (f"""
            MATCH (a:ClassicEntity {{dataset:$dataset,id:$head}})-[r:{rel}]->(b:ClassicEntity {{dataset:$dataset,id:$tail}})
            MERGE (v:ClassicReview {{dataset:$dataset,id:$id}})
            SET v += {{book:a.book,head:a.id,head_name:a.name,tail:b.id,tail_name:b.name,rel:$rel,
                chapter:r.chapter,para:r.para,span:r.span,status:'rejected',
                reason:'关系管理中已撤下',decided_at:$now}}
            REMOVE v.needs_review
            DELETE r
            RETURN v.id AS id
        """, {**PARAMS, "head": head, "tail": tail, "rel": rel, "id": candidate_id(key),
               "now": datetime.now(timezone.utc).isoformat()}))[1]
        if not rows:
            raise ReviewError("这条关系已撤下或已变化。", 409)
        return rows[0]
