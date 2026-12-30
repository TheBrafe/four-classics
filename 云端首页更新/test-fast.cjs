const fs=require('fs'),assert=require('assert'),vm=require('vm')
const html=fs.readFileSync('index-fast.html','utf8'),js=fs.readFileSync('graph-fast.js','utf8')+'\n'+html.split('<script>')[1].split('</script>')[0]
const empty=()=>{},el=()=>({value:'',checked:false,addEventListener(k,f){this[k]=f},replaceChildren:empty,setAttribute:empty,append:empty,style:{setProperty:empty}})
async function check(pathname,count,unavailable=false){
 let ui={},calls=[],physics,styles
 const get=id=>ui[id]??=el()
 const fake={clear:empty,add:empty}
 class Neo {network={on:empty,stopSimulation:empty,startSimulation:empty,unselectAll:empty,setOptions(o){physics=o.physics.enabled},fit:empty};nodes={clear:empty,add(a){styles=a}};edges=fake;registerOnEvent(k,f){this[k]=f}render(){this.completed()}}
 const fetch=async(url,{signal}={})=>{
 calls.push(url)
 if(url.includes('stats'))return {ok:!unavailable,json:()=>[
  {book:'XIYOU',nodes:229,edges:1522,facts:280},
  {book:'SANGUO',nodes:386,edges:2704,facts:692},
  {book:'HLM',nodes:342,edges:3285,facts:445},
  {book:'SHUIHU',nodes:468,edges:5589,facts:1583}
 ]}
 let nodes=[],edges=[],focus=[],pages={}
 for(let i=0;i<(count===12?4:1);i++){
 let root='r'+i;focus.push(root);nodes.push({id:root,name:root,book:i,kind:'Person'});pages[root]={seen:14,total:30}
 for(let j=0;j<(url.includes('/graph/')?260:14);j++){
 let id=root+'-'+j;nodes.push({id,name:id,book:i,kind:'Person'});edges.push({head:root,tail:id,rel:'KIN'})}}
 return {ok:true,json:()=>({nodes,edges,focus,pages})}
 }
 const ctx=vm.createContext({document:{getElementById:get,createElement:el,querySelectorAll:()=>[]},location:{pathname,search:''},NeoVis:{default:Neo},fetch,URLSearchParams,AbortController,setTimeout,clearTimeout,Option:class{}})
 vm.runInContext(js,ctx)
 await new Promise(r=>setImmediate(r))
 const size=()=>vm.runInContext('graph.edges.size',ctx)
 assert.equal(size(),count);assert(!calls.some(x=>x.includes('/graph/')))
 assert.equal(calls.filter(x=>x==='/api/stats').length,1)
 assert(!html.match(/<header>[\s\S]*?<\/header>/)[0].includes('事实关系'))
 if(unavailable){assert.equal(get('total-edges').textContent,undefined);return}
 assert.deepStrictEqual(['edges','facts','mentions','nodes'].map(k=>get('total-'+k).textContent),['13,100','3,000','10,100','1,425'])
 assert.equal(get('stats').hidden,false)
 if(pathname.includes('baoyu'))return
 await get('load-full').click();assert(size()>160);assert.equal(physics,false);assert(styles.every(n=>isFinite(n.x)&&isFinite(n.y)))
 get('load-full').click();get('reset-view').click();await new Promise(r=>setImmediate(r));assert.equal(size(),count);assert(physics)
 console.log(pathname,count,'OK')
}
(async()=>{for(let p of ['/','/neo4j/all','/neo4j/HLM','/people/baoyu'])await check(p,p.endsWith('all')||p==='/'?12:8)
 await check('/',12,true); console.log('Stats and unavailable stats OK')})()
