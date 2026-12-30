const el = id => document.getElementById(id);
const book = location.pathname.split('/').filter(Boolean).at(-1);
const search = el('search'), person = el('person'), chapterSelect = el('chapter');
const detail = el('detail-body'), previous = el('prev'), next = el('next');
const state = {data: null, columns: new Map(), cards: [], byId: new Map(),
  selected: null, matches: [], current: -1};
const graph = new Neo4jGraph(el('event-graph'), selection => {
  if (selection?.node?.kind === 'Chapter') showChapter(selection.node.chapter);
  else if (selection?.node) showEvent(state.byId.get(selection.node.id));
  else if (selection?.link) {
    const first = state.byId.get(selection.link.edge.tail) || state.byId.get(selection.link.edge.head);
    if (first) showEvent(first);
  }
}, {timeline: true});
document.body.dataset.book = book;
el('native-facts').href = '/neo4j/' + encodeURIComponent(book);
el('native-all').href = '/neo4j/' + encodeURIComponent(book) + '?chapters=1';
for (const link of document.querySelectorAll('.book-nav a')) {
  if (link.pathname === location.pathname) link.setAttribute('aria-current', 'page');
}

const normalize = value => value.normalize('NFKC').toLowerCase().replace(/\s+/g, '');
const label = chapter => '第' + chapter + '回';
function element(tag, name, text) {
  const node = document.createElement(tag);
  if (name) node.className = name;
  if (text) node.textContent = text;
  return node;
}
function block(title, contents) {
  const node = element('section');
  node.append(element('p', 'detail-label', title), contents);
  return node;
}
function locationHint(chapter, evidence) {
  const place = evidence.para?.endsWith('-TITLE') ? '回目' : evidence.para;
  return label(chapter) + (place ? ' · ' + place : '');
}

function makeGraph(data) {
  const byChapter = new Map(data.chapters.map(chapter => [chapter.chapter, []]));
  const people = new Map();
  const unplaced = [];
  for (const event of data.events) {
    if (!event.chapters.length) unplaced.push(event.name);
    for (const [id, name] of Object.entries(event.people)) people.set(id, name);
    for (const occurrence of event.chapters) byChapter.get(occurrence.chapter)?.push({event, occurrence});
  }
  state.data = data;
  el('page-title').textContent = data.title + ' · 事件链';
  document.title = data.title + '事件链 · 四大名著知识图谱';
  if (unplaced.length) {
    el('unplaced').textContent = '待定位回次 · ' + unplaced.join('、');
    el('unplaced').hidden = false;
  }
  const nodes = [], edges = [];
  let previousChapter = null, previousEvent = null;
  for (const chapter of data.chapters) {
    const entries = byChapter.get(chapter.chapter);
    const order = ({event, occurrence}) => {
      if (occurrence.quotes.length) return chapter.title.indexOf(occurrence.quotes[0]);
      const source = event.evidence.find(item => item.chapter === chapter.chapter)?.para;
      return 1000 + (Number(source?.split('-').at(-1)) || 0);
    };
    entries.sort((a,b) => order(a)-order(b) || a.event.name.localeCompare(b.event.name,'zh-CN'));
    const slot = chapter.chapter - 1, row = Math.floor(slot/15), column = slot%15;
    const x = (row%2 ? 14-column : column)*205, y = row*350;
    const id = 'chapter-'+chapter.chapter;
    nodes.push({id, name:label(chapter.chapter), kind:'Chapter', chapter:chapter.chapter, x, y});
    if (previousChapter) edges.push({head:previousChapter,tail:id,rel:'NEXT_CHAPTER'});
    previousChapter = id;
    state.columns.set(chapter.chapter,{chapter,id,size:entries.length});
    for (const [index, {event, occurrence}] of entries.entries()) {
      const nodeId = event.id + '@' + chapter.chapter;
      nodes.push({id:nodeId, name:event.name, kind:'Event', x, y:y+65+index*63});
      const placement = {id:nodeId,event,occurrence,chapter:chapter.chapter,
        haystack:normalize([event.name,...event.aliases,chapter.title,...occurrence.quotes].join(' '))};
      state.byId.set(nodeId,placement);
      state.cards.push(placement);
      edges.push({head:id,tail:nodeId,rel:'EVENT_AT_CHAPTER'});
      if (previousEvent) edges.push({head:previousEvent,tail:nodeId,rel:'NEXT_EVENT'});
      previousEvent = nodeId;
    }
    chapterSelect.add(new Option(label(chapter.chapter),chapter.chapter));
  }
  for (const [id,name] of [...people].sort((a,b) => a[1].localeCompare(b[1],'zh-CN'))) person.add(new Option(name,id));
  graph.reset({nodes,edges});
  el('loading').hidden = true;
  for (const id of ['search','person','chapter','zoom-out','zoom-in','fit']) el(id).disabled = false;
  updateMatches(false);
}

function select(id) {
  state.selected = id;
  graph.setSelection({node:graph.nodes.get(id)});
}

function showChapter(number) {
  const {chapter,id,size} = state.columns.get(number);
  select(id);
  el('detail-title').textContent = label(number);
  el('detail-meta').textContent = state.data.title + ' · ' + size + ' 个事件';
  detail.replaceChildren(block('回目', element('p','quote',chapter.title)));
  el('detail').scrollTop = 0;
}

function showEvent(placement) {
  const {event, occurrence, id, chapter} = placement;
  select(id);
  const index = state.matches.indexOf(placement);
  if (index >= 0) state.current = index;
  el('detail-title').textContent = event.name;
  el('detail-meta').textContent = '《'+state.data.title+'》'+label(chapter);
  const sections = [];
  const names = Object.entries(event.people);
  if (names.length) {
    const chips = element('div','chips');
    for (const [id, name] of names) {
      const button = element('button','chip',name);
      button.type = 'button';
      button.title = '查看' + name + '的事件';
      button.addEventListener('click', () => {
        person.value = id;
        updateMatches(false);
      });
      chips.append(button);
    }
    sections.push(block('参与人物', chips));
  }
  const places = Object.values(event.places);
  if (places.length) sections.push(block('地点', element('p', null, places.join('、'))));
  if (event.chapters.length > 1) {
    const chips = element('div','chips');
    for (const item of event.chapters) {
      const button = element('button','chip',label(item.chapter));
      button.type = 'button';
      button.addEventListener('click', () => {
        const target = state.cards.find(row => row.event.id === event.id && row.chapter === item.chapter);
        if (target) { showEvent(target); graph.centerOn(target.id); }
      });
      chips.append(button);
    }
    sections.push(block('相关回次', chips));
  }
  const evidence = element('div');
  for (const quote of occurrence.quotes) evidence.append(element('blockquote','quote',quote));
  const excerpts = event.evidence.filter(item => item.chapter === chapter);
  const otherExcerpts = event.evidence.filter(item => item.chapter !== chapter);
  for (const item of [...excerpts,...otherExcerpts]) {
    if (occurrence.quotes.includes(item.quote)) continue;
    const disclosure = element('details');
    const name = item.label+' · '+item.name+' · '+locationHint(item.chapter,item);
    disclosure.append(element('summary',null,name), element('blockquote','quote',item.quote));
    if (!occurrence.quotes.length && evidence.children.length === 0) disclosure.open = true;
    evidence.append(disclosure);
  }
  if (evidence.children.length) sections.push(block('原文依据',evidence));
  detail.replaceChildren(...sections);
  el('detail').scrollTop = 0;
  updateNavigation();
}


function updateNavigation() {
  previous.disabled = state.current <= 0;
  next.disabled = state.current >= state.matches.length - 1;
}
function move(offset) {
  const placement = state.matches[state.current+offset];
  if (placement) {
    showEvent(placement);
    graph.centerOn(placement.id);
  }
}
function updateMatches(reveal = true) {
  const keyword = normalize(search.value);
  const id = person.value;
  const filtering = Boolean(keyword || id);
  state.matches = state.cards.filter(({event,haystack}) =>
    (!keyword || haystack.includes(keyword)) && (!id || Object.hasOwn(event.people,id)));
  graph.highlight(filtering ? new Set([
    ...[...state.columns.values()].map(row => row.id),
    ...state.matches.map(row => row.id),
  ]) : null);
  state.current = state.matches.findIndex(row => row.id === state.selected);
  if (filtering && reveal && state.matches.length) {
    showEvent(state.matches[0]);
    graph.centerOn(state.matches[0].id);
  }
  const total = state.data.chapters.length+' 回 · '+state.data.events.length+' 个事件';
  el('metrics').textContent = total+(filtering ? ' · '+new Set(state.matches.map(item => item.event.id)).size+' 个匹配事件' : '');
  updateNavigation();
}
search.addEventListener('input',() => updateMatches());
person.addEventListener('change',() => updateMatches());
chapterSelect.addEventListener('change',() => {
  const target = Number(chapterSelect.value);
  if (target) { showChapter(target); graph.centerOn('chapter-'+target); }
});
previous.addEventListener('click',() => move(-1));
next.addEventListener('click',() => move(1));
el('zoom-out').addEventListener('click',() => graph.zoomAt(1/1.3));
el('zoom-in').addEventListener('click',() => graph.zoomAt(1.3));
el('fit').addEventListener('click',() => graph.fit());
el('fullscreen').addEventListener('click',async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await el('sheet').requestFullscreen();
  } catch {
    el('fullscreen').hidden = true;
  }
});
document.addEventListener('fullscreenchange',() => {
  el('fullscreen').textContent = document.fullscreenElement ? '退出全屏' : '全屏';
});
el('event-graph').addEventListener('grapherror',() => {
  el('loading').hidden = false;
  el('loading').textContent = '图谱渲染失败，请刷新重试。';
});
fetch('/api/events/'+encodeURIComponent(book))
  .then(response => { if (!response.ok) throw Error(); return response.json(); })
  .then(makeGraph)
  .catch(() => { el('loading').textContent = '未能读取事件链，请刷新重试。'; });
