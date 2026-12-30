const NODE_STYLES = {
  Person: ['#83d5b0', '人物'], Event: ['#ecb985', '事件'], Place: ['#8bb9ef', '地点'],
  Artifact: ['#cba8eb', '物品'], Faction: ['#eb999e', '势力'], Chapter: ['#b0c3bc', '章回'],
};
const symmetricEdges = new Set(['SPOUSE', 'SIBLING', 'SWORN_BROTHER', 'COUSIN', 'KIN', 'CLASSMATE', 'CONFIDANT']);
const edgeKey = edge => [edge.head, edge.rel, edge.tail].join('|');

class Neo4jGraph {
  constructor(element, onPick, {timeline = false} = {}) {
    this.element = element;
    this.onPick = onPick;
    this.timeline = timeline;
    this.nodes = new Map();
    this.edges = new Map();
    this.selection = null;
    this.focus = new Set();
    this.dimmed = new Set();
    this.network = null;
    this.viz = new NeoVis.default({
      containerId: element.id,
      dataFunction: () => [],
      visConfig: {
        autoResize: true,
        layout: {randomSeed: 32, improvedLayout: false},
        interaction: {dragNodes: !timeline, dragView: true, zoomView: true,
          hover: true, hoverConnectedEdges: true, multiselect: false,
          hideEdgesOnDrag: !timeline, hideEdgesOnZoom: !timeline},
        nodes: {shape: 'dot', borderWidth: 1.4, borderWidthSelected: 2.6,
          font: {face: 'Microsoft YaHei UI, sans-serif', size: 14,
            color: '#edf2ed', strokeWidth: 3, strokeColor: '#14252b'}},
        edges: {arrows: {to: {enabled: true, scaleFactor: .55}},
          smooth: {enabled: true, type: 'continuous', roundness: .19},
          width: .85, font: {size: 11, color: '#dce9e0', strokeWidth: 3, strokeColor: '#14252b'},
          color: {color: '#8baaa798', highlight: '#aad9c7', hover: '#c5ecd8', inherit: false}},
        physics: this.physics(0),
      },
    });
    this.viz.registerOnEvent('completed', () => {
      this.network = this.viz.network;
      this.network.on('click', ({nodes, edges}) => {
        if (nodes.length) {
          const node = this.nodes.get(nodes[0]);
          this.onPick(node ? {node} : null);
        } else if (edges.length) {
          const edge = this.edges.get(edges[0]);
          this.onPick(edge ? {link: {edge, source: this.nodes.get(edge.head),
            target: this.nodes.get(edge.tail)}} : null);
        } else {
          this.onPick(null);
        }
      });
      this.network.on('stabilizationIterationsDone', () => {
        if (this.fitPending) {
          this.fitPending = false;
          this.fit();
        }
      });
      this.replaceNetwork();
    });
    this.viz.registerOnEvent('error', () => {
      this.element.dispatchEvent(new Event('grapherror'));
    });
    this.viz.render();
  }

  physics(size) {
    return this.timeline || size > 160 ? {enabled: false} : {
      enabled: true, solver: 'barnesHut',
      barnesHut: {gravitationalConstant: size > 150 ? -6200 : -3300, centralGravity: .14,
        springLength: size > 150 ? 112 : 132, springConstant: .035, damping: .22, avoidOverlap: .45},
      stabilization: {enabled: true, iterations: 55, fit: true},
    };
  }

  nodeStyle(row, labeled = true) {
    const [color] = NODE_STYLES[row.kind] || NODE_STYLES.Person;
    const dim = this.dimmed.has(row.id);
    const root = this.focus.has(row.id);
    const value = {
      id: row.id, label: labeled ? row.name : '', title: row.name,
      size: row.kind === 'Chapter' ? 10 : root ? 23 : 17,
      shape: this.timeline && row.kind === 'Event' ? 'box' : 'dot',
      color: {background: dim ? '#34494b' : color, border: dim ? '#60726e' : color,
        highlight: {background: color, border: '#f6e0b0'}, hover: {background: color, border: '#f6e0b0'}},
    };
    if (this.timeline) {
      Object.assign(value, {x: row.x, y: row.y, fixed: {x: true, y: true}, physics: false,
        margin: 7, font: {size: row.kind === 'Chapter' ? 12 : 14,
          color: dim ? '#aebdb6' : '#14272e', strokeWidth: 0}});
    }
    return value;
  }

  edgeStyle(edge, labeled = true) {
    const timeline = this.timeline;
    return {
      id: edgeKey(edge), from: edge.head, to: edge.tail,
      label: labeled ? edge.label : '',
      arrows: {to: {enabled: !symmetricEdges.has(edge.rel), scaleFactor: timeline ? .43 : .55}},
      smooth: timeline ? false : {enabled: true, type: 'continuous', roundness: .19},
      width: edge.rel === 'NEXT_EVENT' ? 1.8 : .85,
      dashes: edge.rel === 'EVENT_AT_CHAPTER',
      color: timeline ? {color: edge.rel === 'NEXT_EVENT' ? '#e3bd87' : '#648b85',
        highlight: '#f3d097', hover: '#f3d097', inherit: false} : undefined,
    };
  }

  styledEdges() {
    const groups = new Map();
    for (const edge of this.edges.values()) {
      const pair = [edge.head, edge.tail].sort().join('|');
      if (!groups.has(pair)) groups.set(pair, []);
      groups.get(pair).push(edge);
    }
    const labels = this.edges.size <= 36;
    return [...groups.values()].flatMap(group => group.map((edge, index) => {
      const style = this.edgeStyle(edge, labels);
      if (!this.timeline && group.length > 1) {
        const side = (index % 2 === 0) === (edge.head < edge.tail);
        style.smooth = {enabled: true, type: side ? 'curvedCW' : 'curvedCCW',
          roundness: .25 + .12 * Math.floor(index / 2)};
      }
      return style;
    }));
  }

  reset(data) {
    this.nodes = new Map(data.nodes.map(row => [row.id, row]));
    this.edges = new Map(data.edges.map(row => [edgeKey(row), row]));
    this.focus = new Set(data.focus || []);
    this.selection = null;
    this.dimmed.clear();
    this.replaceNetwork();
  }

  groupedNodes() {
    const books = [...new Set([...this.nodes.values()].map(n=>n.book))].sort();
    const counts = new Map(), degree = new Map();
    for (const e of this.edges.values()) for (const id of [e.head,e.tail])
      degree.set(id,(degree.get(id)||0)+1);
    const rows = [...this.nodes.values()].sort((a,b)=>(degree.get(b.id)||0)-(degree.get(a.id)||0));
    const gap = 160*Math.sqrt(rows.length);
    return rows.map(n=>{
      const i = counts.get(n.book)||0, b = books.indexOf(n.book);
      counts.set(n.book,i+1);
      const r = 78*Math.sqrt(i), angle = i*2.399963;
      return {...this.nodeStyle(n,i<20), x:(b%2)*gap+r*Math.cos(angle),
        y:Math.floor(b/2)*gap+r*Math.sin(angle)};
    });
  }

  replaceNetwork() {
    if (!this.network) return;
    const grouped = !this.timeline && this.nodes.size > 160;
    this.fitPending = this.nodes.size > 0 && !this.timeline && !grouped;
    this.network.stopSimulation();
    this.network.unselectAll();
    this.network.setOptions({physics: this.physics(this.nodes.size)});
    this.viz.edges.clear();
    this.viz.nodes.clear();
    this.viz.nodes.add(grouped ? this.groupedNodes() : [...this.nodes.values()].map(row => this.nodeStyle(row)));
    this.viz.edges.add(this.styledEdges());
    if (grouped) this.network.fit({animation:false});
    else if (this.nodes.size && !this.timeline) this.network.startSimulation();
    if (this.nodes.size && this.timeline) this.fit();
  }

  merge(data) {
    const added = [], links = [];
    for (const node of data.nodes) {
      if (this.nodes.has(node.id)) continue;
      this.nodes.set(node.id,node);
      added.push(node);
    }
    for (const edge of data.edges) {
      const key = edgeKey(edge);
      if (this.edges.has(key)) continue;
      this.edges.set(key,edge);
      links.push(edge);
    }
    if (!this.network) return;
    if (!this.timeline && this.nodes.size > 160) {
      this.replaceNetwork();
      this.setSelection(this.selection);
      return;
    }
    this.viz.nodes.add(added.map(row => this.nodeStyle(row)));
    if (links.length) this.viz.edges.update(this.styledEdges());
    if (links.length) this.network.startSimulation();
  }

  setSelection(selection, center = false) {
    this.selection = selection;
    if (!this.network) return;
    if (selection?.node) {
      this.network.selectNodes([selection.node.id], true);
      if (center) this.centerOn(selection.node.id);
    } else if (selection?.link) {
      this.network.selectEdges([edgeKey(selection.link.edge)]);
    } else {
      this.network.unselectAll();
    }
  }

  centerOn(id) {
    if (!this.network) return;
    const scale = Math.max(.7, this.network.getScale());
    this.network.focus(id,{scale, animation:{duration:260,easingFunction:'easeInOutQuad'}});
  }

  fit() {
    if (this.nodes.size) this.network?.fit({animation:{duration:240,easingFunction:'easeInOutQuad'}});
  }

  zoomAt(factor) {
    if (this.network) this.network.moveTo({scale: Math.max(.015, Math.min(4, this.network.getScale()*factor))});
  }

  highlight(ids) {
    this.dimmed = new Set(ids ? [...this.nodes.keys()].filter(id => !ids.has(id)) : []);
    if (this.network) this.viz.nodes.update([...this.nodes.values()].map(row => this.nodeStyle(row)));
  }
}
