"""Independent, local review of quoted passages. No network or database writes."""
import re
from collections import defaultdict
from action_checks import reasons
from direct_proof import require_proof
from role_checks import check_roles, match_passage

ORIGINS={
    '归降':'不降|只降|未降|诈降|佯降|假降|降汉|宁死不降',
    '父亲':'生父|亲生|次子|长子|认.{0,8}为父|拜.{0,10}为父|收.{0,10}为子|义父|过继',
    '母亲':'生母|所生|亲生|收养|义母|过继|寄名',
    '义父子':'义父|义子|收.{0,10}为子|拜.{0,10}为父',
    '师徒':'拜.{0,10}为师|拜师|收.{0,8}为徒|收徒|受戒',
    '夫妻':'嫁与|嫁给|成亲|娶|婚配|结亲|夫妻',
    '结义':'结义|结为兄弟|八拜|结拜|盟誓|誓为',
    '册封':'封.{0,42}(?:公|侯|王|爵|大将)|赐爵|进爵',
    '居于':'家住|搬.{0,15}住|赁房|住在|宿歇|住处',
    '兄弟姐妹':'同胞|亲兄|所生|长子|次子|庶出|亲妹',
}
DEFINITIONS={
 '夫妻':'明确真正婚配的双方，排除主婚人、媒人和亲属。',
 '委派':'找出命令发出者、受命人及具体任务。统领队伍、随行、入伙资格或命令别人跟随乙均不等于甲委派乙。',
 '营救':'辨明造成危险的一方与救援者。招降时给俘虏解缚、劝架、受命或计划救援不算。共同救援须有个人具体行动。',
 '归降':'投降者是甲，接受归降者是乙。第一人称愿降须还原说话人，分辨诈降、礼让及俘虏。',
 '交锋':'必须互为直接对手且实际出手。受罚、处刑、同场、对骂或同队均不足。',
 '赠物':'甲将具体物品无偿送归乙。查前后文有无偿还、代交、雇佣、待客、借用或仅临时披衣。',
 '擒获':'区分设谋者、下令者、押解者、实际捉人者及被擒者。仅策划和接收俘虏不足。',
 '联手':'必须见共同目标、实际执行与分工，不能仅凭邀约、同处一地或未遂计划。',
 '册封':'仅授爵或赐封号，拒绝把普通任职或列举原有官职当成册封，需确认封授者。',
 '父亲':'限生父；先查认养、过继和拜父情节，不能仅凭父子互称。',
}
def names(n):
    return set(filter(None,[n['name'],*n.get('aliases',[])]))
def rx(ns):
    if not ns:return '(?!)'
    return '(?:'+'|'.join(map(re.escape,sorted(ns,key=lambda s:(-len(s),s))))+')'
def origin_refs(ix,a,b,label):
    if label not in ORIGINS:return {}
    pa={p for p,_,_,amb in ix.hits.get(a,[]) if not amb}
    pb={p for p,_,_,amb in ix.hits.get(b,[]) if not amb}
    terms=re.compile(ORIGINS[label])
    found=[]
    for p in sorted(pa&pb):
        sentence=ix.rows[p]
        for m in terms.finditer(sentence):
            dist=sum(min(abs(pos-m.start()) for pos,_,e in ix.tokens[p] if e==n) for n in (a,b))
            if dist<=260:found.append((dist,p))
    return {p:ix.rows[p] for p in list(dict.fromkeys(p for _,p in sorted(found)))[:4]}
def enrich(ix,r,data):
    label=data['关系']
    if label in DEFINITIONS:data['判定标准']=DEFINITIONS[label]
    data['姓名辨析']='某某家的指其妻，某某之子指其子。同名和称谓不清时存疑。不可把相关人误作动作主体。'
    history=origin_refs(ix,r['head'],r['tail'],label)
    data['其他出处']={p:t for p,t in {**data['其他出处'],**history}.items() if p not in data['原文']}
    return data

def named_in_context(ix,p,start,end,e):
    name=ix.nodes[e]['name']
    if len(name)!=2 or ix.nodes[e]['book']!='SANGUO' or ix.nodes[e]['kind']!='Person':return False
    text=ix.rows[p]
    if not re.search(r'(?:^|[，。：；！”]|与|迎|战)'+re.escape(name[-1])+r'(?:曰|遂|乃|大|来|结为|与|向|交战|引军|领兵)',text[start:end]):return False
    possible={ident for x,y,ident in ix.tokens[p] if ident and start-240<=x<end and ix.nodes[ident]['kind']=='Person'
              and ix.nodes[ident]['name'].endswith(name[-1])}
    return possible=={e} and name in text[max(0,start-240):start]

def inspect(ix,r,a,b):
                                                                
    flags=[];proof={}
    def flag(why,p=None,span=None):
        if why not in flags:flags.append(why)
        if p and span:proof[p]=span
    if a==b or a not in ix.nodes or b not in ix.nodes:return ['实体缺失或两端相同'],proof
    head,tail=ix.nodes[a],ix.nodes[b]
    label=r['label']
    A,B=names(head),names(tail)
    ah,bh=rx(A-B),rx(B-A)
    evidence=defaultdict(list)
    if len(r['rounds'])!=2 or any(v['verdict']!='支持' or not v['valid'] for v in r['rounds']):
        flag('缺少两轮有效支持')
    for vote in r['rounds']:
        if vote.get('direction') and vote['direction']!=('对称' if r['symmetric'] else '正向'):
            flag('模型给出的方向与候选不符')
        for p,t in vote['quotes']:
            if not t or p not in ix.rows or t not in ix.rows[p] or not p.startswith(head['book']+'-'):
                flag('引文无法定位');continue
            evidence[p].append(t)
    snippets=[];full=[]
    seen=set()
    for p,spans in evidence.items():
        text=ix.rows[p]
        full.append(text)
        for t in dict.fromkeys(spans):
            start=text.index(t);end=start+len(t)
            snippets.append(text[max(0,start-26):end+26])
            for x,y,e in ix.tokens[p]:
                if e not in (a,b) or x<start or y>end:continue
                if text[y:y+2]=='家的' and ix.nodes[e]['kind']=='Person':continue
                seen.add(e)
            for e in (a,b):
                if e not in seen and named_in_context(ix,p,start,end,e):
                    seen.add(e)
                    proof[p]=text[max(0,start-240):end]
    for e in (a,b):
        if e not in seen and ix.nodes[e]['kind']!='Event':
            flag(ix.nodes[e]['name']+'缺少独立、无歧义的称名')
    joined='。'.join(snippets)
    context='。'.join(full)
    quoted='。'.join(dict.fromkeys(t for ts in evidence.values() for t in ts))
    reason='。'.join(v['reason'] for v in r['rounds'])
    def hit(s,pattern):return bool(re.search(pattern,s))
    if not r['symmetric']:
        direct={'归降':'归顺|归降|投降|降于|归附|投靠|投奔','委派':'派遣|委派|命令?|差遣|吩咐|分付|指派','营救':'救出|救下|救了|救得|营救','擒获':'生擒|活捉|擒获|捉了','赠物':'赠给|送给|赠与|赏给|赐给','指点':'指点|指导'}
        if label in direct and hit(quoted+'。'+reason,bh+r'(?:又|亲自|便|即|遂|直接)?(?:'+direct[label]+r')'+ah):
            flag('发现反向动作，核对施事与受事')
    if label in ('父亲','母亲'):
        for p,t in origin_refs(ix,a,b,label).items():
            m=re.search(bh+r'[^。！？]{0,16}(?:拜|认)'+ah+r'为[父母]|'+ah+r'[^。！？]{0,12}(?:收|认)'+bh+r'为[子女]|'+bh+r'[^。！？]{0,12}(?:义父|养父|养母|过继)',t)
            if m:flag('另见认养或拜亲，需区分生亲',p,t[max(m.start()-60,0):m.end()+42])
    if label=='归降':
        if hit(quoted+reason,'诈降|假降|佯降|诱降'):flag('存在诈降或诱降语境')
        if hit(context,bh+r'[^。！？]{0,70}(?:跪下|拜伏|叩首|愿随鞭镫|愿降)[^。！？]{0,80}(?:愿随|愿降|愿在|愿从|愿投)') or hit(reason,bh+r'[^。；]{0,40}归(?:顺|降|附)'+ah):
            flag('受降方疑似才是归降者')
        if hit(quoted,'愿随哥哥') and not hit(quoted,bh+r'[^。]{0,3}(?:受降|纳降)'):flag('誓言仅称哥哥，需核实所指')
    elif label=='委派':
        if hit(quoted,ah+r'将引'+bh) and not hit(quoted,ah+r'.{0,3}(?:差|遣|命|教|叫|令|吩咐|分付)'+bh):flag('带队不等于下令，另查实际派遣人')
        if hit(quoted,r'(?:教|令|叫|使)[^。]{0,25}(?:军士|喽[啰罗]|部下|庄客)[^。]{0,12}(?:跟着|跟随|尾随|保护|去请|去叫)'):flag('命令对象可能是第三人')
        if hit(quoted,'投名状|入伙条件'):flag('核实入伙条件是否属于委派')
    elif label=='交锋':
        if hit(quoted,'讯棍|责打|皮开肉绽|押赴|问斩|拖出去|打了.{0,4}棍') and not hit(quoted,'战不|斗了|交战|来战|来斗'):flag('惩处或单方面责打不能证明交锋')
    elif label=='营救':
        if hit(quoted,'感谢众|多谢众|众兄弟.{0,6}救命') and not hit(quoted,ah+r'[^，。；]{0,9}(?:救|截|护|夺|放|挡|杀|拦)'):flag('集体致谢未证明个人救援行为')
        if hit(quoted,'亲解其缚|亲释其缚|自释其缚|解开绳索') and hit(context,'解到|解来|绑缚|擒|招降|劝降|献俘'):flag('给本方俘虏解缚，可能是招降')
        if hit(quoted,'隔开|劝架|劝住') and not hit(quoted,'救得|救出|救了'):flag('劝阻冲突不等于救下某一方')
        if hit(quoted,'愿去救|待我去救|定要去救|应允救|想去救') and not hit(joined,'救得|救出|救了|救下|杀散|解围'):flag('只见救援计划')
    elif label=='赠物':
        if hit(context,'借我|便还他|归还|送还|偿还|借与我|借银|借我十两') and hit(quoted,'银|钱|金|借'):flag('检查借贷及还款约定')
        if hit(quoted,'安家之资|分例酒|酒食相待|酒肴.{0,4}相待|工价|雇价|工钱|定金|盘缠借'):flag('检查招请费用、待客与赠与的区别')
        if hit(quoted,'裹在|披在|披与') and not hit(quoted,'赠|送与|赐|赏给'):flag('临时披衣不等于赠送')
    elif label=='擒获':
        if hit(quoted,r'众妖.{0,15}捉|众军.{0,15}捉|解投大寨|解到大寨|解到.{0,6}寨中|绊马索') and not hit(quoted,ah+r'(?:亲自|一把|遂|即|便|当场|手起|将其|把他|上前|生|活){0,3}(?:捉|擒|缚|绑)'):flag('区分计擒、接收与现场执行')
    elif label=='册封':
        if not hit(quoted,'封.{0,45}(?:侯|爵|王|公爵|大将|贵妃|皇后|太子)|赐爵|加爵|进爵'):
            flag('需区分任职、官职列表与封爵')
    elif label=='联手':
        if hit(quoted,'商议|约定') and not hit(quoted,'一齐|并力|同去|杀入|合兵|协力'):
            for p in evidence:
                group=ix.chapters[head['book'],int(p.split('-')[1])]
                for q in group[group.index(p)+1:group.index(p)+3]:
                    t=ix.rows[q]
                    m=re.search(r'不期|只得|反悔|未去|不肯|各自|不曾',t)
                    if m and hit(t,ah) and hit(t,bh):flag('后文可能改变原定安排',q,t[max(0,m.start()-30):m.end()+88])
        if hit(quoted,'商议|相约|约定|商量') and not hit(quoted,'杀出|齐上|合兵|一同|夹攻|领兵|并力|杀入|捉住|杀了|杀散|合力'):
            flag('只见共同计划，核实后续行动')
        if hit(quoted,'虚拦|假意劝|不可造次'):flag('未确认双方是否有意协作')
    elif label=='居于' and not hit(context,'居住|宿歇|住在|住下|住了|家住|宅|家里|衾褥|观里有|住处|洞中|所居|居于|住持|住着'):
        flag('任职、经过或到访不足以证明居住')
    issue=check_roles(label,ah,bh,joined,quoted)
    if issue:flag(issue)
    missing=require_proof(label,ah,bh,quoted)
    if missing:flag(missing)
    for issue in reasons(label,ah,bh,joined,quoted,context):flag(issue)
    if label=='归降':
        for p,t in origin_refs(ix,a,b,label).items():
            m=re.search(r'不降'+bh+r'|只降.{0,8}不降|诈降|假降|佯降',t)
            if m:flag('同书存在拒降或诈降原文，请判明时间和对象',p,t[max(0,m.start()-45):m.end()+55])
    if flags and label in ORIGINS:
        for p,t in origin_refs(ix,a,b,label).items():
            if p in evidence or p in proof:continue
            m=re.search(ORIGINS[label],t)
            if m:proof[p]=t[max(0,m.start()-50):m.end()+55]
            if len(proof)>=2:break
    if flags and label in ('委派','联手','交锋','赠物','营救','擒获'):
        common={p for p,_,_,amb in ix.hits.get(a,[]) if not amb} & {p for p,_,_,amb in ix.hits.get(b,[]) if not amb}
        for p in sorted(common):
            t=ix.rows[p]
            m=match_passage(label,ah,bh,t)
            if not m:continue
            clip=t[max(0,m.start()-30):m.end()+50]
            if check_roles(label,ah,bh,clip,clip):continue
            proof[p]=clip
            break
    return flags,proof

def apply_gate(ix,r,a,b):
    if r['suggestion']!='建议通过':return
    flags,proof=inspect(ix,r,a,b)
    if flags:
        r.update(suggestion='人工复核',flag='；'.join(flags)+'。',review_clues=proof)
    elif proof:
        r['review_clues']=proof
