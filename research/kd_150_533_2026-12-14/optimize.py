from adapter import *
import importlib.util
spec=importlib.util.spec_from_file_location('previous_cap_fit',PREVIOUS/'optimize.py');previous=importlib.util.module_from_spec(spec);spec.loader.exec_module(previous)
class Fit(previous.Fit):
    def evaluate(self,cfg,stage):
        cfg=tuple(round(float(x),8) for x in cfg)
        if cfg in self.assessed:return self.assessed[cfg]
        sl,risk=self.sls(cfg[1]);record={'symbol':self.symbol,'stage':stage,'k_tp':cfg[0],'k_sl':cfg[1],'n':len(self.rows),'admissible_geometry':False,'eligible_KD':False,'known_n':None,'unknown_n':None,'ambiguous_n':None,'wins':None,'losses':None,'KD':None,'WR':None,'Net_lower':None,'Net_upper':None,'trim3_lower':None,'max_SL_loss':risk,'min_TP_net':None,'max_TP_bps':None,'reject':None}
        if risk>30+1e-9:record['reject']='SL_RISK_GT30'
        else:
            tp=self.tps(cfg[0],150,'dynamic');minprofit=min(net(r,g['TP']) for r,g in zip(self.rows,tp));record['min_TP_net']=minprofit;record['max_TP_bps']=max(g['actual_TP_bps'] for g in tp)
            if not all(g['cap_ok'] for g in tp):record['reject']='TP_CAP_OR_INVALID_TARGET'
            elif minprofit<=1e-10:record['reject']='TP_FEES'
            else:
                signature=hashlib.sha256(np.array([(g['TP'],s) for g,s in zip(tp,sl)],dtype=float).tobytes()).digest()
                if signature not in self.memo:
                    vv=[outcome_at_prices(self.paths[r['id']],g['TP'],s) for r,g,s in zip(self.rows,tp,sl)];known=[v for v in vv if not v['unknown']];pn=[v['lower'] for v in known];positives=sorted([x for x in pn if x>0],reverse=True);w=sum(x>1e-10 for x in pn);l=sum(x< -1e-10 for x in pn)
                    self.memo[signature]={'known_n':len(known),'unknown_n':len(vv)-len(known),'ambiguous_n':sum(v['ambiguous'] for v in known),'wins':w,'losses':l,'KD':kd(w,l,len(known)),'WR':w/len(known) if known else None,'Net_lower':sum(pn),'Net_upper':sum(v['upper'] for v in known),'trim3_lower':sum(pn)-sum(positives[:3])}
                record.update(self.memo[signature]);record['admissible_geometry']=record['unknown_n']==0;record['eligible_KD']=record['unknown_n']==0 and record['wins']>record['losses'] and record['WR']>.5 and record['Net_lower']>0
                if record['unknown_n']:record['reject']='UNKNOWN_FIT'
                elif not record['eligible_KD']:record['reject']='KD_WR_OR_NET'
        self.assessed[cfg]=record;self.scans.append(record);return record
    def best(self,eligible=True):
        values=[x for x in self.assessed.values() if x['eligible_KD']] if eligible else [x for x in self.assessed.values() if x['admissible_geometry']]
        return max(values,key=lambda v:(v['Net_lower'],v['trim3_lower'],v['wins'],-v['k_tp'],-v['k_sl'])) if values else None
    def search_kd(self,seed):
        protocol=self.p;tp=set(protocol['TP_axis'])|previous.anchors(self.rows,150);sl=set(protocol['SL_axis']);domain={(a,b) for a in tp for b in sl}|set(seed)
        for cfg in sorted(domain):self.evaluate(cfg,'coarse_and_previous_pool')
        if not self.best():
            atr=np.array([r['atr_price']/r['fill']*10000 for r in self.rows]);max_tp=150/atr.min();max_sl=min((30-.54)/(r['notional']*r['atr_price']/r['fill']) for r in self.rows)
            dense_tp=set(np.geomspace(.01,max_tp,70))|set(np.linspace(.01,max_tp,70));dense_sl=set(np.geomspace(.005,max_sl,70))|set(np.linspace(.005,max_sl,70))
            for a in sorted(dense_tp):
                for b in sorted(dense_sl):self.evaluate((a,b),'dense_no_feasible_guard')
        eligible=sorted([x for x in self.assessed.values() if x['eligible_KD']],key=lambda v:v['Net_lower'],reverse=True)[:5]
        geometric=sorted([x for x in self.assessed.values() if x['admissible_geometry']],key=lambda v:v['Net_lower'],reverse=True)[:3]
        winfront=sorted([x for x in self.assessed.values() if x['admissible_geometry']],key=lambda v:(v['wins']-v['losses'],v['Net_lower']),reverse=True)[:3]
        for center in eligible+geometric+winfront:
            for a in protocol['refinement_multipliers']:
                for b in protocol['refinement_multipliers']:self.evaluate((center['k_tp']*a,center['k_sl']*b),'local')
        return self.best(),self.best(False)
def main():
    rows=sorted(load('inputs.json'),key=lambda r:(open_us(r),r['id']));protocol=load('protocol.json');tape=Tape();paths={r['id']:tape.path(r) for r in rows};scans=[];pairs=[];B={};freeze={}
    import pandas as pd
    pool=pd.read_csv(PREVIOUS/'search_records.csv',usecols=['symbol','scope','cap_bps','model','k_tp','k_sl','admissible']);pool=pool[(pool.scope=='full')&(pool.cap_bps==150)&(pool.model=='dynamic')&pool.admissible]
    for symbol in sorted({r['symbol'] for r in rows}):
        rr=[r for r in rows if r['symbol']==symbol];fit=Fit(rr,paths,protocol,symbol,'full533',scans);old=pool[pool.symbol==symbol];seed=set(zip(old.k_tp,old.k_sl));best,rejected=fit.search_kd(seed)
        item={'symbol':symbol,'n':len(rr),'selection':None,'best_geometry_diagnostic':rejected,'searched_cells':len(fit.assessed),'eligible_cells':sum(v['eligible_KD'] for v in fit.assessed.values()),'small_sample':len(rr)<30}
        if best:
            cfg=(best['k_tp'],best['k_sl']);values=fit.result(cfg,150,'dynamic');m=stats(rr,values);assert required(m,best['max_SL_loss'],best['min_TP_net'],best['max_TP_bps'])
            item['selection']={'config':cfg,'metrics':m,'max_SL_loss':best['max_SL_loss'],'min_TP_net':best['min_TP_net'],'max_actual_TP_bps':best['max_TP_bps']};B.update(values);freeze[symbol]={'k_tp':str(cfg[0]),'k_sl':str(cfg[1])}
            neighbors=[]
            for a in [.9,1,1.1]:
                for b in [.9,1,1.1]:
                    if a==b==1:continue
                    nc=(round(cfg[0]*a,8),round(cfg[1]*b,8));nv=fit.result(nc,150,'dynamic');nm=stats(rr,nv);ng=fit.tps(nc[0],150,'dynamic');risk=fit.sls(nc[1])[1];minTP=min(net(r,g['TP']) for r,g in zip(rr,ng));maxTP=max(g['actual_TP_bps'] for g in ng)
                    neighbors.append({'config':nc,'metrics':nm,'max_SL_loss':risk,'min_TP_net':minTP,'all_constraints_pass':required(nm,risk,minTP,maxTP)})
            item['selection']['neighbors']=neighbors
        else:
            freeze[symbol]=None;B.update({r['id']:no_candidate(r,paths[r['id']].end) for r in rr})
        pairs.append(item);print(symbol,'N',len(rr),'best',freeze[symbol],'Net',best['Net_lower'] if best else None,'KD',best['KD'] if best else None,'searched',len(fit.assessed),flush=True)
    save('B_frozen_parameters.json',freeze);frozen_sha=sha(OUT/'B_frozen_parameters.json');save('B_frozen_outcomes.json.gz',B);save('selection_results.json',{'pairs':pairs,'B_parameters_sha256':frozen_sha,'B_outcomes_sha256':sha(OUT/'B_frozen_outcomes.json.gz'),'fit_all533_before_period_analysis':True});csvsave('search_records.csv',scans);save('search_records.json.gz',scans)
    print('Frozen B; qualifying pairs',sum(x is not None for x in freeze.values()))
if __name__=='__main__':main()
