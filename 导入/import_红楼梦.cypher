// 四大名著知识图谱 · 红楼梦 导入脚本
// 用法：把 nodes_红楼梦.csv / rels_红楼梦.csv 放进 Neo4j 的 import 目录，
//      在 Neo4j Browser 里逐段执行。

CREATE CONSTRAINT ent_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.id IS UNIQUE;
CREATE INDEX ent_name IF NOT EXISTS FOR (n:Entity) ON (n.name);
CREATE INDEX ent_type IF NOT EXISTS FOR (n:Entity) ON (n.type);

LOAD CSV WITH HEADERS FROM 'file:///nodes_红楼梦.csv' AS row
MERGE (n:Entity {id: row.id})
SET n.name = row.name, n.type = row.type, n.book = row.book, n.desc = row.desc;

// 关系类型必须是变量，因此按 rel 分组逐类导入。
// 下面是示例，实际执行前用 step9 脚本生成的列表替换。
LOAD CSV WITH HEADERS FROM 'file:///rels_红楼梦.csv' AS row
WITH row WHERE row.rel = 'FATHER'
MATCH (h:Entity {id: row.head_id}), (t:Entity {id: row.tail_id})
MERGE (h)-[r:FATHER]->(t)
SET r.chapter = toInteger(row.chapter), r.para = row.para,
    r.span = row.span, r.confidence = toFloat(row.confidence),
    r.source = row.source;

// 校验
MATCH (n:Entity) RETURN count(n) AS 节点数;
MATCH ()-[r]->() RETURN type(r) AS 关系, count(r) AS 条数 ORDER BY 条数 DESC;
