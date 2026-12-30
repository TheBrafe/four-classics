"""
工序 9 · 导出 Neo4j 可导入的 CSV
=================================
不直接连数据库，而是产出「节点表 + 关系表 + 导入脚本」三件套。
好处：环境没装 Neo4j 也能先把物料备好；换 NebulaGraph 也只是换个导入脚本。

产出：
    导入/nodes_{书名}.csv
    导入/rels_{书名}.csv
    导入/import_{书名}.cypher
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DICT = ROOT / "词典"
GRAPH = ROOT / "图谱"
OUT = ROOT / "导入"


def main(book="红楼梦"):
    OUT.mkdir(parents=True, exist_ok=True)

        
    nodes = []
    for r in csv.DictReader(open(DICT / f"{book}_人物.csv", encoding="utf-8-sig")):
        nodes.append({"id": r["id"].strip(), "name": r["正名"].strip(),
                      "type": r["类型"].strip() or "Person", "book": book,
                      "desc": (r["说明"] or "").strip()})
    with open(OUT / f"nodes_{book}.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "name", "type", "book", "desc"])
        w.writeheader()
        w.writerows(nodes)

        
    rows = [json.loads(l) for l in open(GRAPH / f"graph_{book}.jsonl", encoding="utf-8") if l.strip()]
    with open(OUT / f"rels_{book}.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["head_id", "head_name", "rel", "tail_id", "tail_name",
                    "chapter", "para", "span", "confidence", "source"])
        for r in rows:
            w.writerow([r["head"], r["head_name"], r["rel"], r["tail"],
                        r["tail_name"], r["chapter"], r.get("para", ""),
                        r["span"], r["confidence"], r["source"]])

    cypher = f"""// 四大名著知识图谱 · {book} 导入脚本
// 用法：把 nodes_{book}.csv / rels_{book}.csv 放进 Neo4j 的 import 目录，
//      在 Neo4j Browser 里逐段执行。

CREATE CONSTRAINT ent_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.id IS UNIQUE;
CREATE INDEX ent_name IF NOT EXISTS FOR (n:Entity) ON (n.name);
CREATE INDEX ent_type IF NOT EXISTS FOR (n:Entity) ON (n.type);

LOAD CSV WITH HEADERS FROM 'file:///nodes_{book}.csv' AS row
MERGE (n:Entity {{id: row.id}})
SET n.name = row.name, n.type = row.type, n.book = row.book, n.desc = row.desc;

// 关系类型必须是变量，因此按 rel 分组逐类导入。
// 下面是示例，实际执行前用 step9 脚本生成的列表替换。
LOAD CSV WITH HEADERS FROM 'file:///rels_{book}.csv' AS row
WITH row WHERE row.rel = 'FATHER'
MATCH (h:Entity {{id: row.head_id}}), (t:Entity {{id: row.tail_id}})
MERGE (h)-[r:FATHER]->(t)
SET r.chapter = toInteger(row.chapter), r.para = row.para,
    r.span = row.span, r.confidence = toFloat(row.confidence),
    r.source = row.source;

// 校验
MATCH (n:Entity) RETURN count(n) AS 节点数;
MATCH ()-[r]->() RETURN type(r) AS 关系, count(r) AS 条数 ORDER BY 条数 DESC;
"""
    (OUT / f"import_{book}.cypher").write_text(cypher, encoding="utf-8")

    rels = sorted({r["rel"] for r in rows})
    print(f"节点 {len(nodes)} 个 -> 导入/nodes_{book}.csv")
    print(f"关系 {len(rows)} 条（{len(rels)} 种类型）-> 导入/rels_{book}.csv")
    print(f"导入脚本 -> 导入/import_{book}.cypher")
    print(f"\n需要在 Cypher 里逐类执行的 rel 列表：\n    {rels}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "红楼梦")
