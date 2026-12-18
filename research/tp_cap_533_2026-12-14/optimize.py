"""Five TP caps, independent SL, two separate geometry models; no production."""
from support import *
def anchors(rows,cap):
    atr=np.array([r['atr_price']/r['fill']*10000 for r in rows]);ratios=[cap/x for x in np.quantile(atr,[0,.1,.25,.5,.75,.9,1])]
    fixed=[]
    for r in rows:
        e=Decimal(str(r['fill']));a=Decimal(str(r['atr_price']));tick=Decimal(str(r['tick']));dist=e*Decimal(cap)/10000
        t=((e+dist)/tick).to_integral_value(rounding=ROUND_FLOOR)*tick if r['side']=='long' else ((e-dist)/tick).to_integral_value(rounding=ROUND_CEILING)*tick
        fixed.append(abs(t-e)/a)
    fixed_max=(min(fixed)*Decimal(100000000)).to_integral_value(rounding=ROUND_FLOOR)/Decimal(100000000)
    return {round(float(x),8) for x in ratios if x>0}|({float(fixed_max)} if fixed_max>0 else set())
class Fit:
    def __init__(self,rows,paths,protocol,symbol,scope,scans):
        self.rows=rows;self.paths=paths;self.p=protocol;self.symbol=symbol;self.scope=scope;self.scans=scans;self.tp={};self.sl={};self.assessed={};self.memo={};self.domain=set()
    def sls(self,k):
        if k not in self.sl:
            prices0=[original_prices(r,.01,k)[1] for r in self.rows];self.sl[k]=(prices0,max(-net(r,s) for r,s in zip(self.rows,prices0)))
        return self.sl[k]
    def tps(self,k,cap,model):
        key=(k,cap,model)
        if key not in self.tp:
            self.tp[key]=[cap_prices(r,k,.01,cap,model) for r in self.rows]
        return self.tp[key]
    def result(self,cfg,cap,model):
        tp=self.tps(cfg[0],cap,model);ss,risk=self.sls(cfg[1]);out={}
        for r,t,s in zip(self.rows,tp,ss):
            v=outcome_at_prices(self.paths[r['id']],t['TP'],s);v['cap_geometry']={**t,'SL':s};out[r['id']]=v
        return out
    def evaluate(self,cfg,cap,model,stage):
        cfg=tuple(round(x,8) for x in cfg);key=(cfg,cap,model)
        if key in self.assessed:return self.assessed[key]
        self.domain.add(cfg);sl,risk=self.sls(cfg[1]);record={'symbol':self.symbol,'scope':self.scope,'cap_bps':cap,'model':model,'stage':stage,'k_tp':cfg[0],'k_sl':cfg[1],'n':len(self.rows),
            'admissible':False,'known_n':None,'unknown_n':None,'ambiguous_n':None,'net_lower':None,'net_upper':None,'trim3_lower':None,'max_SL_loss':risk,'min_TP_net':None,'max_TP_bps':None,'reject':None}
        if risk>30+1e-9:record['reject']='SL_RISK_GT30'
        else:
            tp=self.tps(cfg[0],cap,model);minprofit=min(net(r,t['TP']) for r,t in zip(self.rows,tp));record['min_TP_net']=minprofit;record['max_TP_bps']=max(t['actual_TP_bps'] for t in tp)
            if not all(t['cap_ok'] for t in tp):record['reject']='POST_TICK_TP_CAP_OR_NONPOSITIVE_TARGET'
            elif minprofit<=1e-10:record['reject']='TP_DOES_NOT_COVER_BASE_FEES'
            else:
                signature=hashlib.sha256(np.array([(t['TP'],s) for t,s in zip(tp,sl)],dtype=float).tobytes()).digest()
                if signature not in self.memo:
                    vv=[outcome_at_prices(self.paths[r['id']],t['TP'],s) for r,t,s in zip(self.rows,tp,sl)];known=[v for v in vv if not v['unknown']];pn=[v['lower'] for v in known];positives=sorted([x for x in pn if x>0],reverse=True)
                    self.memo[signature]={'known_n':len(known),'unknown_n':len(vv)-len(known),'ambiguous_n':sum(v['ambiguous'] for v in known),'net_lower':sum(pn),'net_upper':sum(v['upper'] for v in known),'trim3_lower':sum(pn)-sum(positives[:3])}
                record.update(self.memo[signature]);record['admissible']=record['unknown_n']==0
                if not record['admissible']:record['reject']='UNKNOWN_FIT_OUTCOMES'
        self.assessed[key]=record;self.scans.append(record);return record
    def best(self,cap,model,domain):
        values=[self.evaluate(cfg,cap,model,'shared_candidate_pool') for cfg in sorted(domain)];values=[v for v in values if v['admissible']]
        return max(values,key=lambda v:(v['trim3_lower'],v['net_lower'],-v['k_tp'],-v['k_sl'])) if values else None
    def search(self):
        caps=self.p['caps_bps'];axis=set(self.p['coefficients']);selections={};pool=set()
        for cap in caps:
            tp_axis=axis|anchors(self.rows,cap);domain={(t,s) for t in tp_axis for s in axis};pool|=domain
            for model in self.p['models']:
                for cfg in sorted(domain):self.evaluate(cfg,cap,model,'coarse')
                first=self.best(cap,model,domain)
                if first:
                    local={(round(first['k_tp']*a,8),round(first['k_sl']*b,8)) for a in self.p['refinement_multipliers'] for b in self.p['refinement_multipliers']};pool|=local
                    for cfg in sorted(local):self.evaluate(cfg,cap,model,'local')
        # A common pool prevents a cap appearing better merely because its
        # local grid happened to contain a coefficient omitted from another cap.
        for cap in caps:
            for model in self.p['models']:selections[(cap,model)]=self.best(cap,model,pool)
        return selections
def main():
    rows=sorted(load('inputs.json'),key=lambda r:(open_us(r),r['id']));p=load('protocol.json');tape=Tape();paths={r['id']:tape.path(r) for r in rows};scans=[];pairs=[];out={};training_rank={cap:0. for cap in p['caps_bps']};training_rank_counts={cap:0 for cap in p['caps_bps']}
    for symbol in sorted({r['symbol'] for r in rows}):
        rr=[r for r in rows if r['symbol']==symbol];split=int(.7*len(rr));hold=rr[split:];boundary=open_us(hold[0]);train=[r for r in rr[:split] if open_us(r)+120*60000000<boundary];purge=[r['id'] for r in rr[:split] if r not in train]
        full=Fit(rr,paths,p,symbol,'full',scans);fullsel=full.search();tr=None;trsel={}
        if len(train)>=3 and len(hold)>=3:
            trpaths={r['id']:tape.path(r,boundary-1) for r in train};tr=Fit(train,trpaths,p,symbol,'train',scans);trsel=tr.search()
        pair={'symbol':symbol,'n':len(rr),'train_n':len(train),'late_n':len(hold),'train_ids':[r['id'] for r in train],'late_ids':[r['id'] for r in hold],'purged_ids':purge,'train_cut_us':boundary-1,'small_sample':len(rr)<30 or len(train)<20 or len(hold)<10,'variants':[]}
        for cap in p['caps_bps']:
            for model in p['models']:
                chosen=fullsel[(cap,model)];forward=trsel.get((cap,model));key=model+'_'+str(cap);out.setdefault(key,{});out.setdefault('train_'+key,{})
                item={'cap_bps':cap,'model':model,'selection':None,'validation':None}
                if chosen:
                    cfg=(chosen['k_tp'],chosen['k_sl']);values=full.result(cfg,cap,model);m=stats(rr,values);out[key].update(values);tp=full.tps(cfg[0],cap,model)
                    item['selection']={'config':cfg,'metrics':m,'stable_eligible':m['lower']['net']>0 and m['lower']['without_top3_positive_net']>0,'max_SL_loss':chosen['max_SL_loss'],'min_TP_net':chosen['min_TP_net'],'max_actual_TP_bps':chosen['max_TP_bps'],
                        'min_actual_TP_bps':min(t['actual_TP_bps'] for t in tp),'cap_binding_n':sum(t['binding'] for t in tp),'inward_tick_adjustment_n':sum(t['inner_tick_adjusted'] for t in tp)}
                    neighbors=[]
                    for a in [.9,1,1.1]:
                        for b in [.9,1,1.1]:
                            if a==b==1:continue
                            nc=(round(cfg[0]*a,8),round(cfg[1]*b,8));nv=full.result(nc,cap,model);ng=full.tps(nc[0],cap,model);neighbors.append({'config':nc,'metrics':stats(rr,nv),'max_SL_loss':full.sls(nc[1])[1],'cap_violation_n':sum(not t['cap_ok'] for t in ng),'nonpositive_TP_n':sum(net(r,t['TP'])<=0 for r,t in zip(rr,ng))})
                    item['selection']['neighbors']=neighbors
                else:out[key].update({r['id']:no_candidate(r,paths[r['id']].end) for r in rr})
                if forward:
                    cfg=(forward['k_tp'],forward['k_sl']);all_values=replay(rr,paths,cfg,cap,model);out['train_'+key].update(all_values);m=stats(hold,all_values);geo=[cap_prices(r,*cfg,cap,model) for r in hold];risk=max(-net(r,g['SL']) for r,g in zip(hold,geo))
                    item['validation']={'config':cfg,'training_metrics':stats(train,tr.result(cfg,cap,model)),'training_max_SL_loss':forward['max_SL_loss'],'late_metrics':m,'late_cap_violation_n':sum(not g['cap_ok'] for g in geo),'late_max_TP_bps':max(g['actual_TP_bps'] for g in geo),'late_SL_risk_exceeds30':risk>30+1e-9,'late_max_SL_loss':risk,
                        'late_nonpositive_TP_n':sum(net(r,g['TP'])<=0 for r,g in zip(hold,geo))}
                    if model=='dynamic':training_rank[cap]+=forward['trim3_lower'];training_rank_counts[cap]+=len(train)
                else:out['train_'+key].update({r['id']:no_candidate(r,paths[r['id']].end) for r in rr})
                pair['variants'].append(item)
        pairs.append(pair);print(symbol,'N',len(rr),'100bps',[(v['model'],v['selection']['config'] if v['selection'] else None,round(v['selection']['metrics']['lower']['net'],2) if v['selection'] else None,v['selection']['stable_eligible'] if v['selection'] else None) for v in pair['variants'] if v['cap_bps']==100],flush=True)
    summary={k:stats(rows,vv) for k,vv in out.items() if not k.startswith('train_')}
    late=[r for r in rows if r['id'] in next(x for x in pairs if x['symbol']==r['symbol'])['late_ids']]
    for cap in p['caps_bps']:
        for model in p['models']:
            key=model+'_'+str(cap);summary['late_'+key]=stats(late,out['train_'+key])
    save('results.json',{'summary':summary,'pairs':pairs,'training_only_dynamic_cap_rank':{'trimmed_score_sum':training_rank,'n_fitted':training_rank_counts,'note':'Compare only identical training coverage; do not rank using late results.'}});save('selected_outcomes.json.gz',out);csvsave('search_records.csv',scans);save('search_records.json.gz',scans)
    print(json.dumps({k:{'known':m['known'],'no_config':m['no_candidate_n'],'unknown_market':m['unknown_market_n'],'net_known':m['lower']['net'],'full_net':m['full_net_lower']} for k,m in summary.items()}),flush=True)
if __name__=='__main__':main()
