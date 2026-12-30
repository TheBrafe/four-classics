"""Neo4j HTTP client and atomic graph import."""
import argparse
from base64 import b64encode
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DEFAULT_URL = os.environ.get("KG_NEO4J_URL", "http://127.0.0.1:7476")
DATASET = "four-classics-v1"


class Graph:
    def __init__(self, url=DEFAULT_URL, *, timeout=25):
        self.url = url.rstrip("/") + "/db/neo4j/tx/commit"
        self.timeout = timeout
        self.headers = {"Content-Type": "application/json"}
        password = os.environ.get("KG_NEO4J_PASSWORD")
        if password:
            username = os.environ.get("KG_NEO4J_USERNAME", "neo4j")
            token = b64encode(f"{username}:{password}".encode()).decode("ascii")
            self.headers["Authorization"] = f"Basic {token}"

    def run(self, *statements):
        body = {"statements": [
            {"statement": statement, "parameters": params}
            for statement, params in statements
        ]}
        req = Request(self.url, json.dumps(body).encode(), self.headers)
        with urlopen(req, timeout=self.timeout) as response:
            payload = json.load(response)
        if payload["errors"]:
            raise RuntimeError(payload["errors"][0]["message"])
        return [
            [dict(zip(result["columns"], entry["row"])) for entry in result["data"]]
            for result in payload["results"]
        ]

    def query(self, statement, **params):
        return self.run((statement, {"dataset": DATASET, **params}))[0]

    def install(self, dataset):
        self.query("""CREATE CONSTRAINT classics_entity IF NOT EXISTS
                      FOR (n:ClassicEntity) REQUIRE n.id IS UNIQUE""")
        parameters = {"dataset": DATASET}
                                                                                 
        from review import LOCK, published_review_statements
        from management import archive_nodes, restore_nodes
        parts = [(LOCK, parameters),
                 ("MATCH (n:ClassicEntity|ClassicArchivedEntity {dataset:$dataset}) DETACH DELETE n", parameters)]
        nodes_by_type = {}
        for row in dataset["nodes"]:
            nodes_by_type.setdefault(row["kind"], []).append(row)
        from rules import TYPES, RELATIONS
        for kind, rows in nodes_by_type.items():
            if kind not in TYPES:
                raise ValueError(kind)
            parts.append((f"""UNWIND $rows AS row
                CREATE (n:ClassicEntity:{kind} {{id:row.id, dataset:$dataset}})
                SET n += row""", {**parameters, "rows": rows}))
        by_relation = {}
        for row in dataset["edges"]:
            by_relation.setdefault(row["rel"], []).append(row)
        for relation, rows in by_relation.items():
            if relation not in RELATIONS:
                raise ValueError(relation)
            parts.append((f"""UNWIND $rows AS row
                MATCH (a:ClassicEntity {{id:row.head,dataset:$dataset}})
                MATCH (b:ClassicEntity {{id:row.tail,dataset:$dataset}})
                CREATE (a)-[r:{relation}]->(b)
                SET r.chapter=row.chapter, r.para=row.para, r.span=row.span,
                    r.source=row.source, r.support=row.support,
                    r.review_model=row.review_model, r.review_reason=row.review_reason""", {**parameters, "rows": rows}))
        self.run(*parts, *restore_nodes(), *published_review_statements(), archive_nodes())

    def counts(self):
        return self.query("""
            MATCH (n:ClassicEntity {dataset:$dataset})
            OPTIONAL MATCH (n)-[r]->(:ClassicEntity {dataset:$dataset})
            RETURN n.book AS book, count(DISTINCT n) AS nodes, count(r) AS edges,
            count(CASE WHEN type(r) <> 'MENTION_IN' THEN 1 END) AS facts
            ORDER BY book
        """)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="导入已清洗的四大名著图谱")
    parser.add_argument("--neo4j", default=DEFAULT_URL)
    parser.add_argument("--timeout", type=int, default=180, help="导入时每个请求等待的秒数")
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("--timeout 必须大于 0")
    try:
        Graph(args.neo4j, timeout=10).query("RETURN 1 AS ready")
    except TimeoutError:
        raise SystemExit("连接 Neo4j 的 HTTP 接口超时。请检查数据库容器的日志。")
    graph = Graph(args.neo4j, timeout=args.timeout)
    print(f"Neo4j 已连接，正在导入图谱（最长等待 {args.timeout} 秒）。", flush=True)
    try:
        graph.install(json.loads((ROOT / "数据" / "图谱.json").read_text(encoding="utf-8")))
    except TimeoutError:
        raise SystemExit("图谱导入等待超时。请检查数据库容器的日志和内存。")
    print("图谱已导入。", flush=True)
    print(json.dumps(graph.counts(), ensure_ascii=False, indent=2))
