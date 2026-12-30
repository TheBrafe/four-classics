const el = id => document.getElementById(id);
const relationshipPage = location.pathname.endsWith('/relationships');
const resource = relationshipPage ? 'relationships' : 'nodes';
const endpoint = '/api/manage/' + resource;
const pageSize = 18;
const book = el('book'), type = el('filter-type'), state = el('filter-state'), search = el('search');
const searchOther = el('search-other');
const kind = el('kind'), rel = el('rel'), head = el('head'), tail = el('tail');
const nodeForm = el('node-form'), edgeForm = el('edge-form');
let model = {nodes:[],edges:[],types:{},relations:{}};
let nodes = new Map(), selected = null, page = 0, busy = false, loadVersion = 0;

function addOption(select, label, value) {
  select.add(new Option(label, value));
}
function options(select, list, first) {
  select.replaceChildren();
  if (first) addOption(select, first, '');
  list.forEach(([value,label]) => addOption(select,label,value));
}
function notice(message, error = false) {
  el('feedback').textContent = message;
  el('feedback').classList.toggle('error', error);
}
async function request(path, data) {
  const response = await fetch(path, data ? {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data),
  } : undefined);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '操作失败，请重试。');
  return result;
}
function normalized(value) {
  return value.toLowerCase().normalize('NFKC').replace(/\s/g,'');
}
function recordKey(row) {
  return relationshipPage ? [row.head,row.rel,row.tail].join('/') : row.id;
}
function contains(node, keyword) {
  return [node.name,...node.aliases].some(value => normalized(value).includes(keyword));
}
function filteredRows() {
  const word = normalized(search.value);
  const other = normalized(searchOther.value);
  return (relationshipPage ? model.edges : model.nodes).filter(row => {
    const inactive = relationshipPage ? row.withdrawn : row.archived;
    if (state.value !== '' && inactive !== (state.value === 'inactive')) return false;
    if (relationshipPage) {
      const [a,b] = [nodes.get(row.head), nodes.get(row.tail)];
      if (!a || !b || type.value && row.rel !== type.value) return false;
      if (other) return contains(a, word) && contains(b, other) || contains(b, word) && contains(a, other);
      return !word || contains(a,word) || contains(b,word) || model.relations[row.rel][0].includes(word);
    }
    return (!type.value || row.kind === type.value) && (!word || contains(row,word));
  }).sort((a,b) => relationshipPage ?
    nodes.get(a.head).name.localeCompare(nodes.get(b.head).name,'zh-CN') || a.chapter-b.chapter :
    a.name.localeCompare(b.name,'zh-CN'));
}
function cell(row, value) {
  const td = row.insertCell();
  td.textContent = value;
  return td;
}
function renderRows() {
  const visible = filteredRows();
  const pages = Math.max(1, Math.ceil(visible.length/pageSize));
  page = Math.min(page,pages-1);
  el('count').textContent = visible.length + ' 条 · ' + (page+1) + ' / ' + pages + ' 页';
  el('prev').disabled = busy || page === 0;
  el('next').disabled = busy || page+1 === pages;
  const rows = el('rows');
  rows.replaceChildren();
  if (!visible.length) {
    cell(rows.insertRow(), '没有符合筛选条件的记录。').colSpan = 4;
    return;
  }
  for (const entry of visible.slice(page*pageSize,(page+1)*pageSize)) {
    const row = rows.insertRow();
    row.dataset.selected = String(selected && recordKey(entry) === recordKey(selected));
    if (relationshipPage) {
      const rule = model.relations[entry.rel];
      cell(row, nodes.get(entry.head).name+' '+(rule[3] ? '↔' : '→')+' '+nodes.get(entry.tail).name);
      cell(row, rule[0]);
      cell(row, entry.withdrawn ? '已撤下' : '第 '+entry.chapter+' 回');
    } else {
      cell(row, entry.name);
      cell(row, model.types[entry.kind]);
      cell(row, entry.archived ? '已归档' : String(entry.facts));
    }
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = '打开';
    button.setAttribute('aria-label', '打开'+row.cells[0].textContent);
    button.disabled = busy;
    button.addEventListener('click', () => openEditor(entry));
    cell(row,'').append(button);
  }
}
function endpoints(select, typeName, value) {
  const choices = model.nodes.filter(n => !n.archived && n.kind === typeName);
  choices.sort((a,b) => a.name.localeCompare(b.name,'zh-CN'));
  options(select, choices.map(n => [n.id,n.name]),'请选择');
  select.value = value || '';
}
function updateEndpoints(a = head.value, b = tail.value) {
  const rule = model.relations[rel.value];
  endpoints(head, rule?.[1], a);
  endpoints(tail, rule?.[2], b);
  el('hint').textContent = rule?.[3] ? '双向关系 · 选定双方并填写原文。' : '从起点指向终点 · 引文须逐字对应原文。';
}
function openEditor(entry, adding = false) {
  selected = entry;
  const visible = Boolean(entry || adding);
  el('edit-title').textContent = entry ? (relationshipPage ? '编辑关系' : '编辑节点') :
    adding ? (relationshipPage ? '新增关系' : '新增节点') : '选择记录';
  el('hint').textContent = visible ? '' : '从列表打开一条记录，或点击新增。';
  nodeForm.hidden = relationshipPage || !visible;
  edgeForm.hidden = !relationshipPage || !visible;
  if (visible && relationshipPage) {
    rel.value = entry?.rel || '';
    updateEndpoints(entry?.head || '',entry?.tail || '');
    el('chapter').value = entry?.chapter || '';
    el('para').value = entry?.para || '';
    el('span').value = entry?.span || '';
    el('withdraw').hidden = !entry || entry.withdrawn;
    el('flag').hidden = !entry || entry.withdrawn;
    el('save-edge').textContent = entry?.withdrawn ? '恢复关系' : '保存关系';
  } else if (visible) {
    options(kind,Object.entries(model.types).filter(([value]) => entry || value !== 'Chapter'),'请选择');
    kind.value = entry?.kind || (type.value && type.value !== 'Chapter' ? type.value : 'Person');
    kind.disabled = Boolean(entry);
    el('name').value = entry?.name || '';
    el('aliases').value = entry?.aliases.join('、') || '';
    el('node-title').value = entry?.title || '';
    el('chapter-title').hidden = entry?.kind !== 'Chapter';
    el('archive').hidden = !entry || entry.kind === 'Chapter';
    el('archive').textContent = entry?.archived ? '恢复节点' : '归档节点';
    if (entry?.archived) el('hint').textContent = '恢复后，节点和原有关联会重新显示。';
  }
  renderRows();
}
function setBusy(value) {
  busy = value;
  for (const input of [book,type,state,search,searchOther,el('add'), ...document.querySelectorAll('form input,form select,form textarea,form button')]) {
    input.disabled = value || (input === kind && Boolean(selected));
  }
  renderRows();
}
async function load(keepKey, filterChange = false) {
  const version = ++loadVersion;
  setBusy(true);
  try {
    const data = await request(endpoint+'?book='+encodeURIComponent(book.value));
    if (version !== loadVersion) return;
    model = data;
    nodes = new Map(data.nodes.map(row => [row.id,row]));
    const typeValue = type.value, relationValue = rel.value;
    const types = Object.entries(relationshipPage ? data.relations : data.types)
      .map(([key,value]) => [key,relationshipPage ? value[0] : value]);
    options(type,types,'全部类型');
    if (typeValue) type.value = typeValue;
    options(rel,types,'请选择');
    if (relationValue) rel.value = relationValue;
    if (filterChange) page = 0;
    let entry = (relationshipPage ? model.edges : model.nodes).find(row => recordKey(row) === keepKey);
    if (entry && !filteredRows().includes(entry)) state.value = '';
    if (entry) {
      const index = filteredRows().indexOf(entry);
      if (index >= 0) page = Math.floor(index/pageSize);
    }
    openEditor(entry);
  } catch (error) {
    if (version === loadVersion) notice(error.message,true);
  } finally {
    if (version === loadVersion) setBusy(false);
  }
}
async function save(action, payload, key, message) {
  setBusy(true);
  notice('');
  try {
    const result = await request(endpoint+'/'+action,payload);
    notice(message);
    await load(key || result.id);
  } catch (error) {
    notice(error.message,true);
  } finally {
    setBusy(false);
  }
}
function activeEdge() {
  const {head,rel,tail} = selected;
  return {head,rel,tail};
}
const label = relationshipPage ? '知识关系管理' : '知识节点管理';
document.title = label;
el('title').textContent = label;
el(relationshipPage ? 'edge-link' : 'node-link').setAttribute('aria-current','page');
el('add').textContent = relationshipPage ? '新增关系' : '新增节点';
search.placeholder = relationshipPage ? '人物、节点或关系' : '正名或别名';
el('other-search').hidden = !relationshipPage;
options(state,[['active','生效中'],['inactive',relationshipPage ? '已撤下' : '已归档']], '全部状态');
state.value = 'active';
for (const label of relationshipPage ? ['节点','关系','出处','操作'] : ['名称','类型','直接关系','操作']) {
  const th = document.createElement('th');
  th.scope = 'col';
  th.textContent = label;
  el('columns').append(th);
}
book.addEventListener('change', () => { notice(''); load(null,true); });
type.addEventListener('change', () => { page=0; renderRows(); });
state.addEventListener('change', () => { page=0; renderRows(); });
search.addEventListener('input', () => { page=0; renderRows(); });
searchOther.addEventListener('input', () => { page=0; renderRows(); });
el('prev').addEventListener('click', () => { page--; renderRows(); });
el('next').addEventListener('click', () => { page++; renderRows(); });
el('add').addEventListener('click', () => {
  notice('');
  openEditor(null,true);
  (relationshipPage ? rel : el('name')).focus();
});
rel.addEventListener('change', () => updateEndpoints());
nodeForm.addEventListener('submit', event => {
  event.preventDefault();
  save('save',{id:selected?.id || '',book:book.value,kind:kind.value,name:el('name').value,
    aliases:el('aliases').value.split(/[、,，;；\n]/).map(value => value.trim()).filter(Boolean),
    title:el('node-title').value},selected?.id,'节点已保存。');
});
el('archive').addEventListener('click', () => {
  const archived = !selected.archived;
  if (archived && !window.confirm('归档「'+selected.name+'」？节点和关联会从图谱隐藏，可随时恢复。')) return;
  save('archive',{id:selected.id,archived},selected.id,archived ? '节点已归档。' : '节点已恢复。');
});
edgeForm.addEventListener('submit', event => {
  event.preventDefault();
  const ends = model.relations[rel.value][3] ? [head.value,tail.value].sort() : [head.value,tail.value];
  save('save',{book:book.value,head:head.value,rel:rel.value,tail:tail.value,chapter:Number(el('chapter').value),
    para:el('para').value.trim(),span:el('span').value.trim(),original:selected?.withdrawn || !selected ? null : activeEdge()},
    [ends[0],rel.value,ends[1]].join('/'),selected?.withdrawn ? '关系已恢复。' : '关系已保存。');
});
el('withdraw').addEventListener('click', () => {
  if (window.confirm('撤下这条关系？可从「已撤下」恢复。')) {
    save('withdraw',activeEdge(),recordKey(selected),'关系已撤下。');
  }
});
el('flag').addEventListener('click', async () => {
  setBusy(true);
  try {
    const result = await request('/api/review/flag',activeEdge());
    location.assign('/review?id='+encodeURIComponent(result.id));
  } catch (error) {
    notice(error.message,true);
    setBusy(false);
  }
});
load(null,true);
