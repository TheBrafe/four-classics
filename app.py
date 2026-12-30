"""Link the question, query Neo4j, and render database-backed answers."""
import argparse
from collections import defaultdict
from difflib import SequenceMatcher
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import CookieError, SimpleCookie
import json
import re
from threading import Lock
from urllib.parse import parse_qs, urlencode, urlsplit

from planner import plan_question, qualify_ancestor
from management import Management
from accounts import Accounts, AccountError, COOKIE_NAME, SESSION_SECONDS
from rules import BOOKS, RELATIONS, TYPES, normalize
from review import DEFAULT_SOURCE, Review, ReviewError
from patrol import index_for
from storage import DATASET, DEFAULT_URL, Graph, ROOT

UNKNOWN = "不知道。当前知识图谱没有足够信息回答这个问题。"
BOOK_TERMS = {
    alias: book for book, (title, _, aliases) in BOOKS.items() for alias in (title, *aliases)
}
BOOK_PATTERN = re.compile("|".join(map(re.escape, sorted(BOOK_TERMS, key=len, reverse=True))))
VIEW = "a { .id, .name, .book, .kind, .title, .aliases }"
EDGE_VIEW = """{head:startNode(r).id, tail:endNode(r).id, rel:type(r),
                chapter:r.chapter, para:r.para, span:r.span, support:r.support,
                review_model:r.review_model, review_reason:r.review_reason, source:r.source}"""
SYMMETRIC = [rel for rel, fields in RELATIONS.items() if fields[3]]
CHAIN_RESULT_LIMIT = 12

FACT_TEXT = {
    "FATHER": "{a}是{b}的父亲", "MOTHER": "{a}是{b}的母亲",
    "SPOUSE": "{a}与{b}是夫妻", "SIBLING": "{a}与{b}是兄弟姐妹",
    "CONCUBINE": "{b}是{a}的妾室", "MASTER_SERVANT": "{a}是{b}的主人",
    "MASTER_DISCIPLE": "{a}是{b}的师父", "SWORN_BROTHER": "{a}与{b}是结义兄弟",
    "BELONG_TO": "{a}属于{b}", "RESIDE": "{a}居住在{b}",
    "PARTICIPATE": "{a}参与了{b}", "OCCUR_AT": "{a}发生在{b}",
    "HOLD": "{a}持有{b}", "MENTION_IN": "{a}见于{b}",
    "GRANDPARENT": "{a}是{b}的祖辈", "COUSIN": "{a}与{b}是表亲",
    "KIN": "{a}与{b}是亲戚", "SISTER_IN_LAW": "{a}是{b}的嫂嫂",
    "WET_NURSE": "{a}是{b}的乳母", "GODMOTHER": "{a}是{b}的寄名干娘",
    "CONFIDANT": "{a}与{b}互为知己",
    "CLASSMATE": "{a}与{b}是同窗", "GIFT": "{a}曾赠物给{b}",
    "SUPPORTS_LEADER": "{a}曾辅佐{b}", "RECOMMENDS": "{a}曾举荐{b}",
    "RESCUES": "{a}曾营救{b}", "FACES": "{a}曾与{b}交锋",
    "JOINT_ACTION": "{a}曾与{b}联手", "CAPTURES": "{a}曾擒获{b}",
    "DELEGATES": "{a}曾委派{b}办事", "ENTRUSTS_HEIR": "{a}曾托孤于{b}",
    "REWARDS_TITLE": "{a}曾册封{b}", "SURRENDERS_TO": "{a}曾归降{b}",
    "TEACHES": "{a}曾向{b}传授经法或技艺", "GUIDES": "{a}曾指点{b}",
    "ADOPTIVE_PARENT": "{a}是{b}的义父",
}


def bare_response(status, answer, **extra):
    return {"status": status, "answer": answer, "nodes": [], "edges": [], **extra}


def named(node):
    return {**node, "book_title": BOOKS[node["book"]][0], "kind_title": TYPES[node["kind"]]}


def query_step(plan):
    return {key: plan.get(key, "") for key in
            ("relations", "direction", "ancestor_role", "parent_role", "ancestor_title")}


def relation_filter(edge, start, step):
    return f"""
        type({edge}) <> 'MENTION_IN'
        AND (size({step}.relations)=0 OR type({edge}) IN {step}.relations)
        AND ({step}.direction='both' OR type({edge}) IN $symmetric
          OR ({step}.direction='out' AND startNode({edge})={start})
          OR ({step}.direction='in' AND endNode({edge})={start}))
        AND ({step}.ancestor_role='' OR type({edge})<>'GRANDPARENT' OR EXISTS {{
          WITH startNode({edge}) AS ancestor, endNode({edge}) AS grandchild
          MATCH (ancestor)-[firstParent:FATHER|MOTHER]->(parent:ClassicEntity {{dataset:$dataset}})
                -[secondParent:FATHER|MOTHER]->(grandchild)
          WHERE type(firstParent)={step}.ancestor_role
            AND ({step}.parent_role='' OR type(secondParent)={step}.parent_role)
        }} OR ({step}.ancestor_title<>'' AND any(name IN [startNode({edge}).name] + startNode({edge}).aliases
            WHERE CASE WHEN {step}.parent_role='MOTHER' THEN {edge}.span
                       ELSE replace({edge}.span, '外'+{step}.ancestor_title+name, '') END
                  CONTAINS {step}.ancestor_title+name
        )))
    """


def graph_data(rows, focus):
    nodes, edges = {}, {}
    for row in rows:
        for node in row["nodes"]:
            nodes[node["id"]] = named({key: value for key, value in node.items() if key != "dataset"})
        for edge in row["edges"]:
            key = (edge["head"], edge["rel"], edge["tail"])
            edges[key] = {**edge, "label": RELATIONS[edge["rel"]][0]}
    return {"nodes": list(nodes.values()), "edges": list(edges.values()), "focus": focus}


class Questions:
    def __init__(self, graph):
        self.graph = graph
        lexicon = defaultdict(list)
        for row in graph.query(f"""MATCH (a:ClassicEntity {{dataset:$dataset}})
            WHERE a.kind <> 'Chapter' RETURN {VIEW} AS node ORDER BY a.book, a.name"""):
            node = row["node"]
            for term in {node["name"], *node["aliases"]}:
                lexicon[normalize(term)].append(node)
        self.events = {term: [node for node in nodes if node["kind"] == "Event"]
                       for term, nodes in lexicon.items() if any(n["kind"] == "Event" for n in nodes)}
        self.lexicon = lexicon
        self.pattern = re.compile("|".join(map(re.escape, sorted(lexicon, key=lambda x: (-len(x), x)))))

    def fuzzy_link(self, prompt, who, book, bindings):
        term = who[1] if who else prompt
        masked = "谁参与了#" if who else "#"
        if not who:
            field = re.fullmatch(r"(.+?)(的.+|是谁|叫什么)", term)
            if field:
                term, masked = field[1], "#" + field[2]
            else:
                term = re.sub(r"^(?:搜索|查找|查一下|查询)", "", term)
        needle = re.sub(r"初次尝试|第一次尝试", "初试", term)
        if not 2 <= len(needle) <= 32:
            return None
        family = re.search(r'母亲|妈妈|父亲|爸爸|[妈爹]是谁', masked)
        ranked = {}
        for label, nodes in (self.events if who else self.lexicon).items():
            if len(set(label) & set(needle)) < 2:
                continue
            blocks = SequenceMatcher(None, needle, label, autojunk=False).get_matching_blocks()[:-1]
            count = sum(block.size for block in blocks)
            coverage = count / len(needle)
            if coverage < 0.65 or (len(needle) == 2 and needle not in label):
                continue
            width = blocks[-1].b + blocks[-1].size - blocks[0].b
            density = count / width
            if density < 0.55:
                continue
            score = coverage * .65 + density * .20 + count / max(len(needle), len(label)) * .15
            for node in nodes:
                if family and node["kind"] != "Person":
                    continue
                if not book or node["book"] == book:
                    rank = score + .06 * (label == normalize(node["name"])) + .05 * (needle[-1] == label[-1])
                    previous = ranked.get(node["id"])
                    if previous is None or rank > previous[0]:
                        ranked[node["id"]] = rank, node
        best = sorted(ranked.values(), key=lambda item: (-item[0], item[1]["name"], item[1]["id"]))[:5]
        if not best:
            return None
        choices = []
        for score, node in best:
            if score < best[0][0] - .15:
                break
            if bindings.get(term) == node["id"]:
                return [node], masked
            choices.append({"book": node["book"], "book_title": BOOKS[node["book"]][0],
                            "name": node["name"], "term": term, "id": node["id"]})
        return bare_response("ambiguous", "找到相近的图谱条目，请选择你想查的对象。", choices=choices)

    def link(self, question, selected, bindings):
        scope_pattern = re.compile(
            r"《([^》]+)》|(" + BOOK_PATTERN.pattern + r")(?=里|中|的|[，,。:：？?]|$)"
        )
        scope_matches = [m for m in scope_pattern.finditer(question)
                         if (m[1] or m[2]) in BOOK_TERMS]
        explicit = {BOOK_TERMS[m[1] or m[2]] for m in scope_matches}
        if selected:
            explicit.add(selected)
        if len(explicit) > 1:
            return bare_response("ambiguous", "问题里出现了多个书名，请选定其中一本再问。")
        book = next(iter(explicit), None)
                                                                                            
        question = scope_pattern.sub(
            lambda m: "" if (m[1] or m[2]) in BOOK_TERMS else m[0], question
        )
        question = re.sub(r"^(?:请问)?(?:在)?(?:里|中|的|，|,|:|：)+", "", question)
                                                                               
        prompt = re.sub(r"^(?:请问|我想知道)", "", question).strip("？?。！!")
        who = re.fullmatch(r"(?:是)?(?:谁|哪位人物)(?:参与了?|参加了?)?(.+?)(?:呢|的)?", prompt)
        if not who:
            who = re.fullmatch(r"(.+?)(?:的参与者是谁|有哪些人参与|都有谁参加|的是谁)", prompt)
        if who and len(term := who[1]) >= 3:
            events = {n["id"]: n for title, candidates in self.events.items() if term in title
                      for n in candidates if not book or n["book"] == book}
            exact = {n["id"]: n for n in self.events.get(term, []) if n["id"] in events}
            events = exact or events
            if bindings.get(term) in events:
                events = {bindings[term]: events[bindings[term]]}
            if len(events) == 1:
                return [next(iter(events.values()))], "谁参与了#"
            if events:
                choices = [{"book": n["book"], "book_title": BOOKS[n["book"]][0],
                            "name": n["name"], "term": term, "id": n["id"]} for n in events.values()]
                return bare_response("ambiguous", "有多个事件符合这个说法，请选择。", choices=choices)
        matches = list(self.pattern.finditer(question)) if self.lexicon else []
        linked = []
        out = []
        start = 0
        for match in matches:
            candidates = [n for n in self.lexicon[match[0]] if not book or n["book"] == book]
            if not candidates:
                return bare_response("unknown", UNKNOWN)
            chosen = bindings.get(match[0])
            if chosen:
                candidates = [n for n in candidates if n["id"] == chosen] or candidates
            if len(candidates) > 1:
                choices = [{"book": n["book"], "book_title": BOOKS[n["book"]][0],
                            "name": n["name"], "term": match[0], "id": n["id"]} for n in candidates]
                return bare_response("ambiguous", f"“{match[0]}”对应多个实体。请选择你指的是哪一个。",
                                     choices=choices)
            node = candidates[0]
            if all(item["id"] != node["id"] for item in linked):
                linked.append(node)
            out.extend([question[start:match.start()], "#"])
            start = match.end()
        out.append(question[start:])
        if not linked:
            suggestion = self.fuzzy_link(prompt, who, book, bindings)
            if suggestion:
                return suggestion
        if not 1 <= len(linked) <= 2:
            return bare_response("unknown", UNKNOWN)
        if len({node["book"] for node in linked}) > 1:
            return bare_response("unknown", "不知道。知识图谱按作品记录关系，未查到这两个实体之间的书内关系。")
        return linked, "".join(out)

    def read_rows(self, linked, plan):
        first, *others = linked
        all_person_links = (first["kind"] == "Person" and not others and
                            plan["operation"] == "relation" and not plan["relations"])
        args = {"first": first["id"], "book": first["book"], "page_limit": 1000 if all_person_links else 12}
        statement = "MATCH (a:ClassicEntity {id:$first, book:$book, dataset:$dataset})\n"
        if plan["operation"] == "chapter":
            return self.graph.query(statement + f"""
                MATCH (a)-[r:MENTION_IN]->(b:ClassicEntity {{book:$book, dataset:$dataset}})
                RETURN [properties(a), properties(b)] AS nodes, [{EDGE_VIEW}] AS edges
                ORDER BY r.chapter LIMIT $page_limit""", **args)
        if plan["operation"] == "path":
            return self.graph.query(statement + """
                MATCH (b:ClassicEntity {id:$second, book:$book, dataset:$dataset})
                MATCH p=shortestPath((a)-[*1..4]-(b))
                WHERE all(r IN relationships(p) WHERE type(r) <> 'MENTION_IN')
                  AND all(n IN nodes(p) WHERE n:ClassicEntity)
                RETURN [n IN nodes(p) | properties(n)] AS nodes,
                [r IN relationships(p) | {head:startNode(r).id, tail:endNode(r).id,
                  rel:type(r), chapter:r.chapter, para:r.para, span:r.span, support:r.support,
                  review_model:r.review_model, review_reason:r.review_reason, source:r.source}] AS edges
                LIMIT 1""", second=others[0]["id"], **args)
        if others:
            args["second"] = others[0]["id"]
            tail = "b:ClassicEntity {id:$second,book:$book,dataset:$dataset}"
        else:
            tail = "b:ClassicEntity {book:$book,dataset:$dataset}"
        args["people_only"] = plan.get("people_only", False)
        return self.graph.query(statement + f"""
            MATCH (a)-[r]-({tail})
            WHERE (NOT $people_only OR b.kind='Person') AND {relation_filter("r", "a", "$step")}
            RETURN [properties(a), properties(b)] AS nodes, [{EDGE_VIEW}] AS edges
            ORDER BY CASE b.kind WHEN 'Person' THEN 0 ELSE 1 END, r.chapter, b.name, type(r)
            LIMIT $page_limit""", **args, step=query_step(plan), symmetric=SYMMETRIC)

    def read_chain(self, first, steps):
        statement = ["MATCH (a:ClassicEntity {id:$first,book:$book,dataset:$dataset})"]
        args = {"first": first["id"], "book": first["book"], "symmetric": SYMMETRIC,
                "limit": CHAIN_RESULT_LIMIT + 1}
        nodes, edges = ["a"], []
        for index, step in enumerate(steps):
            edge, target, param = f"r{index}", f"n{index}", f"step{index}"
            statement.append(f"""
                OPTIONAL MATCH ({nodes[-1]})-[{edge}]-({target}:ClassicEntity {{book:$book,dataset:$dataset}})
                WHERE {relation_filter(edge, nodes[-1], '$' + param)}
            """)
            args[param] = query_step(step)
            nodes.append(target)
            edges.append(edge)
        statement.append(f"""
            RETURN [n IN [{','.join(nodes)}] WHERE n IS NOT NULL | properties(n)] AS nodes,
                   [r IN [{','.join(edges)}] WHERE r IS NOT NULL | {EDGE_VIEW}] AS edges
            ORDER BY size(edges) DESC, [r IN edges | r.chapter], [n IN nodes | n.name], [n IN nodes | n.id]
            LIMIT $limit
        """)
        return self.graph.query("\n".join(statement), **args)

    def answer_chain(self, first, steps):
        rows = self.read_chain(first, steps)
        if not rows:
            return bare_response("unknown", UNKNOWN)
        depth = len(rows[0]["edges"])
        truncated = len(rows) > CHAIN_RESULT_LIMIT and len(rows[CHAIN_RESULT_LIMIT]["edges"]) == depth
        rows = [row for row in rows[:CHAIN_RESULT_LIMIT] if len(row["edges"]) == depth]
        paths = list(dict.fromkeys(tuple(node["name"] for node in row["nodes"]) for row in rows))
        complete = depth == len(steps)
        if complete:
            targets = "、".join(dict.fromkeys(path[-1] for path in paths))
            answer = f"查到{targets}。"
            if truncated:
                answer += f"以下显示前 {CHAIN_RESULT_LIMIT} 条关系链。"
        else:
            answer = f"不知道。第 {depth + 1} 步没有查到「{steps[depth]['term']}」的关系记录。"
        if depth:
            for path in paths:
                hops = "".join(f" → {step['term']} → {name}" for step, name in zip(steps, path[1:]))
                answer += "\n" + path[0] + hops
        return {"status": "ok" if complete else "unknown", "answer": answer,
                **graph_data(rows, [first["id"]])}

    def ask(self, question, selected="", bindings=None):
        question = normalize(question)
        link = self.link(question, selected, bindings or {})
        if isinstance(link, dict):
            return link
        entities, masked = link
        first = entities[0]
        if masked == "谁参与了#" and first["kind"] == "Event":
            plan = {"operation": "relation", "relations": ["PARTICIPATE"], "direction": "in"}
        else:
            plan = plan_question(masked, len(entities), first["kind"])
        if plan["operation"] == "chain":
            return self.answer_chain(first, plan["steps"])
        if (len(entities) == 1 and first["kind"] == "Person" and not plan["relations"]
                and re.search(r"人物关系|人际关系|与哪些人有关|和谁有关系|相关人物", masked)):
            plan.update(operation="relation", people_only=True)
        qualify_ancestor(plan, masked)
        if plan["operation"] == "unknown":
            return bare_response("unknown", UNKNOWN)
        if plan["operation"] == "identity":
            rows = self.graph.query(f"""MATCH (a:ClassicEntity {{id:$id, dataset:$dataset}})
                                      RETURN {VIEW} AS node""", id=first["id"])
            if not rows:
                return bare_response("unknown", UNKNOWN)
            node = named(rows[0]["node"])
            answer = f"{node['name']}是《{node['book_title']}》中的{node['kind_title']}。"
            if re.search(r"别名|绰号|又叫|称呼|外号|字什么", masked):
                if not node["aliases"]:
                    return bare_response("unknown", UNKNOWN)
                answer += "词表收录的称呼有" + "、".join(node["aliases"]) + "。"
            rows = self.read_rows(entities, {"operation": "relation", "relations": [], "direction": "both"})
            if not rows:
                return {"status": "ok", "answer": answer, "nodes": [node], "edges": [], "focus": [node["id"]]}
        else:
            rows = self.read_rows(entities, plan)
            answer = ""
            if not rows:
                return bare_response("unknown", UNKNOWN)
        data = graph_data(rows, [node["id"] for node in entities])
        nodes = {node["id"]: node for node in data["nodes"]}
        edges = data["edges"]
        if plan["operation"] == "chapter":
            chapters = "、".join(f"第{e['chapter']}回" for e in edges)
            answer = f"《{BOOKS[first['book']][0]}》查到{first['name']}的文字提及。按回次列出前{len(edges)}处为{chapters}。"
        elif not answer:
            sentences = [FACT_TEXT[edge["rel"]].format(a=nodes[edge["head"]]["name"],
                                                        b=nodes[edge["tail"]]["name"])
                         for edge in edges[:12]]
            answer = "。".join(sentences) + "。"
            if plan["operation"] == "path":
                answer = "查到以下关系路径。\n" + answer
            elif len(rows) > 12 or len(rows) == 12 and first["kind"] != "Person":
                answer = "图谱中查到以下 12 条关系。\n" + answer
        return {"status": "ok", "answer": answer, **data}


EXPLORER_SEEDS = {
    "HLM": "贾宝玉", "SANGUO": "刘备", "SHUIHU": "宋江", "XIYOU": "孙悟空",
}


def explore_graph(graph, entity_id="", book="", offset=0, people_only=False, all_links=False, include_mentions=False):
    base = "MATCH (a:ClassicEntity {dataset:$dataset})"
    if entity_id:
        anchor = base + " WHERE a.id=$id"
        params = {"id": entity_id}
        limit = 60 if people_only else 10
    else:
        anchor = base + " WHERE a.name IN $names AND ($book='' OR a.book=$book)"
        params = {"names": [EXPLORER_SEEDS[book]] if book else list(EXPLORER_SEEDS.values()),
                  "book": book}
        limit = 14 if book else 6
    rows = graph.query(anchor + f"""
        CALL (a) {{
            OPTIONAL MATCH (a)-[r]-(b:ClassicEntity {{dataset:$dataset}})
            WHERE ($mentions OR type(r) <> 'MENTION_IN')
              AND b.book=a.book AND (NOT $people OR b.kind='Person')
            WITH r,b
            ORDER BY CASE b.kind WHEN 'Person' THEN 0 WHEN 'Artifact' THEN 1 ELSE 2 END,
                     r.chapter, b.name, type(r), b.id
            WITH collect(CASE WHEN r IS NOT NULL THEN
                {{node:b {{.id,.name,.book,.kind,.title,.aliases}}, edge:{EDGE_VIEW}}} END) AS matches
            WITH matches, CASE WHEN $all_links THEN size(matches) ELSE $offset+$limit END AS end_index
            RETURN size(matches) AS total, matches[$offset..end_index] AS neighbors
        }}
        RETURN {VIEW} AS node, total, neighbors
        ORDER BY a.book, a.name
    """, **params, offset=offset, limit=limit, people=people_only,
         all_links=all_links, mentions=include_mentions)
    nodes = {}
    edges = {}
    roots = []
    for row in rows:
        node = named(row["node"])
        eid = node["id"]
        nodes[eid] = node
        roots.append(eid)
        for item in row["neighbors"]:
            neighbor = named(item["node"])
            nodes[neighbor["id"]] = neighbor
            edge = item["edge"]
            key = (edge["head"], edge["rel"], edge["tail"])
            edges[key] = {**edge, "label": RELATIONS[edge["rel"]][0]}
    return {
        "nodes": list(nodes.values()), "edges": list(edges.values()), "focus": roots,
        "pages": {row["node"]["id"]: {"seen": min(row["total"], offset + len(row["neighbors"])),
                                     "total": row["total"]} for row in rows},
    }


def whole_graph(graph, book="", include_mentions=False):
    rows = graph.query(f"""
        MATCH (a:ClassicEntity {{dataset:$dataset}})-[r]->(b:ClassicEntity {{dataset:$dataset}})
        WHERE a.book=b.book AND ($book='' OR a.book=$book)
          AND ($mentions OR type(r)<>'MENTION_IN')
        RETURN {VIEW} AS head, b {{.id,.name,.book,.kind,.title,.aliases}} AS tail,
               {EDGE_VIEW} AS edge ORDER BY a.id, b.id, type(r)
    """, book=book, mentions=include_mentions)
    nodes = {}
    edges = []
    for row in rows:
        for node in (row["head"], row["tail"]):
            if node["id"] not in nodes:
                nodes[node["id"]] = named(node)
        edge = row["edge"]
        edges.append({**edge, "label": RELATIONS[edge["rel"]][0]})
    return {"nodes": list(nodes.values()), "edges": edges, "focus": []}


EVENT_TITLE_ANCHORS = {
    "元妃省亲": (18, "贾元春归省庆元宵"),
    "宝玉成亲": (97, "薛宝钗出闺成大礼"),
    "黛玉之死": (98, "苦绛珠魂归离恨天"),
}


def event_timeline(graph, book):
    chapters, rows = graph.run(
        ("""MATCH (c:ClassicEntity:Chapter {dataset:$dataset,book:$book})
            RETURN toInteger(right(c.id,3)) AS chapter, c.title AS title ORDER BY chapter""",
         {"dataset": DATASET, "book": book}),
        (f"""MATCH (a:ClassicEntity:Event {{dataset:$dataset,book:$book}})
             OPTIONAL MATCH (a)-[r]-(b:ClassicEntity {{dataset:$dataset,book:$book}})
             WHERE type(r) IN ['PARTICIPATE','OCCUR_AT']
             RETURN {VIEW} AS event,
             b {{.id,.name,.kind}} AS neighbor, {EDGE_VIEW} AS edge
             ORDER BY a.name, r.chapter, r.para, b.name""",
         {"dataset": DATASET, "book": book}),
    )
    titles = {row["chapter"]: row["title"] for row in chapters}
    events = {}
    positions = defaultdict(dict)
    for row in rows:
        node = row["event"]
        eid = node["id"]
        event = events.setdefault(eid, {**node, "people": {}, "places": {}, "evidence": []})
        neighbor, edge = row["neighbor"], row["edge"]
        if not neighbor:
            continue
        chapter = edge["chapter"]
        if chapter in titles:
            positions[eid].setdefault(chapter, [])
        kind = "people" if edge["rel"] == "PARTICIPATE" else "places"
        event[kind][neighbor["id"]] = neighbor["name"]
        event["evidence"].append({
            "chapter": chapter, "para": edge["para"], "quote": edge["span"],
            "label": RELATIONS[edge["rel"]][0], "name": neighbor["name"],
        })
    by_name = {normalize(node["name"]): eid for eid, node in events.items()}
    audit = ROOT / "数据" / "回目事件判定.jsonl"
    if audit.is_file():
        with audit.open(encoding="utf-8-sig") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row = json.loads(line)
                if row["book"] != book:
                    continue
                eid = by_name.get(normalize(row["event"]))
                chapter, clause = row["chapter"], row["clause"]
                if eid and clause in titles.get(chapter, "").split():
                    quotes = positions[eid].setdefault(chapter, [])
                    if clause not in quotes:
                        quotes.append(clause)
    if book == "HLM":
        for name, (chapter, clause) in EVENT_TITLE_ANCHORS.items():
            if name in by_name and clause in titles.get(chapter, "").split():
                quotes = positions[by_name[name]].setdefault(chapter, [])
                if clause not in quotes:
                    quotes.append(clause)
    for event in events.values():
        event["chapters"] = [{"chapter": chapter, "quotes": quotes}
                             for chapter, quotes in sorted(positions[event["id"]].items())]
    return {"book": book, "title": BOOKS[book][0], "chapters": chapters,
            "events": list(events.values())}


ASSETS = {
    "/": ("index.html", "text/html"),
    "/people/baoyu": ("index.html", "text/html"),
    "/review": ("review.html", "text/html"),
    "/review-ui.js": ("review-ui.js", "text/javascript"),
    "/login": ("account.html", "text/html"),
    "/register": ("account.html", "text/html"),
    "/account": ("account.html", "text/html"),
    "/manage/accounts": ("account.html", "text/html"),
    "/account-ui.js": ("account-ui.js", "text/javascript"),
    "/manage/nodes": ("manage.html", "text/html"),
    "/manage/relationships": ("manage.html", "text/html"),
    "/manage-ui.js": ("manage-ui.js", "text/javascript"),
    "/graph.js": ("graph.js", "text/javascript"),
    "/events.js": ("events.js", "text/javascript"),
    "/events.css": ("events.css", "text/css"),
    "/vendor/neovis.js": ("vendor/neovis.js", "text/javascript"),
    **{f"/neo4j/{book}": ("index.html", "text/html") for book in (*BOOKS, "all")},
    **{f"/events/{book}": ("events.html", "text/html") for book in BOOKS},
}


def serve(graph, port, open_page=False, source=DEFAULT_SOURCE, host="127.0.0.1", secure_cookies=False):
    questions = Questions(graph)
    review = Review(graph, source)
    management = Management(graph, source)
    accounts = Accounts(graph)
    accounts.migrate_owner()
    node_edit_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def send_json(self, status, payload, cookie=None):
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if cookie is not None:
                token, age = cookie
                secure = "; Secure" if secure_cookies else ""
                self.send_header("Set-Cookie", f"{COOKIE_NAME}={token}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict{secure}")
            self.end_headers()
            self.wfile.write(body)

        def session_token(self):
            cookies = SimpleCookie()
            try:
                cookies.load(self.headers.get("Cookie", ""))
            except CookieError:
                return ""
            return cookies[COOKIE_NAME].value if COOKIE_NAME in cookies else ""

        def authorize(self, path):
            protected = (path in {"/manage", "/api/manage", "/review", "/api/review"}
                         or path.startswith(("/manage/", "/api/manage/", "/api/review/")))
            if not protected:
                return True
            allowed_roles = {"admin"} if path == "/api/manage/accounts/delete" else {"admin", "reviewer"}
            try:
                user = accounts.current(self.session_token())
            except (OSError, RuntimeError):
                self.send_json(503, {"error": "暂时无法验证账号，请稍后重试。"})
                return False
            if user and user["role"] in allowed_roles:
                self.account = user
                return True
            if path.startswith("/api/"):
                self.send_json(403 if user else 401, {"error": "需要对应权限。" if user else "请先登录。"})
            else:
                destination = "/account" if user else "/login"
                self.send_response(303)
                self.send_header("Location", destination + "?" + urlencode({"next": self.path}))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
            return False

        def account_api(self, path, query=""):
            if secure_cookies and self.headers.get("X-Forwarded-Proto") != "https":
                self.send_json(403, {"error": "请通过网站的 HTTPS 地址使用账号功能。"})
                return
            token = self.session_token()
            try:
                if self.command == "GET":
                    if path == "/api/account/me":
                        user = accounts.current(token)
                        self.send_json(200, {"user": {key: user[key] for key in ("username", "role")} if user else None})
                    elif path == "/api/manage/accounts":
                        search = parse_qs(query).get("q", [""])[0]
                        self.send_json(200, {"users": accounts.list_users(search)})
                    else:
                        self.send_json(404, {"error": "页面不存在。"})
                    return
                origin = self.headers.get("Origin")
                if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                    raise AccountError("请在本站提交账号操作。", 403)
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 4096 or self.headers.get_content_type() != "application/json":
                        raise ValueError
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict):
                        raise ValueError
                except (ValueError, UnicodeError) as error:
                    raise AccountError("提交内容有误。") from error
                if path in {"/api/account/register", "/api/account/login"}:
                    address = self.client_address[0]
                    if secure_cookies:
                        forwarded = self.headers.get("X-Graph-Client-IP", "")
                        if re.fullmatch(r"[a-fA-F0-9:.]{3,45}", forwarded):
                            address = forwarded
                    accounts.limit_attempts(address)
                    name, password = data.get("username"), data.get("password")
                    if path.endswith("/register"):
                        invite = data.get("invite_code", "")
                        required = os.environ.get("KG_INVITE_CODE", "").strip()
                        if not isinstance(invite, str) or (required and invite.strip() != required):
                            raise AccountError("邀请码无效，请更正或留空。")
                        role = "reviewer" if required and invite.strip() else "member"
                        self.send_json(201, {"user": accounts.create(name, password, role)})
                    else:
                        session = accounts.login(name, password)
                        self.send_json(200, {"ok": True}, cookie=(session, SESSION_SECONDS))
                elif path == "/api/account/logout":
                    accounts.logout(token)
                    self.send_json(200, {"ok": True}, cookie=("", 0))
                elif path == "/api/manage/accounts/reviewer":
                    self.send_json(200, {"user": accounts.set_reviewer(data.get("username"), data.get("enabled"))})
                elif path == "/api/manage/accounts/delete":
                    accounts.delete_user(data.get("username"))
                    self.send_json(200, {"ok": True})
                else:
                    self.send_json(404, {"error": "页面不存在。"})
            except AccountError as error:
                self.send_json(error.status, {"error": str(error)})
            except (OSError, RuntimeError) as error:
                self.log_error("Account request failed: %s", error)
                self.send_json(503, {"error": "账号服务暂不可用，请稍后再试。"})

        def do_GET(self):
            url = urlsplit(self.path)
            if not self.authorize(url.path):
                return
            if url.path.startswith("/api/account/") or url.path == "/api/manage/accounts":
                self.account_api(url.path, url.query)
            elif url.path == "/api/stats":
                self.send_json(200, [{**row, "title": BOOKS[row["book"]][0]} for row in graph.counts()])
            elif url.path in {"/api/manage/nodes", "/api/manage/relationships"}:
                try:
                    book = parse_qs(url.query).get("book", [""])[0]
                    self.send_json(200, management.data(book, url.path.endswith("/relationships")))
                except ReviewError as exc:
                    self.send_json(exc.status, {"error": str(exc)})
                except (OSError, RuntimeError) as exc:
                    self.log_error("Management query failed: %s", exc)
                    self.send_json(503, {"error": "暂时无法读取知识图谱。"})
            elif url.path == "/api/review" or url.path.startswith("/api/review/"):
                try:
                    if url.path == "/api/review":
                        summary = parse_qs(url.query).get("summary") == ["1"]
                        self.send_json(200, {"items": review.queue(summary=summary)})
                    elif url.path == "/api/review/index":
                        params = parse_qs(url.query)
                        term = params.get("q", [""])[0].strip()
                        book = params.get("book", [""])[0]
                        offset = params.get("offset", ["0"])[0]
                        if len(term)>64 or (book and book not in BOOKS) or not re.fullmatch(r"\d{1,6}",offset):
                            raise ReviewError("请检查人名、作品和页码。")
                        data = index_for(graph, source).search(term,book,int(offset),params.get("id",[""])[0])
                        self.send_json(200,data)
                    elif url.path == "/api/review/patrol":
                        rows = graph.query("MATCH (s:ClassicPatrol {dataset:$dataset}) RETURN s.report AS report")
                        self.send_json(200,json.loads(rows[0]["report"]) if rows else {})
                    else:
                        self.send_json(200, review.detail(url.path.removeprefix("/api/review/")))
                except ReviewError as exc:
                    self.send_json(exc.status, {"error": str(exc)})
                except (OSError, RuntimeError, ValueError) as exc:
                    self.log_error("Review query failed: %s", exc)
                    self.send_json(503, {"error": "暂时无法读取审查队列。"})
            elif url.path.startswith("/api/graph/"):
                book = url.path.removeprefix("/api/graph/").rstrip("/")
                mentions = parse_qs(url.query).get("chapters") == ["1"]
                if book not in BOOKS and book != "all":
                    self.send_json(404, {"error": "没有这个作品。"})
                    return
                try:
                    self.send_json(200, whole_graph(graph, "" if book == "all" else book, mentions))
                except (OSError, RuntimeError) as exc:
                    self.log_error("Whole-graph query failed: %s", exc)
                    self.send_json(503, {"error": "暂时无法读取关系全图。"})
            elif url.path.startswith("/api/events/"):
                book = url.path.removeprefix("/api/events/").rstrip("/")
                if book not in BOOKS:
                    self.send_json(404, {"error": "没有这个作品。"})
                    return
                try:
                    self.send_json(200, event_timeline(graph, book))
                except (OSError, RuntimeError, ValueError) as exc:
                    self.log_error("Timeline query failed: %s", exc)
                    self.send_json(503, {"error": "暂时无法读取事件链。"})
            elif url.path == "/api/explore":
                options = parse_qs(url.query)
                eid = options.get("id", [""])[0]
                book = options.get("book", [""])[0]
                offset = options.get("offset", ["0"])[0]
                people_only = bool(eid) and options.get("people") == ["1"]
                all_links = options.get("all") == ["1"]
                include_mentions = bool(eid) and options.get("mentions") == ["1"]
                if ((book and book not in BOOKS) or (eid and not re.fullmatch(r"[A-Z0-9a-z-]{1,40}", eid))
                        or not re.fullmatch(r"\d{1,4}", offset) or (not eid and offset != "0")
                        or (all_links and (not eid or offset != "0"))):
                    self.send_json(400, {"error": "无效的图谱范围。"})
                    return
                try:
                    data = explore_graph(graph, eid, book, int(offset), people_only, all_links, include_mentions)
                except (OSError, RuntimeError) as exc:
                    self.log_error("Graph query failed: %s", exc)
                    self.send_json(503, {"error": "暂时无法读取 Neo4j。"})
                    return
                self.send_json(200 if data["nodes"] else 404, data)
            elif url.path in ASSETS:
                filename, mime = ASSETS[url.path]
                body = (ROOT / filename).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mime + "; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_error(404)

        def do_POST(self):
            path = urlsplit(self.path).path
            if not self.authorize(path):
                return
            if path.startswith(("/api/account/", "/api/manage/accounts/")):
                self.account_api(path)
                return
            if path.startswith("/api/manage/"):
                self.post_management(path)
                return
            if path.startswith("/api/review/"):
                self.post_review(path)
                return
            if path != "/api/ask":
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 2500:
                    raise ValueError
                body = json.loads(self.rfile.read(size))
                question = body.get("question")
                book = body.get("book", "")
                bindings = body.get("bindings", {})
                if (not isinstance(question, str) or not 0 < len(question.strip()) <= 180
                        or not isinstance(book, str) or book and book not in BOOKS
                        or not isinstance(bindings, dict) or len(bindings) > 8
                        or any(not 0 < len(term) <= 180 or not isinstance(eid, str)
                               or not re.fullmatch(r"[A-Za-z0-9-]{1,40}", eid)
                               for term, eid in bindings.items())):
                    raise ValueError
            except (ValueError, UnicodeError, AttributeError):
                self.send_json(400, bare_response("error", "请输入 1 至 180 字的问题。"))
                return
            try:
                result = questions.ask(question, book, bindings)
            except (OSError, RuntimeError) as exc:
                self.log_error("Database query failed: %s", exc)
                self.send_json(503, bare_response("error", "暂时无法查询 Neo4j，请稍后重试。"))
                return
            self.send_json(200, result)

        def post_management(self, path):
            nonlocal questions
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                self.send_json(403, {"error": "请在知识图谱页面提交。"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < size <= 24000:
                    raise ValueError
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError
            except (ValueError, UnicodeError):
                self.send_json(400, {"error": "无效的管理请求。"})
                return
            try:
                if path in {"/api/manage/nodes/save", "/api/manage/nodes/archive"}:
                    with node_edit_lock:
                        if path.endswith("/save"):
                            result = management.save_node(data)
                        else:
                            result = management.set_archived(data.get("id"), data.get("archived"))
                        questions = Questions(graph)
                elif path == "/api/manage/relationships/save":
                    result = management.save_edge(data)
                elif path == "/api/manage/relationships/withdraw":
                    result = management.withdraw_edge(data)
                else:
                    raise ReviewError("找不到这个管理操作。", 404)
                self.send_json(200, result)
            except ReviewError as exc:
                self.send_json(exc.status, {"error": str(exc)})
            except (OSError, RuntimeError, ValueError) as exc:
                self.log_error("Management update failed: %s", exc)
                self.send_json(503, {"error": "暂时无法保存，刷新列表后重试。"})

        def post_review(self, path):
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                self.send_json(403, {"error": "请在知识图谱页面提交审查。"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < size <= 4000:
                    raise ValueError
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError
            except (ValueError, UnicodeError):
                self.send_json(400, {"error": "无效的审查请求。"})
                return
            try:
                if path == "/api/review/flag":
                    result = review.flag(data)
                elif re.fullmatch(r"/api/review/[0-9a-f]{14}", path):
                    result = review.decide(path.rsplit("/", 1)[1], data.get("status"), data.get("note", ""),
                                           account=self.account)
                else:
                    raise ReviewError("找不到这条审查记录。", 404)
                self.send_json(200, result)
            except ReviewError as exc:
                self.send_json(exc.status, {"error": str(exc)})
            except (OSError, RuntimeError, ValueError) as exc:
                self.log_error("Review submission failed: %s", exc)
                self.send_json(503, {"error": "审查提交失败，请重试。"})

    with ThreadingHTTPServer((host, port), Handler) as server:
        print(f"四大名著知识图谱 http://{host}:{port}", flush=True)
        if open_page:
            import webbrowser
            webbrowser.open(f"http://127.0.0.1:{port}")
        server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--neo4j", default=DEFAULT_URL)
    parser.add_argument("--port", type=int, default=8011)
    args = parser.parse_args()
    serve(Graph(args.neo4j), args.port)

