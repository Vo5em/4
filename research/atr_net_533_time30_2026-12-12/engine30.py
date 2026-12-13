"""30-minute static-barrier replay. No production imports or mutations."""
from pathlib import Path
import sys,json,collections
import numpy as np
OUT=Path(__file__).resolve().parent;OLD=OUT.parent/'atr_net_533_2026-12-12'
sys.path.insert(0,str(OLD))
from engine import Tape,PathData,prices,net,instant

class Path30(PathData):
    def __init__(self,tape,r,quote):
        super().__init__(tape,r)
        self.deadline=self.start+1800000000;self.end=min(self.end,self.deadline);self.quote=quote;self.gaps=[];self.partial_opens=[]
        kept=[]
        for seg in self.segments:
            if seg['lo']>=self.deadline:continue
            seg=dict(seg);seg['hi']=min(seg['hi'],self.deadline)
            if seg['kind']=='tick':
                for kind in ['up','down']:seg[kind]=seg[kind][seg[kind][:,1]<=self.deadline]
            else:
                bars=seg['bars'];seg['bars']=bars[bars[:,0]*1000+60000000<=self.deadline]
                for b in bars[(bars[:,0]*1000<=self.deadline)&(bars[:,0]*1000+60000000>self.deadline)&(bars[:,0]*1000>=self.start)]:
                    self.partial_opens.append((int(b[0])*1000,float(b[1])))
                complete_end=max((int(b[0])*1000+60000000 for b in seg['bars']),default=seg['lo'])
                if complete_end<seg['hi']:self.gaps.append((complete_end,seg['hi']))
            kept.append(seg)
        self.segments=kept;self.cache={}

    def first(self,level,favourable=True):
        value=super().first(level,favourable)
        # A print exactly at the deadline is inside the barrier horizon,
        # including a deadline coinciding with a UTC day boundary.
        q=self.quote;direction=(1 if self.r['side']=='long' else -1)*(1 if favourable else -1)
        for at,price in self.partial_opens:
            if (price-level)*direction>=-1e-12 and (value['definite'] is None or at<value['definite']['hi']):
                event={'lo':at,'hi':at,'source':'minute_open','print_price':None,'at_open':True}
                value={'possible':value['possible'] or event,'definite':event}
        if q and q['source']=='public_print' and q['us']==self.deadline and (q['price']-level)*direction>=-1e-12 and value['definite'] is None:
            value={'possible':value['possible'] or instant(q['us'],q['price']),'definite':instant(q['us'],q['price'])}
        return value

    def outcome(self,tp,sl):
        try:T,S=prices(self.r,tp,sl)
        except ValueError:return {'id':self.r['id'],'unknown':True,'unbounded':True,'outcomes':[],'lower':None,'upper':None,'latest_us':self.deadline,'ambiguous':False}
        a=self.first(T,True);b=self.first(S,False)
        ap,ad=a['possible'],a['definite'];bp,bd=b['possible'],b['definite']
        can_t=ap is not None and (bd is None or ap['lo']<=bd['hi'])
        can_s=bp is not None and (ad is None or bp['lo']<=ad['hi'])
        if ad and ad['at_open'] and bp and bp['lo']>=ad['lo']:can_s=False
        if bd and bd['at_open'] and ap and ap['lo']>=bd['lo']:can_t=False
        events=[]
        for okay,reason,price,event in [(can_t,'TP',T,a),(can_s,'SL',S,b)]:
            if okay:
                e=event['possible'];events.append({'reason':reason,'price':price,'net':net(self.r,price),
                    'lo_us':e['lo'],'hi_us':(event['definite'] or e)['hi'],'source':e['source'],
                    'first_print_net':net(self.r,e['print_price']) if e['print_price'] is not None else None})
        # A missing fractional minute is unobserved, not a candle taken from
        # after the deadline. The barrier values below are uncertainty bounds,
        # never assertions that either barrier was actually reached.
        missing=bool(self.gaps) and not (ad or bd)
        if missing:
            for reason,price in [('TP',T),('SL',S)]:
                if reason not in [e['reason'] for e in events]:events.append({'reason':reason,'price':price,'net':net(self.r,price),'lo_us':self.gaps[0][0],'hi_us':self.deadline,'source':'UNOBSERVED_PRE_DEADLINE_INTERVAL_BOUND','first_print_net':None})
        timeout_possible=not(ad or bd)
        if timeout_possible and self.quote is not None:
            q=self.quote;events.append({'reason':'TIME30','price':q['price'],'net':net(self.r,q['price']),
                'lo_us':q['us'],'hi_us':q['us'],'source':q['source'],'first_print_net':net(self.r,q['price']) if q['source']=='public_print' else None})
        unbounded=timeout_possible and self.quote is None
        unknown=missing or unbounded
        vals=[e['net'] for e in events]
        return {'id':self.r['id'],'tp_price':T,'sl_price':S,'unknown':unknown,'unbounded':unbounded,
            'unknown_reason':'UNOBSERVED_LAST_PARTIAL_MINUTE' if missing else 'MISSING_TIMEOUT_PRICE' if unbounded else None,
            'ambiguous':len(events)>1,'outcomes':events,'lower':min(vals) if vals and not unbounded else None,
            'upper':max(vals) if vals and not unbounded else None,
            'latest_us':max((e['hi_us'] for e in events),default=self.deadline),
            'earliest_us':min((e['lo_us'] for e in events),default=self.deadline),
            'deadline_us':self.deadline,'timeout_quote':self.quote if timeout_possible else None}

def metrics(rows,results):
    rr=sorted(rows,key=lambda r:(r['opened_at'].replace(' ','T'),r['id']))
    values=[results[r['id']] for r in rr];valid=[(r,v) for r,v in zip(rr,values) if v.get('lower') is not None]
    out={'n':len(rows),'bounded_n':len(valid),'known_n':sum(not v['unknown'] for _,v in valid),'unknown_n':sum(v['unknown'] for v in values),'ambiguous_n':sum(v['ambiguous'] for v in values),'unbounded_n':len(rows)-len(valid)}
    for mode in ['lower','upper']:
        chosen=[(r,v,(min if mode=='lower' else max)(v['outcomes'],key=lambda x:x['net'])) for r,v in valid]
        pnl=[e['net'] for r,v,e in chosen];balance=peak=dd=0;streak=maxstreak=0;days=collections.defaultdict(float)
        for r,v,e in chosen:
            balance+=e['net'];peak=max(peak,balance);dd=max(dd,peak-balance)
            streak=streak+1 if e['net']<0 else 0;maxstreak=max(maxstreak,streak);days[r['opened_at'][:10]]+=e['net']
        wins=[x for x in pnl if x>1e-10];losses=[x for x in pnl if x< -1e-10];top=sorted(wins,reverse=True)
        durations=[(e['hi_us']-v['deadline_us']+1800000000)/1e6 for r,v,e in chosen]
        duration_lows=[(e['lo_us']-v['deadline_us']+1800000000)/1e6 for r,v,e in chosen]
        time=[(r,v,e) for r,v,e in chosen if e['reason']=='TIME30']
        out[mode]={'net':sum(pnl),'wins':len(wins),'losses':len(losses),'WR':len(wins)/len(pnl) if pnl else None,
            'PF':sum(wins)/-sum(losses) if losses else None,'mean_net':float(np.mean(pnl)) if pnl else None,
            'mean_win':float(np.mean(wins)) if wins else None,'mean_loss':float(np.mean(losses)) if losses else None,
            'drawdown_entry_order':dd,'without_best_trade_net':sum(pnl)-max(pnl,default=0),
            'without_top3_positive_net':sum(pnl)-sum(top[:3]),'top3_share_positive':sum(top[:3])/sum(wins) if wins else None,
            'profitable_days':sum(x>0 for x in days.values()),'losing_days':sum(x<0 for x in days.values()),'flat_days':sum(abs(x)<1e-10 for x in days.values()),'max_losing_streak':maxstreak,
            'mean_duration_seconds':float(np.mean(durations)) if pnl else None,'median_duration_seconds':float(np.median(durations)) if pnl else None,
            'mean_duration_lower_seconds':float(np.mean(duration_lows)) if pnl else None,
            'TP':sum(e['reason']=='TP' for r,v,e in chosen),'SL':sum(e['reason']=='SL' for r,v,e in chosen),'TIME30':len(time),
            'TIME30_delayed_n':sum(e['hi_us']>v['deadline_us'] for r,v,e in time),
            'max_timeout_delay_seconds':max(((e['hi_us']-v['deadline_us'])/1e6 for r,v,e in time),default=0),
            'known_subset_net':sum(e['net'] for r,v,e in chosen if not v['unknown']),
            'force_exit_cost_sensitivity':{str(bp):sum((min if mode=='lower' else max)(e['net']-(r['notional']*e['price']/r['fill']*bp/1e4 if e['reason']=='TIME30' else 0) for e in v['outcomes']) for r,v in valid) for bp in [0,1,2,5]}}
    return out
