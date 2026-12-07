const fs=require('fs'),vm=require('vm'),assert=require('assert');
const html=fs.readFileSync(__dirname+'/conversion.html','utf8');const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];
const els={pair:{value:'BTCUSDT'},atr:{value:'50'},model:{value:'B'},calc:{textContent:''}};
for(const e of Object.values(els))e.addEventListener=()=>{};
const context=vm.createContext({document:{getElementById:id=>els[id]},Math,Number,Object});vm.runInContext(script,context);
assert(els.calc.textContent.includes('scale:'));
const refs=JSON.parse(fs.readFileSync(__dirname+'/references.json','utf8'));let cases=0;
for(const r of refs)for(const m of ['A','B','C'])for(const a of [1,r.reference/2,r.reference,r.reference*2,r.reference*10]){
 const v=vm.runInContext(`convert(rows.find(r=>r.symbol===${JSON.stringify(r.symbol)}),${a},${JSON.stringify(m)})`,context);
 const expected=m==='A'?1:m==='B'?a/r.reference:Math.min(2,Math.max(.5,a/r.reference));
 assert(Math.abs(v.scale-expected)<1e-10);assert(v.p1>0&&v.p2>0&&v.sl>0);cases++;
}
assert.equal(vm.runInContext('convert(rows[0],0,"B")',context),null);assert.equal(vm.runInContext('convert(rows[0],NaN,"C")',context),null);
els.atr.value='0';vm.runInContext('render()',context);assert(els.calc.textContent.includes('положительный'));
const result={passed:true,pairs:15,numeric_cases:cases,invalid_inputs_rejected:true,limitation:'Minimal DOM functional test, not browser visual rendering'};
fs.writeFileSync(__dirname+'/calculator_test_results.json',JSON.stringify(result,null,2));console.log(JSON.stringify(result));
