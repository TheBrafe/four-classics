const el = id => document.getElementById(id);
const queue = el('queue'), book = el('book'), status = el('status'), person = el('person');
const groups = {pending:'待审',approved:'已通过',rejected:'已驳回'};
let items = [], visible = [], current = null, busy = false, revision = 0;

async function request(path, data) {
  const response = await fetch('/api/review'+path, data && {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '请求失败，请重试。');
  return result;
}
function feedback(message, error = false) {
  el('feedback').textContent = message;
  el('feedback').classList.toggle('error',error);
}
function changeButtons() {
  const index = visible.findIndex(item => item.id === queue.value);
  el('prev').disabled = busy || index <= 0;
  el('next').disabled = busy || index < 0 || index >= visible.length-1;
  el('progress').textContent = index < 0 ? '' : (index+1)+' / '+visible.length;
  el('approve').disabled = busy || !current?.context;
  el('reject').disabled = busy;
  el('skip').disabled = busy || visible.length < 2;
  queue.disabled = busy || !visible.length;
  book.disabled = busy;
  status.disabled = busy;
  el('origin').disabled = busy;
  el('ai').disabled = busy;
  person.disabled = busy;
}
function paragraph(className, text) {
  const node = document.createElement('p');
  node.className = className;
  node.textContent = text;
  return node;
}
function render(item) {
  current = item;
  el('item').hidden = false;
  el('empty').hidden = true;
  el('head').textContent = item.head_name;
  el('tail').textContent = item.tail_name;
  el('relationship').textContent = item.label + (item.symmetric ? ' ↔' : ' →');
  el('meta').textContent = '《'+item.book_title+'》第'+item.chapter+'回 · '+item.para+' · '+groups[item.status];
  el('reason').textContent = item.reason;
  el('ai-panel').hidden = !item.ai_rounds;
  el('ai-results').replaceChildren();
  if (item.ai_rounds) {
    el('ai-title').textContent = 'AI 双轮复核 · '+item.ai_suggestion+'（待人工决定）';
    if (item.ai_flag) el('ai-results').append(paragraph('reject',item.ai_flag));
    item.ai_rounds.forEach((round,i) => {
      const title = document.createElement('strong');
      title.textContent = (i ? '第二轮 · 反证检查' : '第一轮 · 场景还原')+' · '+round.verdict;
      el('ai-results').append(title, paragraph('',round.reason));
      if (!round.valid) el('ai-results').append(paragraph('reject','引文未全部核实，请回查原文。'));
      for (const [pid,quote] of round.quotes) {
        const node = document.createElement('blockquote');
        node.textContent = pid+'　'+quote;
        el('ai-results').append(node);
      }
      el('ai-results').append(paragraph('rel',round.model+' · '+new Date(round.time).toLocaleString()));
    });
  }
  el('quote').textContent = item.span;
  el('sources').replaceChildren();
  for (const ref of (item.references || []).slice(1)) {
    el('sources').append(passageView(ref.para, ref.span, ref.context));
  }
  el('full-text').open = false;
  el('full-text').hidden = !item.context;
  const content = el('context');
  content.replaceChildren();
  if (item.context) {
    const {before,text,after,title} = item.context;
    if (title) content.append(paragraph('',title));
    if (before) content.append(paragraph('',before));
    const source = paragraph('main-quote',text);
    const start = text.indexOf(item.span);
    if (start >= 0 && item.span) {
      const highlight = document.createElement('mark');
      highlight.textContent = item.span;
      source.replaceChildren(text.slice(0,start),highlight,text.slice(start+item.span.length));
    }
    content.append(source);
    if (after) content.append(paragraph('',after));
  }
  el('note').value = item.note || '';
  el('note').readOnly = item.status !== 'pending';
  el('actions').hidden = item.status !== 'pending';
  changeButtons();
}
async function select(id) {
  const ticket = ++revision;
  current = null;
  el('item').hidden = true;
  el('empty').hidden = false;
  el('empty').textContent = id ? '正在读取原文…' : '当前筛选没有候选关系。';
  queue.value = id || '';
  changeButtons();
  if (!id) return;
  try {
    const data = await request('/'+encodeURIComponent(id));
    if (ticket === revision) render(data);
  } catch (error) {
    if (ticket === revision) el('empty').textContent = error.message;
  }
}
function filter(preferred = '', fallback = 0) {
  const name = person.value.trim().normalize('NFKC');
  const matching = items.filter(item => (!book.value || item.book === book.value) &&
    (!el('ai').value || (item.ai_suggestion && (el('ai').value==='all' || item.ai_suggestion===el('ai').value))) &&
    (!el('origin').value || [item.origin,item.scope,item.phase].includes(el('origin').value) ||
     (el('origin').value === 'full' && item.extract_run)) &&
    (!name || item.head_name.includes(name) || item.tail_name.includes(name)));
  visible = matching.filter(item => !status.value || item.status === status.value);
  queue.replaceChildren(...visible.map(item =>
    new Option(item.head_name+' · '+item.label+' · '+item.tail_name,item.id)));
  const counts = Object.fromEntries(Object.keys(groups).map(key => [key,matching.filter(item => item.status === key).length]));
  el('totals').textContent = Object.entries(groups).map(([key,label]) => counts[key]+' 条'+label).join(' · ');
  return select(visible.find(item => item.id === preferred)?.id ||
    visible[Math.min(fallback,visible.length-1)]?.id);
}
function move(offset, wrap = false) {
  const index = visible.findIndex(item => item.id === queue.value);
  const target = index+offset;
  feedback('');
  select(visible[wrap ? (target+visible.length)%visible.length : target]?.id);
}
async function decide(decision) {
  if (busy || !current || current.status !== 'pending') return;
  busy = true;
  changeButtons();
  feedback('');
  const id = current.id;
  const index = visible.findIndex(item => item.id === id);
  try {
    const result = await request('/'+id,{status:decision,note:el('note').value});
    const row = items.find(item => item.id === id);
    row.status = result.status;
    delete row.ai_suggestion;
    await filter(status.value ? '' : id,index);
    feedback(decision === 'approved' ? '已确认，关系已写入 Neo4j。' : '已驳回。');
  } catch (error) {
    feedback(error.message,true);
  } finally {
    busy = false;
    changeButtons();
  }
}
for (const selectBox of [book,status,el('origin'),el('ai')]) selectBox.addEventListener('change',() => {feedback(''); filter();});
person.addEventListener('input',() => {feedback(''); filter();});
queue.addEventListener('change',() => {feedback(''); select(queue.value);});
el('prev').addEventListener('click',() => move(-1));
el('next').addEventListener('click',() => move(1));
el('skip').addEventListener('click',() => move(1,true));
el('approve').addEventListener('click',() => decide('approved'));
el('reject').addEventListener('click',() => decide('rejected'));
changeButtons();
request('?summary=1').then(data => {
  items = data.items;
  const params = new URLSearchParams(location.search);
  const id = params.get('id');
  const found = items.find(item => item.id === id);
  if (found) {
    status.value = found.status;
    book.value = found.book;
  } else {
    if (['all','建议通过','建议驳回','人工复核'].includes(params.get('ai'))) el('ai').value = params.get('ai');
    if (['full','read','check'].includes(params.get('origin'))) el('origin').value = params.get('origin');
    book.value = params.get('book') || '';
    person.value = params.get('person') || '';
  }
  return filter(id);
}).catch(error => {
  el('totals').textContent = '审查队列暂不可用';
  feedback(error.message,true);
});

function passageView(label, quote, passage, position) {
  const section = document.createElement('details');
  const summary = document.createElement('summary');
  summary.textContent = label + '　' + quote.slice(0,70);
  section.append(summary);
  if (!passage) {
    section.append(paragraph('', '对应原文缺失'));
    return section;
  }
  const {before,text,after} = passage;
  if (before) section.append(paragraph('',before));
  const line = paragraph('main-quote',text);
  const start = position === undefined ? text.indexOf(quote) : position;
  if (start >= 0) {
    const mark = document.createElement('mark');
    mark.textContent = quote;
    line.replaceChildren(text.slice(0,start),mark,text.slice(start+quote.length));
  }
  section.append(line);
  if (after) section.append(paragraph('',after));
  return section;
}

let pageOffset = 0, lookupRevision = 0;
async function lookup(offset = 0, id = '') {
  const revision = ++lookupRevision;
  const params = new URLSearchParams({q:el('term').value,book:book.value,offset,id});
  el('hit-count').textContent = '检索中…';
  el('results').replaceChildren();
  try {
    const data = await request('/index?' + params);
    if (revision !== lookupRevision) return;
    pageOffset = offset;
    el('matches').replaceChildren(...data.choices.map(n =>
      new Option('《'+n.book+'》'+n.name+' ('+n.total+')',n.id)));
    el('matches').value = data.id;
    el('back-page').disabled = !offset;
    el('next-page').disabled = offset+data.rows.length >= data.total;
    el('hit-count').textContent = data.total
      ? '第 '+(offset+1)+'–'+(offset+data.rows.length)+' 处，共 '+data.total+' 处（按段和回目去重）'
      : '没有匹配的原文。';
    for (const row of data.rows) {
      const label = row.para + (row.ambiguous ? '（同名待辨）' : '');
      el('results').append(passageView(label,row.term,row,row.position));
    }
  } catch (error) {
    if (revision === lookupRevision) el('hit-count').textContent = error.message;
  }
}
el('lookup-form').addEventListener('submit',event => {event.preventDefault(); lookup();});
el('matches').onchange = () => lookup(0,el('matches').value);
el('back-page').onclick = () => lookup(Math.max(0,pageOffset-15),el('matches').value);
el('next-page').onclick = () => lookup(pageOffset+15,el('matches').value);
book.addEventListener('change',()=>{if (el('lookup').open) lookup();});
el('lookup').ontoggle = async () => {
  if (!el('lookup').open) return;
  lookup();
  try {
    const data = await request('/patrol');
    const info = el('audit-info');
    el('audit-list').replaceChildren();
    if (!data.time) { info.textContent = '暂无巡检记录'; return; }
    info.textContent = new Date(data.time).toLocaleString()+' 巡检了 '+data.chapters+' 回、'+
      data.paragraphs+' 段、'+data.persons+' 个人物。以下线索供核查。';
    for (const [field,label] of [['sparse','多次出现、关系较少的人物'],['events','参与者不足两人的事件'],
      ['gaps','缺少事实出处的章回'],['pairs','多次同段出现、缺少直接关系的人物']]) {
      const group = document.createElement('details');
      const summary = document.createElement('summary');
      summary.textContent = label+'（'+data[field].length+'）';
      group.append(summary);
      group.ontoggle = () => {
        if (group.open && group.childElementCount === 1) {
          group.append(paragraph('',data[field].map(v=>Array.isArray(v) ?
            v[0]+' 与 '+v[1]+'（'+v[2]+'段）' : v).join('、')));
        }
      };
      el('audit-list').append(group);
    }
  } catch (error) { el('audit-info').textContent = error.message; }
};
