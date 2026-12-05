// Functional chart checks with a minimal DOM; not browser rasterisation.
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const doc=fs.readFileSync(__dirname+'/catalog.html','utf8');
const script=doc.match(/<script>([\s\S]*?)<\/script>/)[1],elements=new Map();
function el(id){if(!elements.has(id))elements.set(id,{value:'',checked:false,innerHTML:'',textContent:'',dataset:{},append(){},getBoundingClientRect(){return {left:0,width:1200}},setPointerCapture(){}});return elements.get(id)}
el('interval').value='five';el('future').checked=true;
const context=vm.createContext({document:{getElementById:el,createElement:()=>({}),querySelectorAll:()=>[]},console,Math,Date,JSON,Set,URLSearchParams,location:{search:'?id=49460'}});
vm.runInContext(script,context);
assert.equal(vm.runInContext('trades.length',context),323);
assert(el('title').textContent.includes('#49460'));
assert(el('chart').innerHTML.includes('<svg'));
for(const id of vm.runInContext('trades.map(t=>t.id)',context)){
  vm.runInContext(`choose(trades.find(t=>t.id===${id}))`,context);
  for(const period of ['five','one']){
    el('interval').value=period;vm.runInContext('setup(selected.entry_ms)',context);
    assert(el('chart').innerHTML.includes('<svg'),`${id} ${period}`);
    assert(!/NaN|Infinity|undefined/.test(el('chart').innerHTML),`${id} invalid SVG`);
  }
}
el('pair').value='APTUSDT';vm.runInContext('filter()',context);
assert(vm.runInContext('shown.length>0&&shown.every(t=>t.symbol==="APTUSDT")',context));
el('pair').value='';el('search').value='49460';vm.runInContext('filter()',context);
assert.equal(vm.runInContext('shown.length',context),1);
vm.runInContext('choose(trades.find(t=>t.id===49460))',context);
el('future').checked=false;el('clockSlider').value=vm.runInContext('selected.entry_ms-1',context);vm.runInContext('draw()',context);
assert(!el('chart').innerHTML.includes('>TP '));assert(!el('chart').innerHTML.includes('>SL '));
el('clockSlider').value=vm.runInContext('selected.close_ms',context);vm.runInContext('draw()',context);
assert(el('chart').innerHTML.includes('>TP '));assert(el('chart').innerHTML.includes('>SL '));
fs.writeFileSync(__dirname+'/interactive_svg_smoke.svg',el('chart').innerHTML);
const result={passed:true,trades:323,charts_exercised:646,checks:['query ID selection','all 1m and 5m charts render finite SVG','pair and ID filters','future TP/SL hidden before Entry','TP/SL shown after Entry'],limitation:'Minimal DOM; visual QA of scientific plots performed separately'};
fs.writeFileSync(__dirname+'/interactive_validation.json',JSON.stringify(result,null,2));console.log(JSON.stringify(result));
