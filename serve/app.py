"""
知识图谱查询服务（纯标准库）
=============================
不装 FastAPI，用 http.server；不装 neo4j 驱动，走 HTTP 事务接口。
目的：这台机器上一条命令就能起，不折腾环境。

接口：
    GET /                       可视化页面
    GET /api/search?q=宝玉       人物搜索（名字模糊匹配，按连接数排序）
    GET /api/graph?id=..&depth=1 以某人为中心的子图
    GET /api/person?id=..        人物详情（分组关系 + 原文证据）
    GET /api/path?a=..&b=..      两人最短关系路径
    GET /api/stats               图谱规模

启动：python app.py --port 8000 --neo4j 7475
"""
import argparse
import json
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

NEO4J = 7475
HERE = Path(__file__).resolve().parent

REL_CN = {
    "FATHER": "父亲", "MOTHER": "母亲", "SPOUSE": "夫妻", "CONCUBINE": "妾室",
    "SIBLING": "兄弟姐妹", "GRANDPARENT": "祖孙", "UNCLE": "叔侄", "IN_LAW": "姻亲",
    "CLAN": "同族", "MASTER_SERVANT": "主仆", "MASTER_DISCIPLE": "师徒",
    "SWORN_BROTHER": "结义", "SUBORDINATE": "部属", "RULER_SUBJECT": "君臣",
    "ALLY": "盟友", "ENEMY": "敌对", "PARTICIPATE": "参与", "INITIATE": "发起",
    "OCCUR_AT": "发生于", "CAUSE": "导致", "DIE_AT": "阵亡于", "RESIDE": "居于",
    "LOCATED_IN": "位于", "BELONG_TO": "归属", "HOLD": "持有", "USE": "使用",
    "GIVE": "赠予", "ALIAS_OF": "别名", "APPEAR_IN": "出场于", "MENTION_IN": "提及于",
    "VERSE_IN": "题咏于", "SERVE_AS": "任/封", "NICKNAME": "绰号",
}


def q(cypher: str, params: dict | None = None) -> list[dict]:
    """执行一条 Cypher，返回 [{列名: 值}]。"""
    body = json.dumps({"statements": [{"statement": cypher, "parameters": params or {}}]}).encode()
    req = urllib.request.Request(f"http://localhost:{NEO4J}/db/neo4j/tx/commit",
                                 data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read())
    if d.get("errors"):
        raise RuntimeError(d["errors"][0].get("message", "cypher error"))
    cols = d["results"][0]["columns"]
    return [dict(zip(cols, row["row"])) for row in d["results"][0]["data"]]


def api_search(kw: str) -> list[dict]:
    if not kw.strip():
        return q("""
        MATCH (n:Entity)
        RETURN n.id AS id, n.name AS name, n.type AS type,
               COUNT { (n)--() } AS degree
        ORDER BY degree DESC LIMIT 12
        """)
    return q("""
    MATCH (n:Entity)
    WHERE n.name CONTAINS $kw
    RETURN n.id AS id, n.name AS name, n.type AS type,
           COUNT { (n)--() } AS degree
    ORDER BY degree DESC LIMIT 20
    """, {"kw": kw.strip()})


def api_person(eid: str) -> dict:
    base = q("MATCH (n:Entity {id:$id}) RETURN n.id AS id, n.name AS name, n.desc AS desc",
             {"id": eid})
    if not base:
        return {}
    rows = q("""
    MATCH (n:Entity {id:$id})-[r]-(m:Entity)
    RETURN type(r) AS rel, m.id AS oid, m.name AS oname,
           r.span AS span, r.chapter AS chapter, r.confidence AS conf,
           startNode(r).id = $id AS outgoing
    ORDER BY rel, m.name
    """, {"id": eid})
    groups = {}
    for r in rows:
        r["rel_cn"] = REL_CN.get(r["rel"], r["rel"])
        groups.setdefault(r["rel_cn"], []).append(r)
    return {**base[0], "groups": groups, "degree": len(rows)}


def api_graph(eid: str, depth: int = 1) -> dict:
    center = q("MATCH (n:Entity {id:$id}) RETURN n.id AS id, n.name AS name, n.type AS type",
               {"id": eid})
    if not center:
        return {"nodes": [], "links": []}
    depth = max(1, min(depth, 2))
    rows = q(f"""
    MATCH p=(c:Entity {{id:$id}})-[*1..{depth}]-(m:Entity)
    RETURN [x IN nodes(p) | x.id] AS ids,
           [x IN nodes(p) | x.name] AS names,
           [x IN nodes(p) | x.type] AS types,
           [r IN relationships(p) | type(r)] AS rels,
           [r IN relationships(p) | r.chapter] AS chaps
    LIMIT 300
    """, {"id": eid})
    nodes, links, seen = {}, [], set()
    for r in rows:
        for i, nid in enumerate(r["ids"]):
            nodes[nid] = {"id": nid, "name": r["names"][i], "type": r["types"][i]}
        for i, rel in enumerate(r["rels"]):
            a, b = r["ids"][i], r["ids"][i + 1]
            k = (rel, min(a, b), max(a, b))
            if k in seen:
                continue
            seen.add(k)
            links.append({"source": a, "target": b, "rel": rel,
                          "rel_cn": REL_CN.get(rel, rel), "chapter": r["chaps"][i]})
    deg = {}
    for l in links:
        deg[l["source"]] = deg.get(l["source"], 0) + 1
        deg[l["target"]] = deg.get(l["target"], 0) + 1
    out = [dict(v, degree=deg.get(k, 0)) for k, v in nodes.items()]
    return {"center": eid, "nodes": out, "links": links}


def api_path(a: str, b: str) -> dict:
    rows = q("""
    MATCH (x:Entity {id:$a}), (y:Entity {id:$b})
    MATCH p = shortestPath((x)-[*..6]-(y))
    WHERE none(r IN relationships(p) WHERE type(r) IN ['ALIAS_OF','MENTION_IN','APPEAR_IN'])
    RETURN [n IN nodes(p) | n.name] AS names,
           [n IN nodes(p) | n.id] AS ids,
           [r IN relationships(p) | type(r)] AS rels,
           length(p) AS hops
    """, {"a": a, "b": b})
    if not rows:
        return {"found": False}
    r = rows[0]
    return {"found": True, "hops": r["hops"], "names": r["names"], "ids": r["ids"],
            "rels": [REL_CN.get(x, x) for x in r["rels"]]}


def api_stats() -> dict:
    n = q("MATCH (n:Entity) RETURN count(n) AS c")[0]["c"]
    e = q("MATCH ()-[r]->() RETURN count(r) AS c")[0]["c"]
    t = q("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c ORDER BY c DESC LIMIT 8")
    return {"nodes": n, "rels": e, "top_rels": t}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        p = parse_qs(u.query)
        one = lambda k, d="": (p.get(k) or [d])[0]
        try:
            if u.path in ("/", "/index.html"):
                html = (HERE / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
            elif u.path == "/api/search":
                self._json(api_search(one("q")))
            elif u.path == "/api/person":
                self._json(api_person(one("id")))
            elif u.path == "/api/graph":
                self._json(api_graph(one("id"), int(one("depth", "1"))))
            elif u.path == "/api/path":
                self._json(api_path(one("a"), one("b")))
            elif u.path == "/api/stats":
                self._json(api_stats())
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 500)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--neo4j", type=int, default=7475)
    a = ap.parse_args()
    NEO4J = a.neo4j
    print(f"http://localhost:{a.port}  （Neo4j :{a.neo4j}）")
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
