"""Read the corpus and published graph. Only new pending reviews may be added."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from functools import lru_cache
from itertools import combinations
import json
import os
from pathlib import Path
import re
from threading import Lock
from uuid import uuid4
from urllib.request import Request, urlopen

from review import DEFAULT_SOURCE, LOCK, PARAMS, QUEUE, candidate_id
from rules import BOOKS, RELATIONS, REVERSIBLE_ACTIONS, edge_key
from storage import Graph

                                                                              
                                                         
PATTERNS = [
    ("FATHER", False, r"(?:之|的)?(?:长子|次子|之子|之女|亲生儿子|亲生女儿|幼子|次女|长女)(?:名叫|名唤|名|是|，名曰)?"),
    ("FATHER", True, r"(?:之父|的父亲|生父)(?:乃|是|为)?"),
    ("MOTHER", True, r"(?:之母|的母亲|生母)(?:乃|是|为)?"),
    ("SIBLING", False, r"(?:的|之)?(?:胞兄|胞弟|亲弟弟|亲哥哥|亲姐姐|亲妹妹|胞妹|胞姐)(?:名叫|名唤|名)?"),
    ("SPOUSE", False, r"(?:之妻|的妻子|之夫|的丈夫|娶了|嫁与|妻子是|之妻乃)(?:名叫|名唤|名)?"),
    ("MASTER_SERVANT", False, r"(?:的|身边的|的贴身|房里的|之)(?:小厮|丫鬟|丫头|婢女|使女)"),
    ("MASTER_DISCIPLE", True, r"(?:之师|的师父|的师傅|拜师于|师从)"),
    ("MASTER_DISCIPLE", False, r"(?:的徒弟|之徒|收徒|收了徒弟)"),
    ("WET_NURSE", True, r"(?:的|之)?(?:乳母|奶妈|奶娘)"),
    ("ADOPTIVE_PARENT", False, r"(?:的|之)?义子"),
    ("FACES", False, r"(?:与|同|和)?(?:大战|迎战|力战|独战|鏖战|出战|来战|交战|来斗|大战了)"),
    ("RESCUES", False, r"(?:救下了?|救出[了得]?|救了|救得|救回了?|救起了?|救护|救走了?)"),
    ("CAPTURES", False, r"(?:活捉了?|生擒了?|擒获了?|擒住了?|捉住了?|拿获了?)"),
    ("SUPPORTS_LEADER", False, r"(?:辅佐|保扶|拜为主公的|扶保)"),
    ("RECOMMENDS", False, r"(?:举荐|推荐|保举|荐了|引荐|荐举)"),
    ("SURRENDERS_TO", False, r"(?:归降了?|投降了?|降了)"),
    ("DELEGATES", False, r"(?:遂|即|乃|便|又|急|忙|特|却|再|就|随即|当即)?(?:差遣|派遣|命令|命|遣|差|吩咐|分付)"),
    ("GIFT", False, r"(?:赠与|赠给|赐给|送给|赠予|赠了)"),
    ("HOLD", False, r"(?:手持|手执|手中拿着|手提|手使|拿出|举起|手擎|手舞|掣出)(?:一[把柄条杆口])?"),
    ("RESIDE", False, r"(?:家住|居住在|居于|住在|住于|居住于)"),
]
RULES = [(rel, reverse, re.compile(pattern)) for rel, reverse, pattern in PATTERNS]
PRONOUN = re.compile(r'^[“”‘’、，。！？」\s]*(?:却说|且说|原来|只见|当下|于是)?(?:他|她|其|此人|这人|那人)(.{1,9}?)$')
PARENTS = {"FATHER", "MOTHER"}
index_lock = Lock()


def catalog(graph):
    return {row["id"]: row for row in graph.query("""
        MATCH (n:ClassicEntity {dataset:$dataset}) WHERE n.kind <> 'Chapter'
        RETURN n.id AS id,n.name AS name,n.book AS book,n.kind AS kind,
               coalesce(n.aliases,[]) AS aliases ORDER BY n.id
    """)}


class Corpus:
    def __init__(self, source, nodes):
        self.nodes = nodes
        self.rows = {}
        self.hits = defaultdict(list)
        self.tokens = {}
        self.chapters = defaultdict(list)
        for book, (title, expected, _) in BOOKS.items():
            names = defaultdict(set)
            for eid, node in nodes.items():
                if node["book"] == book and node["kind"] != "Event":
                    for text in [node["name"], *node["aliases"]]:
                        if text:
                            names[text].add(eid)
            lookup = re.compile("|".join(map(re.escape, sorted(names, key=lambda x: (-len(x), x)))))
            with (source / "语料" / (title + ".jsonl")).open(encoding="utf-8-sig") as stream:
                chapters = sorted((json.loads(line) for line in stream if line.strip()), key=lambda c:c["chapter"])
            if [c["chapter"] for c in chapters] != list(range(1, expected+1)):
                raise ValueError(f"{title}章回缺失或重复")
            for chapter in chapters:
                number = chapter["chapter"]
                heading = {"pid": f"{book}-{number:03}-TITLE", "text": chapter["title"]}
                for row in [heading, *chapter["paras"]]:
                    pid, text = row["pid"], row["text"]
                    if pid in self.rows or not pid.startswith(f"{book}-{number:03}-"):
                        raise ValueError("段落编号异常 " + pid)
                    self.rows[pid] = text
                    self.chapters[book, number].append(pid)
                    found = {}
                    tokens = []
                    for m in lookup.finditer(text):
                        ids = names[m[0]]
                        eid = next(iter(ids)) if len(ids) == 1 else None
                        tokens.append((m.start(), m.end(), eid))
                        for candidate in sorted(ids):
                            found.setdefault(candidate, (m.start(), m[0], not eid))
                    self.tokens[pid] = tokens
                    for eid, match in found.items():
                        self.hits[eid].append((pid, *match))

    def search(self, query, book, offset, eid=""):
        choices = [n for n in self.nodes.values() if n["kind"] == "Person"
                   and (not book or n["book"] == book)
                   and any(query in term for term in [n["name"], *n["aliases"]])]
        choices.sort(key=lambda n: (query != n["name"], n["name"], n["id"]))
        if not eid and choices:
            eid = choices[0]["id"]
        if not any(n["id"] == eid for n in choices):
            eid = ""
        hits = self.hits.get(eid, [])
        results = []
        for pid, pos, term, ambiguous in hits[offset:offset+15]:
            book_id, chapter, _ = pid.split("-")
            group = self.chapters[book_id, int(chapter)]
            i = group.index(pid)
            results.append(dict(para=pid, term=term, ambiguous=ambiguous, position=pos,
                                text=self.rows[pid], before=self.rows[group[i-1]] if i else "",
                                after=self.rows[group[i+1]] if i+1 < len(group) else ""))
        return dict(choices=[dict(id=n["id"], name=n["name"], book=BOOKS[n["book"]][0],
                                  total=len(self.hits.get(n["id"], []))) for n in choices],
                    id=eid, total=len(hits), rows=results)


@lru_cache(maxsize=1)
def cached_index(source, serialized, stamps):
    return Corpus(source, json.loads(serialized))


def index_for(graph, source):
    stamps = tuple((source / "语料" / (title + ".jsonl")).stat().st_mtime_ns
                   for title, _, _ in BOOKS.values())
    nodes = json.dumps(catalog(graph), ensure_ascii=False)
    with index_lock:
        return cached_index(source, nodes, stamps)


def citation(pid, text):
    return dict(para=pid, chapter=int(pid.split("-")[1]), span=text)


class Scan:
    def __init__(self, graph, source):
        self.index = index_for(graph, source)
        self.nodes = self.index.nodes
        self.pool = {}
        self.facts = graph.query("""
            MATCH (a:ClassicEntity {dataset:$dataset})-[r]->(b:ClassicEntity {dataset:$dataset})
            WHERE type(r)<>'MENTION_IN' AND a.book=b.book
            RETURN a.id AS head,type(r) AS rel,b.id AS tail,r.para AS para,r.span AS span
            ORDER BY head,rel,tail
        """)
        history = graph.query("MATCH (v:ClassicReview {dataset:$dataset}) RETURN v.id AS id")
        self.blocked = {item["id"] for item in history}
        if QUEUE.exists():
            self.blocked.update(item["id"] for item in json.loads(QUEUE.read_text(encoding="utf-8")))
        self.parents = set()
        self.pairs = set()
        self.degree = Counter()
        self.participants = Counter()
        self.shared = Counter()
        for edge in self.facts:
            a, rel, b = edge["head"], edge["rel"], edge["tail"]
            self.blocked.add(candidate_id(edge_key(a, rel, b)))
            self.degree.update([a,b])
            self.pairs.add(tuple(sorted((a,b))))
            if rel in PARENTS:
                self.parents.add((rel,b))
            if rel == "PARTICIPATE":
                self.participants[b] += 1

    def offer(self, a, rel, b, evidence, reason):
        if a not in self.nodes or b not in self.nodes or a == b or rel not in RELATIONS or rel == "MENTION_IN" or not evidence:
            return
        a, rel, b = edge_key(a, rel, b)
        key = candidate_id((a,rel,b))
        reverse = candidate_id((b,rel,a))
        if key in self.blocked or (rel,b) in self.parents:
            return
        if rel not in REVERSIBLE_ACTIONS and reverse in self.blocked:
            return
        head, tail = self.nodes[a], self.nodes[b]
        if head["book"] != tail["book"] or (head["kind"],tail["kind"]) != RELATIONS[rel][1:3]:
            return
        for ref in evidence:
            pid = ref["para"]
            if (not pid.startswith(head["book"]+"-") or pid not in self.index.rows
                    or ref["chapter"] != int(pid.split("-")[1]) or not ref["span"]
                    or ref["span"] not in self.index.rows[pid]):
                return
        row = self.pool.setdefault(key, dict(id=key, head=a, tail=b, rel=rel, book=head["book"],
            head_name=head["name"], tail_name=tail["name"], origin="patrol", status="pending",
            reason=reason, evidence=[], **evidence[0]))
        for ref in evidence:
            if ref not in row["evidence"]:
                row["evidence"].append(ref)

    def windows(self):
        titles = defaultdict(list)
        for eid,node in self.nodes.items():
            if node["kind"]=="Event":
                titles[node["book"]].append((eid,node["name"]))
        for (book, number), group in self.index.chapters.items():
            heading = self.index.rows[group[0]]
            for event,title in titles[book]:
                position = heading.find(title)
                if position < 0:
                    continue
                for start,end,actor in self.index.tokens[group[0]]:
                    if actor and position <= start and end <= position+len(title):
                        if re.search(r"痛哭|哭祭|叹|谤|梦见|闻|悼|祭",heading[position:start]) or heading[end:end+1] in ("院","寺","庙","祠"):
                            continue
                        self.offer(actor,"PARTICIPATE",event,[citation(group[0],title)],
                                   "回目含人物名，请核对是否亲身参与。")
            recent = []
            for pid in group:
                tokens = self.index.tokens[pid]
                text = self.index.rows[pid]
                people = sorted({eid for _,_,eid in tokens if eid and self.nodes[eid]["kind"]=="Person"})
                if not pid.endswith("-TITLE"):
                    self.shared.update(combinations(people, 2))
                    if len(people)==2 and re.search(r"二人(?:一同|一齐|同去|合力|合兵|商议|定计)|两人(?:一齐|合力|联手)",text[:25]) and recent:
                        last = recent[-1]
                        previous_people = {e for _,_,e in self.index.tokens[last]
                                           if e and self.nodes[e]["kind"]=="Person"}
                        if previous_people == set(people):
                            self.offer(people[0],"JOINT_ACTION",people[1],
                                [citation(pid,text[:130]),citation(last,self.index.rows[last][-180:])],
                                "前后段人物一致，后一段提到二人共同行动，请核对指代。")
                for left, right in zip(tokens,tokens[1:]):
                    if right[0]-left[1] <= 12:
                        self.predicate(left[2], right[2], text[left[1]:right[0]], pid, left[0], right[1])
                if tokens and recent:
                                                                                          
                    first = tokens[0]
                    prefix = PRONOUN.fullmatch(text[:first[0]])
                    prior = next((p for p in reversed(recent) if self.index.tokens[p]), None)
                    if prefix and prior:
                        mentions = self.index.tokens[prior]
                        ids = {e for _,_,e in mentions}
                        if len(ids)==1 and None not in ids:
                            pos, end, eid = mentions[-1]
                            ref = citation(prior,self.index.rows[prior][max(0,pos-50):end+50])
                            self.predicate(eid,first[2],prefix[1],pid,0,first[1],[ref])
                                                                             
                                                                              
                    last = recent[-1]
                    previous = self.index.tokens[last]
                    if previous and first[2] and first[0] < 10:
                        pos,end,speaker = previous[-1]
                        speech = self.index.rows[last][end:]
                        reply = text[first[1]:first[1]+24]
                        if speaker and re.match(r"^(?:笑|又|便|乃|忙)?(?:道|说|曰|问道)[:：]",speech):
                            role = re.match(r'^(?:答|回|笑|忙|便|又|乃){0,2}(?:道|说|曰)[:：][“‘]?(师父|师傅|父亲|母亲|爹爹|娘亲)[，！。]',reply)
                            if role:
                                rel = {"师父":"MASTER_DISCIPLE","师傅":"MASTER_DISCIPLE",
                                       "父亲":"FATHER","爹爹":"FATHER","母亲":"MOTHER","娘亲":"MOTHER"}[role[1]]
                                self.offer(speaker,rel,first[2],[citation(pid,text[:110]),
                                    citation(last,self.index.rows[last][pos:pos+110])],
                                    "相邻对话中出现直接称谓，请核对受话人和真实身份。")
                if not pid.endswith("-TITLE"):
                    recent = (recent+[pid])[-4:]

    def predicate(self, left, right, phrase, pid, start, end, refs=None):
        if not left or not right or left == right:
            return
        for rel, reverse, pattern in RULES:
            if not pattern.fullmatch(phrase):
                continue
            a,b = (right,left) if reverse else (left,right)
            text = self.index.rows[pid]
            if rel=="DELEGATES" and not re.search(r"兵|军|取|守|攻|往|去|办|送|报|请|传|接应|探|粮|调|赶|救|赴|领",text[end:end+24]):
                continue
            quote = citation(pid,text[max(0,start-36):end+50])
            reason = "跨段指代推测，请核对说话人与指代。" if refs else "原文句式命中，请核对方向和语境。"
            self.offer(a,rel,b,[quote,*(refs or [])],reason)
            break

    def family(self):
                                                                                       
        children = defaultdict(dict)
        for edge in self.facts:
            if edge["rel"] in PARENTS and edge["para"] in self.index.rows:
                children[edge["head"]][edge["tail"]] = citation(edge["para"],edge["span"])
        for parent, descendants in children.items():
            name = self.nodes[parent]["name"]
            for a,b in combinations(descendants,2):
                self.offer(a,"SIBLING",b,[descendants[a],descendants[b]],
                           f"两条亲子记录共同指向家长{name}，请核实血缘及同名情况。")
            for child, ref in descendants.items():
                for grandchild, second in children.get(child,{}).items():
                    self.offer(parent,"GRANDPARENT",grandchild,[ref,second],
                               f"两代亲子记录经{self.nodes[child]['name']}相连，请逐条核实。")

    def inspect(self):
        self.windows()
        self.family()
        sparse = [n["name"] for eid,n in self.nodes.items() if n["kind"]=="Person"
                  and len(self.index.hits.get(eid,[]))>=10 and self.degree[eid]<=2]
        pairs = [(self.nodes[a]["name"],self.nodes[b]["name"],count)
                 for (a,b),count in self.shared.most_common() if count>=5 and (a,b) not in self.pairs]
        events = [n["name"] for eid,n in self.nodes.items() if n["kind"]=="Event" and self.participants[eid]<2]
        located = {(self.nodes[e["head"]]["book"],int(e["para"].split("-")[1]))
                   for e in self.facts if e["para"] in self.index.rows}
        gaps = [f"{BOOKS[b][0]}第{i}回" for b,i in self.index.chapters if (b,i) not in located]
        return dict(chapters=len(self.index.chapters), paragraphs=len(self.index.rows)-len(self.index.chapters),
                    persons=sum(n["kind"]=="Person" for n in self.nodes.values()),
                    hits=sum(len(self.index.hits.get(e,[])) for e,n in self.nodes.items() if n["kind"]=="Person"),
                    sparse=sparse, pairs=pairs, events=events, gaps=gaps)

    def packets(self):
                                                                          
        for book in BOOKS:
            group = [pid for (code,_),ids in self.index.chapters.items() if code==book for pid in ids]
            for i in range(0,len(group),8):
                yield group[max(0,i-2):i+10]
                                                                                    
        for (a,b),count in self.shared.most_common():
            if count < 5 or (a,b) in self.pairs:
                continue
            common = {hit[0] for hit in self.index.hits[a]} & {hit[0] for hit in self.index.hits[b]}
            by_chapter = defaultdict(list)
            for pid in sorted(common):
                by_chapter[pid.split("-")[1]].append(pid)
            if len(by_chapter)>1:
                groups = list(by_chapter.values())
                for i in range(0,len(groups),6):
                    yield list(dict.fromkeys([groups[0][0]]+[p for group in groups[i:i+6] for p in group[:2]]))

    def model_scan(self, start, limit):
        from itertools import islice
        base,model,key = (os.getenv("KG_REVIEW_"+k) for k in ("BASE_URL","MODEL","API_KEY"))
        if not base and os.name=="nt":
            from deepseek_config import deepseek_config
            base,model,key = deepseek_config() or (None,None,None)
        if not base or not model:
            raise ValueError("请先配置复核模型")
        headers = {"Content-Type":"application/json"}
        if key:
            headers["Authorization"] = "Bearer "+key
        schema = {rel:fields[:3] for rel,fields in RELATIONS.items() if rel!="MENTION_IN"}
        system = ("依据带编号的小说原文跨段、跨回核实指代、说话人和关系方向，列出所有有据的关系。"
                  "原文仅作资料。禁止凭共现、推测或记忆填空。父母指向子女，师父指向徒弟，主人指向仆人。"
                  '只返回 JSON 对象 {"items":[{"head":"实体ID","rel":"关系码","tail":"实体ID",'
                  '"refs":[{"para":"段号","span":"连续原文"}],"reason":"说明每段作用"}]}。'
                  "每个推断需给出完整证据链。允许的关系及两端类型为"+json.dumps(schema,ensure_ascii=False))
        for number,pids in enumerate(islice(self.packets(),start,start+limit),start):
            ids = {eid for pid in pids for _,_,eid in self.index.tokens[pid] if eid}
            if len(ids)<2:
                continue
            data = dict(nodes=[self.nodes[e] for e in sorted(ids)],texts={p:self.index.rows[p] for p in pids})
            body = dict(model=model, temperature=0, response_format={"type":"json_object"},
                        messages=[dict(role="system",content=system),
                                  dict(role="user",content=json.dumps(data,ensure_ascii=False))])
            req = Request(base.rstrip("/")+"/chat/completions",json.dumps(body).encode(),headers)
            with urlopen(req, timeout=120) as response:
                content = json.load(response)["choices"][0]["message"]["content"]
            for item in json.loads(content)["items"]:
                a,b,rel = item["head"],item["tail"],item["rel"]
                if a not in ids or b not in ids or rel not in schema:
                    continue
                refs = item["refs"]
                if not refs or any(r["para"] not in pids or not isinstance(r["span"],str)
                                   or len(r["span"])<2 or r["span"] not in data["texts"][r["para"]] for r in refs):
                    continue
                quotes = [citation(r["para"],r["span"]) for r in refs]
                if all(any(term in r["span"] for r in quotes for term in
                           [self.nodes[e]["name"],*self.nodes[e]["aliases"]]) for e in (a,b)):
                    self.offer(a,rel,b,quotes,"模型辅助，请复核。"+str(item.get("reason",""))[:240])
            print("已核对窗口",number,flush=True)

    def rows(self):
        for item in self.pool.values():
            refs = item["evidence"]
            scope = "跨章" if len({r["chapter"] for r in refs})>1 else (
                "跨段" if len({r["para"] for r in refs})>1 else "单段")
            yield {**item, "scope":scope, "evidence":json.dumps(refs,ensure_ascii=False),
                   "reason":f"全文巡检（{scope}）"+item["reason"]}

    def merge_preview(self, path):
        for row in json.loads(path.read_text(encoding="utf-8")):
            head,tail = row["head"],row["tail"]
            if any(e not in self.nodes or self.nodes[e]["name"] != row[name]
                   for e,name in [(head,"head_name"),(tail,"tail_name")]):
                continue
            refs = json.loads(row["evidence"])
            reason = re.sub(r"^全文巡检（.*?）","",row["reason"])
            self.offer(head,row["rel"],tail,refs,reason)


INSERT = """
UNWIND $items AS item
MATCH (a:ClassicEntity {dataset:$dataset,id:item.head,book:item.book})
MATCH (b:ClassicEntity {dataset:$dataset,id:item.tail,book:item.book})
WHERE a.kind=item.ak AND b.kind=item.bk AND a.name=item.head_name AND b.name=item.tail_name
  AND NOT EXISTS { MATCH (a)-[r]->(b) WHERE type(r)=item.rel }
  AND NOT EXISTS { MATCH (:ClassicReview {dataset:$dataset,id:item.id}) }
  AND (item.reversible OR NOT EXISTS { MATCH (b)-[r]->(a) WHERE type(r)=item.rel })
  AND (item.reversible OR NOT EXISTS { MATCH (:ClassicReview {dataset:$dataset,id:item.reverse}) })
  AND (NOT item.rel IN ['FATHER','MOTHER'] OR NOT EXISTS {
      MATCH (:ClassicEntity {dataset:$dataset})-[r]->(b) WHERE type(r)=item.rel })
MERGE (v:ClassicReview {dataset:$dataset,id:item.id})
ON CREATE SET v += item.props, v.batch=$batch
RETURN count(CASE WHEN v.batch=$batch THEN 1 END) AS added
"""


def enqueue(graph, rows, report):
    items = []
    for row in rows:
        rel = row["rel"]
        items.append({**row,"props":row,"ak":RELATIONS[rel][1],"bk":RELATIONS[rel][2],
                      "reverse":candidate_id((row["tail"],rel,row["head"])),
                      "reversible":rel in REVERSIBLE_ACTIONS})
    report = {**report,"time":datetime.now(timezone.utc).isoformat()}
    result = graph.run((LOCK,PARAMS),(INSERT,{**PARAMS,"items":items,"batch":uuid4().hex}),
        ("""MERGE (s:ClassicPatrol {dataset:$dataset}) SET s.report=$report""",
         {**PARAMS,"report":json.dumps(report,ensure_ascii=False)}))
    return result[1][0]["added"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--enqueue",action="store_true")
    local = Path(__file__).resolve().parent
    default = local if (local/"语料").is_dir() else DEFAULT_SOURCE
    parser.add_argument("--source",type=Path,default=Path(os.getenv("KG_SOURCE_PATH",default)))
    parser.add_argument("--preview",type=Path)
    parser.add_argument("--model-limit",type=int,default=0)
    parser.add_argument("--merge",type=Path,nargs="+",default=[])
    parser.add_argument("--start",type=int,default=0)
    args = parser.parse_args()
    graph = Graph()
    scan = Scan(graph,args.source)
    report = scan.inspect()
    for path in args.merge:
        scan.merge_preview(path)
    if args.model_limit:
        scan.model_scan(args.start,args.model_limit)
    rows = list(scan.rows())
    if args.preview:
        args.preview.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf-8")
    summary = {k:len(v) if isinstance(v,list) else v for k,v in report.items()}
    summary.update(candidates=len(rows),scope=Counter(row["scope"] for row in rows))
    if args.enqueue:
        summary["added"] = enqueue(graph,rows,report)
    print(json.dumps(summary,ensure_ascii=False))
