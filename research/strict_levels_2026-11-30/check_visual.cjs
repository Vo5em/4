// Functional smoke check of the self-contained chart and filter JavaScript.
// It uses a minimal DOM; browser rasterisation is not asserted by this test.
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const doc=fs.readFileSync(__dirname+'/visual_review.html','utf8');
const script=doc.match(/<script>([\s\S]*?)<\/script>/)[1];
const elements=new Map();
function element(id){if(!elements.has(id))elements.set(id,{value:'',checked:false,innerHTML:'',textContent:'',dataset:{},append(){},getBoundingClientRect(){return {left:0,width:1180}},setPointerCapture(){}});return elements.get(id)}
const context=vm.createContext({document:{getElementById:element,createElement:()=>({}),querySelectorAll:()=>[]},console,Math,Date,JSON,Set});
vm.runInContext(script,context);
assert.equal(vm.runInContext('cases.length',context),80);
assert(element('chart').innerHTML.includes('<svg'));
assert(element('title').textContent.includes('#49460'));
const initial=element('chart').innerHTML;
element('time').value=Number(element('time').value)+3;
vm.runInContext('draw()',context);assert.notEqual(initial,element('chart').innerHTML);
element('future').checked=true;vm.runInContext('draw()',context);
element('pair').value='APTUSDT';vm.runInContext('filter()',context);
assert(vm.runInContext('shown.every(c=>c.symbol==="APTUSDT")',context));
vm.runInContext('choose(cases.find(c=>c.model==="C"))',context);
assert(element('chart').innerHTML.includes('level'));
fs.writeFileSync(__dirname+'/interactive_svg_smoke.svg',element('chart').innerHTML);
const rows={passed:true,cases:80,checks:['chart initialization','APT49460 selected first','knowledge cutoff changes plot','future toggle renders','pair filter','C chart selection'],limitation:'Minimal-DOM functional check; not an automated browser screenshot test'};
fs.writeFileSync(__dirname+'/interactive_validation.json',JSON.stringify(rows,null,2));console.log(JSON.stringify(rows));
