"""Build a fully local interactive candle audit; no CDN or external JavaScript."""
import html,json
from experiment import *
from audit_trades import audit_frame


def main():
    audit=read('trade_audit.json');frames={s:audit_frame(s)[0] for s in PAIRS};cases=[]
    def make(e,category,reason,trade=None):
        f=frames[e['symbol']];p=e['pivot'];a=e['available'];start=max(0,min(p-12,a-60));start=max(start,a-499);end=min(len(f),max(a+80,p+40))
        if trade and trade['db'].get('opened_at'):
            from study import ms
            entry=int(np.searchsorted(f.end_ms.to_numpy(),ms(trade['db']['opened_at']),side='right')-1);end=min(len(f),max(end,entry+32))
        raw=[[int(r.Index),int(r.ms),r.open,r.high,r.low,r.close] for r in f.iloc[start:end].itertuples()]
        model=e['model'];b=e.get('native_break_index');status='BROKEN' if b is not None else 'ACTIVE'
        markers=[{'index':i,'label':'pivot','known':a if model=='A' or trade else i} for i in e['source_pivots'] if start<=i<end]
        for k in [1,2,3]:
            if p+k<end:markers.append({'index':p+k,'label':'+'+str(k),'known':p+k})
        markers.append({'index':a,'label':'available','known':a})
        timeline=[]
        if model=='A' or trade:
            for j in range(start,end):
                lo=max(0,j-498)
                if j-lo<5:state='UNCONFIRMED'
                else:state=phase(e['price'],e['side'],f.high.iloc[lo:j+1].to_numpy(),f.low.iloc[lo:j+1].to_numpy(),f.close.iloc[lo:j+1].to_numpy())[0]
                timeline.append(state)
            if not trade:status=timeline[-1]
        else:
            for j in range(start,end):timeline.append('NOT_DEFINED' if j<p else ('CANDIDATE' if j<a else ('BROKEN' if b is not None and j>=b else 'ACTIVE')))
        if b is not None and start<=b<end:markers.append({'index':b,'label':'break','known':b})
        lines=[{'price':e['price'],'label':'level','color':'#236da0'}]
        if trade:
            lines.extend([{'price':float(trade['db']['wall_price']),'label':'STABLE wall','color':'#aa7d26'},{'price':float(trade['scenario']['point_1']),'label':'P1','color':'#885da0'},{'price':float(trade['scenario']['point_2']),'label':'P2','color':'#aa6b7a'}])
            for tr in trade.get('transition_closed_at',[]):
                from study import ms
                j=int(np.searchsorted(f.end_ms.to_numpy(),ms(tr['known_at']),side='right')-1)
                if start<=j<end:markers.append({'index':j,'label':'phase '+tr['side'],'known':j})
            if trade['db'].get('opened_at'):
                markers.append({'index':entry,'label':'entry (intrabar)','known':entry+1})
        info={k:v for k,v in e.items() if k not in ['source_pivots']}
        if trade:info={'database_facts':{k:trade['db'][k] for k in ['id','symbol','side','status','historical_level_price','historical_level_type','historical_level_status','historical_level_detected_at','wall_price','wall_size','wall_ratio','wall_level_distance_bps','created_at','opened_at','entry_fill_price','profit_usdt']},'analysis':{k:trade.get(k) for k in ['flags','transition_closed_at','hypothetical_recheck_at_entry','B_at_scenario','B_reaction_ATR14','C_exact_same_price','pivots','reconstruction_warning']}}
        case={'id':len(cases)+1,'title':(f"Trade #{trade['id']} " if trade else '')+e['symbol']+' · '+category,'symbol':e['symbol'],'model':'TRADE' if trade else model,'status':status,'category':category,'reason':reason,'candles':raw,'markers':markers,'lines':lines,'timeline':timeline,'available':a,'pivot':p,'information':clean(info),'warning':'A/TRADE timeline reclassifies the fixed saved price using rolling CLOSED candles. It is diagnostic; it does not assert that Trendln had already published this exact cluster price at every earlier time.' if model=='A' or trade else 'C/D confirmation uses only closed candles. Later outcomes are hidden until the knowledge cutoff is advanced.'}
        cases.append(case)
    for ident in audit['selected_ids']:
        tr=next(r for r in audit['rows'] if r['id']==ident);pivots=[r['index'] for r in tr['pivots']];a=tr['admission_last_closed_index'];e=row(tr['symbol'],'A',max(pivots),a,float(tr['db']['historical_level_price']),1 if tr['db']['historical_level_type']=='SUPPORT' else -1,float(frames[tr['symbol']].ATR14.iloc[a]),pivots)
        make(e,'specific_trade','; '.join(tr['flags']),tr)
    for symbol in PAIRS:
        f=frames[symbol];events=read(f'events_{symbol}.json.gz');cs=[r for r in events if r['model']=='C' and r['available']>=25920 and r['eval_complete']]
        if cs:make(cs[0],'ordinary_C','first C admission in final 30d; no outcome selection')
        got=set()
        for e in cs:
            a=e['available'];lo=a-498;arr=(f.low if e['side']==1 else f.high).iloc[lo:a+1].to_numpy();groups=clusters(arr,e['side'],lo)
            candidates=[]
            for price,pivs in groups:
                state,_,_=phase(price,e['side'],f.high.iloc[lo:a+1].to_numpy(),f.low.iloc[lo:a+1].to_numpy(),f.close.iloc[lo:a+1].to_numpy())
                if abs(price-e['price'])/e['price']*10000<=.25*e['unit']:candidates.append((state,price))
            accepted=any(state=='ACTIVE' for state,p in candidates);category='both_accept_nearby_price' if accepted else 'C_accepts_A_has_no_near_ACTIVE'
            if category not in got:
                ee=dict(e);ee['old_model_nearby_states']=candidates;ee['comparison_tolerance_VU']=.25;make(ee,category,'price comparison tolerance 0.25 pre-pivot ATR; nearby cluster is not an identical level');got.add(category)
            if len(got)==2:break
        aa=[r for r in events if r['model']=='A' and r['available']>=25920 and (r['available']-r['pivot']<3 or (r.get('formation_reaction_ATR14') is not None and r['formation_reaction_ATR14']<2))]
        if aa:make(aa[0],'A_accepts_C_rejects_source','latest source not 3 bars old or reaction <2ATR; cluster identity differs from a swing')
    cs=[e for symbol in PAIRS for e in read(f'events_{symbol}.json.gz') if e['model']=='C' and e['available']>=25920 and e['eval_complete']]
    for flag,category in [('break4h','confirmed_break_example'),('false_break4h','wick_and_reclaim_example')]:
        for e in sorted([e for e in cs if e[flag]],key=lambda e:(e['available'],e['symbol']))[:3]:make(e,category,'illustration selected by outcome; not used to estimate effect')
    write('visual_cases.json',cases)
    template=r'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Интерактивная проверка исторических уровней</title>
<style>body{font:15px/1.5 system-ui;background:#eef3f6;color:#203545;margin:0}main{max-width:1300px;margin:auto;padding:22px}section{background:white;padding:20px;border:1px solid #d6e0e7;border-radius:8px;margin:16px 0}h1{font-size:28px}select,input,button{padding:7px;margin:5px;font:inherit}label{display:inline-block}table{border-collapse:collapse;font-size:12px;width:100%}th,td{padding:8px;text-align:left;border-bottom:1px solid #ddd}th{position:sticky;top:0;background:#e6eff5}tr:hover{background:#e9f2f8;cursor:pointer}.scroll{max-height:380px;overflow:auto}svg{width:100%;height:auto;touch-action:none}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.5 monospace}.note{color:#6c4e21}a{color:#236da0}#hover{min-height:26px;font:13px monospace}#chart{min-height:350px}.controls{position:sticky;top:0;background:white;z-index:5;border-bottom:1px solid #ccc}details{margin:16px 0}</style><main>
<h1>Визуальная проверка уровней: известное тогда и последующее движение</h1><p><a href="report.html">Полный отчёт</a>. Локальный интерактивный SVG без внешних библиотек. Выберите пример в таблице. В начальном положении будущие свечи скрыты. Перемещайте «Срез знания», чтобы увидеть подтверждение и дальнейший пробой. Колесо мыши меняет масштаб, перетаскивание — время.</p>
<section><label>Пара <select id="pair"><option value="">Все</option></select></label><label>Модель <select id="model"><option value="">Все</option></select></label><label>Статус в конце показанного окна <select id="status"><option value="">Все</option></select></label><label>Причина/категория <select id="category"><option value="">Все</option></select></label><input id="search" placeholder="ID сделки или текст причины"><div class="scroll"><table><thead><tr><th>Пример</th><th>Пара</th><th>Модель</th><th>Статус</th><th>Категория</th><th>Причина</th></tr></thead><tbody id="rows"></tbody></table></div></section>
<section><h2 id="title"></h2><p class="note" id="warning"></p><div class="controls"><label>Срез знания <input type="range" id="time" style="width:320px"></label><span id="clock"></span><br><label>Свечей в окне <input type="range" id="span" min="25" style="width:220px"></label><label><input type="checkbox" id="future">Показать будущее бледным цветом</label><button id="birth">К моменту допуска</button></div><div id="chart"></div><div id="hover"></div><p>Зелёная полоса — ACTIVE, красная — BROKEN, серая — UNCONFIRMED/ещё не определён. Для A/сделок полоса — реконструкция фаз фиксированной цены; для C/D — терминальный пробой экспериментальной модели. Подписи +1/+2/+3 обозначают следующие полностью закрытые свечи после последнего исходного экстремума.</p><details open><summary>Исходные факты, три свечи каждого pivot и расчётные объяснения</summary><pre id="details"></pre></details></section>
<script>const cases=__DATA__;let selected=cases[0],shown=[],geom={};const $=id=>document.getElementById(id),esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),date=ms=>new Date(ms).toISOString().replace('T',' ').slice(0,19)+' UTC';
for(const key of ['pair','model','status','category']){const prop=key==='pair'?'symbol':key;[...new Set(cases.map(c=>c[prop]))].sort().forEach(v=>{const o=document.createElement('option');o.value=o.textContent=v;$(key).append(o)});$(key).onchange=filter} $('search').oninput=filter;
function filter(){const q=$('search').value.toLowerCase();shown=cases.filter(c=>['pair','model','status','category'].every(k=>!$(k).value||c[k==='pair'?'symbol':k]===$(k).value)&&JSON.stringify([c.title,c.reason]).toLowerCase().includes(q));$('rows').innerHTML=shown.map(c=>`<tr data-id="${c.id}"><td>${esc(c.title)}</td><td>${c.symbol}</td><td>${c.model}</td><td>${c.status}</td><td>${c.category}</td><td>${esc(c.reason)}</td></tr>`).join('');document.querySelectorAll('#rows tr').forEach(r=>r.onclick=()=>choose(cases.find(c=>c.id==r.dataset.id)))}
function choose(c){selected=c;$('title').textContent=c.title;$('warning').textContent=c.warning;$('details').textContent=JSON.stringify(c.information,null,2);$('time').min=0;$('time').max=c.candles.length-1;$('time').value=c.candles.findIndex(r=>r[0]===c.available);$('span').max=c.candles.length;$('span').value=Math.min(180,c.candles.length);$('future').checked=false;draw()}
function draw(){const c=selected,cut=+$('time').value,span=+$('span').value,forward=$('future').checked,end=forward?Math.min(c.candles.length,cut+1+Math.floor(span/3)):cut+1,start=Math.max(0,end-span),bars=c.candles.slice(start,end),W=1180,H=460,L=62,R=105,T=36,B=70,plotW=W-L-R,plotH=H-T-B;if(!bars.length)return;const vals=bars.flatMap(r=>[r[3],r[4]]).concat(c.lines.map(l=>l.price)),min=Math.min(...vals),max=Math.max(...vals),pad=(max-min)*.09||min*.001,y=p=>T+(max+pad-p)/(max-min+2*pad)*plotH,step=plotW/bars.length,x=i=>L+(i-start+.5)*step;geom={start,end,L,step,bars,c};let svg=`<svg viewBox="0 0 ${W} ${H}" id="svg">`;
for(let z=0;z<6;z++){const p=min+(max-min)*z/5;svg+=`<path d="M${L},${y(p)}H${W-R}" stroke="#e4eaf0"/><text x="${W-R+5}" y="${y(p)+4}" font-size="11">${p.toPrecision(7)}</text>`}
bars.forEach((r,k)=>{const i=start+k,fade=i>cut?.22:1,col=r[5]>=r[2]?'#2e9471':'#c25e62',xp=x(i),wid=Math.max(1,step*.65),bh=Math.max(1,Math.abs(y(r[5])-y(r[2])));svg+=`<g opacity="${fade}"><path d="M${xp},${y(r[3])}V${y(r[4])}" stroke="${col}"/><rect x="${xp-wid/2}" y="${Math.min(y(r[2]),y(r[5]))}" width="${wid}" height="${bh}" fill="${col}"/></g>`;const state=c.timeline[i],color=state==='ACTIVE'?'#78b79c':state==='BROKEN'?'#d99091':'#c3cbd2';svg+=`<rect x="${xp-step/2}" y="${H-B+15}" width="${step+0.2}" height="8" fill="${color}" opacity="${fade}"/>`});
c.lines.forEach(l=>{const known=cut+c.candles[0][0]>=c.available;svg+=`<path d="M${L},${y(l.price)}H${W-R}" stroke="${l.color}" stroke-width="1.3" stroke-dasharray="${known?'5 3':'1 5'}"/><text x="${L+4}" y="${y(l.price)-5}" font-size="11" fill="${l.color}">${esc(l.label)} ${l.price.toPrecision(8)}${known?'':' (reference, not yet admitted)'}</text>`});
c.markers.forEach((m,k)=>{const i=c.candles.findIndex(r=>r[0]===m.index),known=c.candles.findIndex(r=>r[0]===m.known);if(i<start||i>=end||(!forward&&known>cut))return;const xp=x(i),fade=known>cut?.3:1;svg+=`<g opacity="${fade}"><path d="M${xp},${T}V${H-B}" stroke="#78899a" stroke-dasharray="3 5"/><text x="${xp+2}" y="${12+(k%3)*12}" font-size="10">${esc(m.label)}</text></g>`});
const cx=x(cut);svg+=`<path d="M${cx},${T}V${H-B+25}" stroke="#183d60" stroke-width="2"/>`;[0,.25,.5,.75,1].forEach(z=>{const i=Math.min(end-1,start+Math.floor((bars.length-1)*z)),r=c.candles[i];svg+=`<text x="${x(i)}" y="${H-12}" text-anchor="middle" font-size="10">${date(r[1]).slice(5,16)}</text>`});svg+='</svg>';$('chart').innerHTML=svg;$('clock').textContent='Данные свечей известны до '+date(c.candles[cut][1]+300000);$('hover').textContent='';const el=$('svg');el.onmousemove=ev=>{const b=el.getBoundingClientRect(),px=(ev.clientX-b.left)/b.width*W,i=Math.floor((px-L)/step)+start,r=c.candles[i];if(r&&i>=start&&i<end)$('hover').textContent=`${date(r[1])} open | close known ${date(r[1]+300000)} | O ${r[2]} H ${r[3]} L ${r[4]} C ${r[5]} | ${i>cut?'FUTURE':'KNOWN'}`};el.onwheel=ev=>{ev.preventDefault();$('span').value=Math.max(25,Math.min(c.candles.length,span*(ev.deltaY>0?1.2:.8)));draw()};let down=null;el.onpointerdown=ev=>{down=ev.clientX;el.setPointerCapture(ev.pointerId)};el.onpointerup=ev=>{if(down!==null){$('time').value=Math.max(0,Math.min(c.candles.length-1,cut-Math.round((ev.clientX-down)/el.getBoundingClientRect().width*span)));down=null;draw()}}}
for(const id of ['time','span','future'])$(id).oninput=draw;$('birth').onclick=()=>{$('time').value=selected.candles.findIndex(r=>r[0]===selected.available);draw()};filter();choose(cases[0]);</script></main></html>'''
    (OUT/'visual_review.html').write_text(template.replace('__DATA__',json.dumps(clean(cases),ensure_ascii=False,separators=(',',':')).replace('</',r'<\/')),encoding='utf-8')
    print('visual cases',len(cases),'pairs',len({r['symbol'] for r in cases}))


if __name__=='__main__':main()
