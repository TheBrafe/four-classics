"""
把图谱灌进本地 Neo4j（HTTP 接口，不需要 neo4j 驱动）
=====================================================
环境没有 neo4j 的 Python 驱动，所以走 HTTP 事务接口 /db/neo4j/tx/commit，
效果等价，且少一个依赖。

关系类型的动态建边：Cypher 不允许把关系类型当参数传，因此按 rel 分组，
每类拼一条 UNWIND 语句批量建边。251 条边一次几十毫秒。

用法：
    python import_to_neo4j.py --book 红楼梦 --port 7475
"""
import argparse
import csv
import json
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def call(port: int, statements: list[dict], database="neo4j"):
    body = json.dumps({"statements": statements}).encode()
    req = urllib.request.Request(
        f"http://localhost:{port}/db/{database}/tx/commit",
        data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        d = json.loads(r.read())
    if d.get("errors"):
        raise RuntimeError(d["errors"])
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", default="红楼梦")
    ap.add_argument("--port", type=int, default=7475)
    a = ap.parse_args()

    nodes = list(csv.DictReader(open(ROOT / "导入" / f"nodes_{a.book}.csv", encoding="utf-8-sig")))
    rels = [json.loads(l) for l in open(ROOT / "图谱" / f"graph_{a.book}.jsonl", encoding="utf-8") if l.strip()]

    print(f"节点 {len(nodes)} | 关系 {len(rels)}")

              
    call(a.port, [{"statement": s} for s in [
        "CREATE CONSTRAINT ent_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.id IS UNIQUE",
        "CREATE INDEX ent_name IF NOT EXISTS FOR (n:Entity) ON (n.name)",
        "CREATE INDEX ent_type IF NOT EXISTS FOR (n:Entity) ON (n.type)",
    ]])
    print("约束已建立")

           
    call(a.port, [{
        "statement": """
        UNWIND $rows AS row
        MERGE (n:Entity {id: row.id})
        SET n.name = row.name, n.type = row.type, n.book = row.book, n.desc = row.desc
        """,
        "parameters": {"rows": nodes}}])
    print(f"节点已写入 {len(nodes)}")

                  
    by_rel = defaultdict(list)
    for r in rels:
        by_rel[r["rel"]].append({
            "h": r["head"], "t": r["tail"],
            "chapter": r["chapter"], "para": r.get("para", ""),
            "span": r["span"], "conf": r["confidence"], "src": r["source"],
        })

    stmts = []
    for rel, rows in by_rel.items():
        stmts.append({
            "statement": f"""
            UNWIND $rows AS row
            MATCH (h:Entity {{id: row.h}}), (t:Entity {{id: row.t}})
            MERGE (h)-[r:`{rel}`]->(t)
            SET r.chapter = row.chapter, r.para = row.para,
                r.span = row.span, r.confidence = row.conf,
                r.source = row.src
            """,
            "parameters": {"rows": rows}})
    call(a.port, stmts)
    print(f"边已写入 {len(rels)}，共 {len(by_rel)} 种关系类型")

           
    d = call(a.port, [
        {"statement": "MATCH (n:Entity) RETURN count(n) AS c"},
        {"statement": "MATCH ()-[r]->() RETURN count(r) AS c"},
        {"statement": "MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c ORDER BY c DESC"},
    ])
    n = d["results"][0]["data"][0]["row"][0]
    e = d["results"][1]["data"][0]["row"][0]
    print(f"\n校验：节点 {n} / 关系 {e}")
    for row in d["results"][2]["data"]:
        print(f"   {row['row'][0]:<18}{row['row'][1]}")


if __name__ == "__main__":
    main()
