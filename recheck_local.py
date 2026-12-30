"""Re-evaluate an exported JSON snapshot into a separate, local report."""
import argparse,json,hashlib
from pathlib import Path
from collections import Counter
from patrol import Corpus
from rules import BOOKS
from evidence_gate import apply_gate

def run(source,graph,report,out):
    if out.exists(): raise FileExistsError('Choose a new report path to protect existing files')
    original=report.read_bytes()
    rows=json.loads(original)
    raw=json.loads(graph.read_text(encoding='utf-8-sig'))
    nodes={x['id']:x for x in raw['nodes'] if x['kind']!='Chapter'}
    ix=Corpus(source,nodes)
    names={}
    for eid,n in nodes.items():
        names.setdefault((BOOKS[n['book']][0],n['name']),[]).append(eid)
    result={}
    for i,r in rows.items():
        if r['suggestion']!='建议通过':continue
        a,b=(names.get((r['book'],r[key]),[]) for key in ('head','tail'))
        if len(a)!=1 or len(b)!=1:
            r.update(suggestion='人工复核',flag='实体名称不唯一或未收录')
        else:apply_gate(ix,r,a[0],b[0])
        result[i]=r
    with out.open('x',encoding='utf8') as fp:
        json.dump(dict(snapshot=hashlib.sha256(original).hexdigest(),rows=result),fp,ensure_ascii=False)
    print(Counter(r['suggestion'] for r in result.values()))
    print(Counter(t for r in result.values() if r['flag'] for t in r['flag'].rstrip('。').split('；')))
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    for name in ['source','graph','report','out']:ap.add_argument('--'+name,type=Path,required=True)
    run(**vars(ap.parse_args()))
