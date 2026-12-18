"""Finite-data paths with NO forced close and no artificial holding limit."""
from common import *
import numpy as np
from engine import instant
class Tape(OldTape):
    def __init__(self):
        super().__init__();self.coverage=load('coverage.json');m=load('tape_manifest.json');assert m['complete']
        self.good={(r['symbol'],r['day']):r for r in m['series']};self.daily={}
    def day(self,symbol,day):
        k=(symbol,day)
        if k not in self.daily:self.daily[k]=json.loads(gzip.decompress((OUT/'tapes'/(symbol+day+'.json.gz')).read_bytes()))
        return self.daily[k]
    def path(self,r,end=None):return Path(self,r,end)
class Path(PathData):
    def __init__(self,tape,r,end=None):
        self.r=r;self.start=open_us(r);self.requested_end=end or tape.coverage[r['symbol']]['cut_us'];self.end=min(self.requested_end,tape.coverage[r['symbol']]['cut_us']);self.segments=[];self.cache={};self.partial_opens=[];self.tail_unknown=self.end<self.requested_end
        for ds in range(self.start//DAY_US*DAY_US,(self.end-1)//DAY_US*DAY_US+1,DAY_US):
            day=datetime.fromtimestamp(ds/1e6,timezone.utc).strftime('%Y-%m-%d');lo=max(self.start,ds);hi=min(self.end,ds+DAY_US)
            if (r['symbol'],day) in tape.good:
                raw=tape.day(r['symbol'],day)[str(r['id'])];assert raw['lo_us']==lo and raw['hi_us']>=hi
                seg={'kind':'tick','lo':lo,'hi':hi}
                for kind in ['up','down']:
                    a=np.asarray(raw[kind],dtype=float).reshape((-1,3));assert np.all(np.diff(a[:,0])>0) and np.all(np.diff(a[:,1])>=0)
                    seg[kind]=a[a[:,1]<hi]
                self.segments.append(seg)
            else:
                bars=tape.bars(r['symbol']);b=bars[(bars[:,0]*1000+60000000>lo)&(bars[:,0]*1000+60000000<=hi)]
                if len(b):
                    assert b[0,0]*1000<=lo and np.all(np.diff(b[:,0])==60000),'Noncontinuous cached minutes'
                full_end=int(b[-1,0])*1000+60000000 if len(b) else lo
                partial=bars[(bars[:,0]*1000>=lo)&(bars[:,0]*1000<hi)&(bars[:,0]*1000+60000000>hi)]
                for point in partial:self.partial_opens.append((int(point[0])*1000,float(point[1])))
                self.tail_unknown|=full_end<hi
                self.segments.append({'kind':'minute','lo':lo,'hi':hi,'bars':b})
        self.minute_segments=sum(s['kind']=='minute' for s in self.segments);self.tick_segments=len(self.segments)-self.minute_segments
    def first(self,level,favourable=True):
        key=(level,favourable)
        if key in self.cache:return self.cache[key]
        sign=(1 if self.r['side']=='long' else -1)*(1 if favourable else -1);threshold=(level-self.r['fill'])*sign;possible=definite=None
        for seg in self.segments:
            if seg['kind']=='tick':
                a=seg['up' if favourable else 'down'];i=int(np.searchsorted(a[:,0],threshold-1e-12))
                if i<len(a):definite=instant(a[i,1],a[i,2]);possible=possible or definite;break
            else:
                b=seg['bars'];extreme=b[:,2] if sign==1 else b[:,3]
                for i in np.flatnonzero((extreme-level)*sign>=-1e-12):
                    row=b[i];t0=int(row[0])*1000;t1=t0+60000000;partial=t0<self.start;at_open=not partial and (row[1]-level)*sign>=-1e-12
                    event={'lo':max(t0,self.start),'hi':t0 if at_open else t1,'source':'partial_minute' if partial else 'minute_open' if at_open else 'minute_range','at_open':bool(at_open),'print_price':None}
                    possible=possible or event
                    if not partial or (row[4]-level)*sign>=-1e-12:definite=event;break
                if definite:break
        for at,p in self.partial_opens:
            if (p-level)*sign>=-1e-12 and (definite is None or at<definite['hi']):
                event={'lo':at,'hi':at,'source':'minute_open','at_open':True,'print_price':None};possible=possible or event;definite=event
        value={'possible':possible,'definite':definite};self.cache[key]=value;return value
    def excursion(self,favourable=True):
        sign=(1 if self.r['side']=='long' else -1)*(1 if favourable else -1);low=high=0.;exact=not self.tail_unknown
        for seg in self.segments:
            if seg['kind']=='tick':
                a=seg['up' if favourable else 'down'];v=max(0,float(a[-1,0])) if len(a) else 0;low=max(low,v);high=max(high,v)
            else:
                b=seg['bars']
                if not len(b):continue
                for row in b:
                    t=int(row[0])*1000;ext=row[2] if sign==1 else row[3];high=max(high,(ext-self.r['fill'])*sign)
                    if t>=self.start:low=max(low,(ext-self.r['fill'])*sign)
                    else:low=max(low,(row[4]-self.r['fill'])*sign);exact=False
        for t,p in self.partial_opens:low=max(low,(p-self.r['fill'])*sign);high=max(high,(p-self.r['fill'])*sign)
        return {'lower_ATR':low/self.r['atr_price'],'upper_ATR':None if self.tail_unknown else high/self.r['atr_price'],'exact':exact and abs(low-high)<1e-12}
    def race(self,k):
        direction=1 if self.r['side']=='long' else -1;e=self.r['fill'];a=self.first(e+direction*k*self.r['atr_price'],True);b=self.first(e-direction*k*self.r['atr_price'],False)
        ap,ad=a['possible'],a['definite'];bp,bd=b['possible'],b['definite'];poss=[]
        if ap and (bd is None or ap['lo']<=bd['hi']):poss.append('F')
        if bp and (ad is None or bp['lo']<=ad['hi']):poss.append('A')
        if ad and ad['at_open'] and bp and bp['lo']>=ad['lo']:poss=[x for x in poss if x!='A']
        if bd and bd['at_open'] and ap and ap['lo']>=bd['lo']:poss=[x for x in poss if x!='F']
        if not(ad or bd):
            poss.append('NONE')
            if self.tail_unknown:poss=['F','A','NONE']
        return a,b,sorted(set(poss))
