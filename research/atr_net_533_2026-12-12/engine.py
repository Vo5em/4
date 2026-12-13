"""Static barrier replay: public prints where available, conservative OHLC elsewhere."""
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal,ROUND_CEILING,ROUND_FLOOR
import gzip,json,math
import numpy as np
from acquire_tapes import open_us,DAY_US
OUT=Path(__file__).resolve().parent
def prices(r,tp,sl):
    e,a,t=map(lambda x:Decimal(str(x)),(r['fill'],r['atr_price'],r['tick']));direction=1 if r['side']=='long' else -1
    def rounded(x,up):return float((x/t).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)*t)
    T=rounded(e+direction*Decimal(str(tp))*a,direction==1)
    S=rounded(e-direction*Decimal(str(sl))*a,direction==-1)
    if not (T>0 and S>0):raise ValueError('Nonpositive exit price')
    return T,S
def net(r,price):
    n=r['notional'];ratio=price/r['fill'];direction=1 if r['side']=='long' else -1
    return n*(ratio-1)*direction-n*.00036-n*ratio*.00036
def instant(t,price):return {'lo':int(t),'hi':int(t),'source':'public_print','print_price':float(price),'at_open':False}

class Tape:
    def __init__(self):
        p=json.loads((OUT/'protocol.json').read_text());self.cut=int(datetime.fromisoformat(p['price_cutoff_utc']).timestamp()*1e6)
        manifest=json.loads((OUT/'tape_manifest.json').read_text());assert manifest['complete']
        self.good={(r['symbol'],r['day']):r for r in manifest['series'] if r.get('available')};self.daily={};self.minutes={}
    def day(self,symbol,day):
        key=(symbol,day)
        if key not in self.daily:self.daily[key]=json.loads(gzip.decompress((OUT/'tapes'/(symbol+day+'.json.gz')).read_bytes()))
        return self.daily[key]
    def bars(self,symbol):
        if symbol not in self.minutes:self.minutes[symbol]=np.asarray(json.loads(gzip.decompress((OUT/'candles'/(symbol+'_1m.json.gz')).read_bytes()))['candles'],dtype=float)
        return self.minutes[symbol]
    def path(self,r):return PathData(self,r)

class PathData:
    def __init__(self,tape,r):
        self.r=r;self.start=open_us(r);self.end=min(self.start+48*3600000000,tape.cut);self.segments=[];self.cache={}
        for day_start in range(self.start//DAY_US*DAY_US,(self.end-1)//DAY_US*DAY_US+1,DAY_US):
            day=datetime.fromtimestamp(day_start/1e6,timezone.utc).strftime('%Y-%m-%d');lo=max(self.start,day_start);hi=min(self.end,day_start+DAY_US)
            if (r['symbol'],day) in tape.good:
                raw=tape.day(r['symbol'],day).get(str(r['id']))
                if raw is None:raise ValueError('Missing declared public tape window')
                if raw['lo_us']!=lo or raw['hi_us']!=hi:raise ValueError('Cached tape window differs from fixed cohort horizon')
                for kind in ('up','down'):
                    a=np.asarray(raw[kind],dtype=float).reshape((-1,3))
                    if len(a) and not (np.all(a[:,1]>=lo) and np.all(a[:,1]<hi)
                                       and np.all(np.diff(a[:,0])>0) and np.all(np.diff(a[:,1])>=0)):
                        raise ValueError('Invalid record chronology')
                self.segments.append({'kind':'tick','lo':lo,'hi':hi,
                    'up':np.asarray(raw['up'],dtype=float).reshape((-1,3)),
                    'down':np.asarray(raw['down'],dtype=float).reshape((-1,3))})
            else:
                bars=tape.bars(r['symbol']);b=bars[(bars[:,0]*1000+60000000>lo)&(bars[:,0]*1000+60000000<=hi)]
                # Closed-minute files are contiguous; a partial last minute is
                # intentionally not used beyond the fixed replay horizon.
                self.segments.append({'kind':'minute','lo':lo,'hi':hi,'bars':b})
        self.tick_segments=sum(s['kind']=='tick' for s in self.segments)
        self.minute_segments=sum(s['kind']=='minute' for s in self.segments)

    def first(self,level,favourable=True):
        key=(level,favourable)
        if key in self.cache:return self.cache[key]
        direction=(1 if self.r['side']=='long' else -1)*(1 if favourable else -1)
        threshold=(level-self.r['fill'])*direction;possible=None;definite=None
        for seg in self.segments:
            if seg['kind']=='tick':
                a=seg['up'] if favourable else seg['down'];k=int(np.searchsorted(a[:,0],threshold-1e-12,'left'))
                if k<len(a):
                    event=instant(a[k,1],a[k,2]);possible=possible or event;definite=event;break
            else:
                b=seg['bars']
                if not len(b):continue
                extreme=b[:,2] if direction==1 else b[:,3]
                hits=np.flatnonzero((extreme-level)*direction>=-1e-12)
                for idx in hits:
                    row=b[idx];b0=int(row[0])*1000;b1=b0+60000000;partial=b0<self.start
                    at_open=not partial and (row[1]-level)*direction>=-1e-12
                    event={'lo':max(b0,self.start),'hi':b1,'source':'partial_minute' if partial else 'minute_open' if at_open else 'minute_range','print_price':None,'at_open':bool(at_open)}
                    possible=possible or event
                    if not partial or (row[4]-level)*direction>=-1e-12:definite=event;break
                if definite:break
        result={'possible':possible,'definite':definite};self.cache[key]=result;return result

    def outcome(self,tp,sl):
        try:T,S=prices(self.r,tp,sl)
        except ValueError:return {'id':self.r['id'],'unknown':True,'invalid_price':True,'ambiguous':False,'outcomes':[],'lower':None,'upper':None,'latest_us':self.end}
        a=self.first(T,True);b=self.first(S,False);ap,ad=a['possible'],a['definite'];bp,bd=b['possible'],b['definite']
        can_t=ap is not None and (bd is None or ap['lo']<=bd['hi'])
        can_s=bp is not None and (ad is None or bp['lo']<=ad['hi'])
        if ad and ad['at_open'] and bp and bp['lo']>=ad['lo']:can_s=False
        if bd and bd['at_open'] and ap and ap['lo']>=bd['lo']:can_t=False
        outcomes=[]
        for okay,reason,price,event in [(can_t,'TP',T,a),(can_s,'SL',S,b)]:
            if okay:
                p=event['possible']['print_price']
                outcomes.append({'reason':reason,'price':price,'net':net(self.r,price),'event':event,
                    'first_print_net':net(self.r,p) if p is not None and event['possible']==event['definite'] else None})
        known=ad is not None or bd is not None
        low=min((x['net'] for x in outcomes),default=None);high=max((x['net'] for x in outcomes),default=None)
        latest=max(((x['event']['definite']or x['event']['possible'])['hi'] for x in outcomes),default=self.end)
        return {'id':self.r['id'],'tp_price':T,'sl_price':S,'unknown':not known,'ambiguous':len(outcomes)>1,
            'outcomes':outcomes,'lower':low,'upper':high,'latest_us':int(latest),
            'print_resolved':known and len(outcomes)==1 and outcomes[0]['first_print_net'] is not None,
            'first_TP':a,'first_SL':b}

def metrics(rows,result):
    values=[result[r['id']] for r in rows];known=[x for x in values if not x['unknown'] and x.get('lower') is not None]
    out={'n':len(rows),'known':len(known),'unknown':len(rows)-len(known),'ambiguous':sum(x['ambiguous'] for x in known),
         'print_resolved':sum(x.get('print_resolved',False) for x in known)}
    for mode in ('lower','upper'):
        pnl=[x[mode] for x in known];wins=[v for v in pnl if v>1e-10];losses=[v for v in pnl if v< -1e-10]
        balance=peak=dd=0
        for v in pnl:balance+=v;peak=max(peak,balance);dd=max(dd,peak-balance)
        chosen=[min(x['outcomes'],key=lambda t:t['net']) if mode=='lower' else max(x['outcomes'],key=lambda t:t['net']) for x in known]
        print_pnl=[x['outcomes'][0]['first_print_net'] for x in known if x.get('print_resolved')]
        exit_balance=exit_peak=exit_dd=0
        for at,v in sorted((x['latest_us'],x[mode]) for x in known):
            exit_balance+=v;exit_peak=max(exit_peak,exit_balance);exit_dd=max(exit_dd,exit_peak-exit_balance)
        out[mode]={'net':sum(pnl),'wins':len(wins),'losses':len(losses),'flat':len(pnl)-len(wins)-len(losses),
            'WR':len(wins)/len(pnl) if pnl else None,'mean_net':sum(pnl)/len(pnl) if pnl else None,
            'PF':sum(wins)/-sum(losses) if losses else None,'drawdown_entry_order':dd,'drawdown_exit_order_case':exit_dd,
            'TP':sum(x['reason']=='TP' for x in chosen),'SL':sum(x['reason']=='SL' for x in chosen),
            'first_print_known_net':sum(print_pnl),'first_print_known_n':len(print_pnl)}
    return out
