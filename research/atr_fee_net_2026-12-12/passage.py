"""Static first passage on public prints + explicit OHLC time intervals."""
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal,ROUND_CEILING,ROUND_FLOOR
import json,gzip,math
import numpy as np
OUT=Path(__file__).resolve().parent
def ms(s):return int(datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()*1000)
def iso_us(t):return datetime.fromtimestamp(t/1e6,timezone.utc).isoformat() if t is not None else None
def prices(r,tp,sl):
    if tp is None:return float(r['tp']),float(r['sl'])
    e,a,t=map(lambda x:Decimal(str(x)),[r['fill'],r['atr_price'],r['tick']]);direction=1 if r['side']=='long' else -1
    def rounded(x,up):return float((x/t).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)*t)
    return rounded(e+direction*Decimal(str(tp))*a,direction==1),rounded(e-direction*Decimal(str(sl))*a,direction==-1)
def net(r,p,roundtrip_bps,flat=False,slip_bps=0):
    n=r['notional'];d=1 if r['side']=='long' else -1;gross=n*(p/r['fill']-1)*d
    fee=n*roundtrip_bps/10000 if flat else n*roundtrip_bps/20000*(1+p/r['fill'])
    return gross-fee-n*2*slip_bps/10000
class Tape:
    def __init__(self):
        self.cut=ms(json.loads((OUT/'protocol.json').read_text())['price_cutoff_utc']);self.manifest=json.loads((OUT/'tick_manifest.json').read_text());self.good={(x['symbol'],x['day']):x for x in self.manifest['series'] if x.get('available')};self.tick_cache={};self.minutes={}
    def ticks(self,s,day):
        key=(s,day)
        if key not in self.tick_cache:
            data=np.load(OUT/'ticks'/(s+day+'.npz'));self.tick_cache[key]=(data['t_us'],data['price'])
        return self.tick_cache[key]
    def bars(self,s):
        if s not in self.minutes:self.minutes[s]=np.array(json.loads(gzip.decompress((OUT/'candles'/(s+'_1m.json.gz')).read_bytes()))['candles'])
        return self.minutes[s]
    def path(self,r,start_ms=None,end_ms=None):return PathData(self,r,start_ms,end_ms)
class PathData:
    def __init__(self,tape,r,start_ms=None,end_ms=None):
        self.r=r;self.start=int(r['open_ms'] if start_ms is None else start_ms);self.end=int(min(tape.cut,r['open_ms']+48*3600000) if end_ms is None else min(end_ms,tape.cut));self.segments=[];self.cache={};self.tape=tape
        for day_start in range(self.start//86400000*86400000,self.end//86400000*86400000+1,86400000):
            lo=max(self.start,day_start);hi=min(self.end,day_start+86400000);day=datetime.fromtimestamp(day_start/1000,timezone.utc).strftime('%Y-%m-%d')
            if hi<lo:continue
            if (r['symbol'],day) in tape.good:
                tt,pp=tape.ticks(r['symbol'],day);i=np.searchsorted(tt,lo*1000,'left');j=np.searchsorted(tt,hi*1000,'left');t=tt[i:j];p=pp[i:j]
                if len(t):
                    u=(p-r['fill'])*(1 if r['side']=='long' else -1);up=np.maximum.accumulate(u);down=np.maximum.accumulate(-u);ih=np.flatnonzero(np.r_[True,np.diff(up)>0]);il=np.flatnonzero(np.r_[True,np.diff(down)>0]);self.segments.append({'kind':'tick','lo':lo,'hi':hi,'t':t,'p':p,'up':u[ih],'tup':t[ih],'pup':p[ih],'down':-u[il],'tdown':t[il],'pdown':p[il]})
                else:self.segments.append({'kind':'tick','lo':lo,'hi':hi,'t':t,'p':p,'up':np.array([]),'down':np.array([])})
            else:
                bars=tape.bars(r['symbol']);b=bars[(bars[:,0]+60000>lo)&(bars[:,0]+60000<=hi)]
                self.segments.append({'kind':'minute','lo':lo,'hi':hi,'bars':b})
    def first(self,level,favourable=True):
        key=(level,favourable)
        if key in self.cache:return self.cache[key]
        d=(1 if self.r['side']=='long' else -1)*(1 if favourable else -1);threshold=(level-self.r['fill'])*d;possible=None;definite=None
        for seg in self.segments:
            if seg['kind']=='tick':
                v=seg['up'] if favourable else seg['down'];k=int(np.searchsorted(v,threshold-1e-12,'left'))
                if k<len(v):
                    t=int(seg['tup'][k] if favourable else seg['tdown'][k]);p=float(seg['pup'][k] if favourable else seg['pdown'][k]);event={'lo':t,'hi':t,'source':'public_print','print_price':p,'at_open':False}
                    possible=possible or event;definite=event;break
            else:
                for b in seg['bars']:
                    b0=int(b[0]);b1=b0+60000;o,h,l,c=map(float,b[1:5]);partial=b0<self.start
                    extreme=h if d==1 else l
                    if (extreme-level)*d < -1e-12:continue
                    if not partial and (o-level)*d>=-1e-12:event={'lo':b0*1000,'hi':b1*1000,'source':'minute_open','print_price':None,'at_open':True}
                    else:event={'lo':max(b0,self.start)*1000,'hi':b1*1000,'source':'partial_minute' if partial else 'minute_range','print_price':None,'at_open':False}
                    possible=possible or event
                    if not partial or (c-level)*d>=-1e-12:definite=event;break
                if definite:break
        result={'possible':possible,'definite':definite};self.cache[key]=result;return result
    def outcome(self,tp,sl):
        T,S=prices(self.r,tp,sl);a=self.first(T,True);b=self.first(S,False);ap,ad=a['possible'],a['definite'];bp,bd=b['possible'],b['definite']
        can_t=ap is not None and (bd is None or ap['lo']<=bd['hi']);can_s=bp is not None and (ad is None or bp['lo']<=ad['hi'])
        # A known first print at a minute open precedes its unknown extrema.
        if ad and ad['at_open'] and bp and bp['lo']>=ad['lo']:can_s=False
        if bd and bd['at_open'] and ap and ap['lo']>=bd['lo']:can_t=False
        outcomes=[]
        if can_t:outcomes.append({'reason':'TP','price':T,'event':a})
        if can_s:outcomes.append({'reason':'SL','price':S,'event':b})
        for x in outcomes:
            for fee in [4,7.2]:
                tag='f4' if fee==4 else 'f72';x[tag]=net(self.r,x['price'],fee);x[tag+'_flat']=net(self.r,x['price'],fee,flat=True)
                p=x['event']['possible']['print_price'];x[tag+'_print']=net(self.r,p,fee) if p is not None and x['event']['possible']==x['event']['definite'] else None
        known=ad is not None or bd is not None
        times=[x['event']['definite']['hi'] if x['event']['definite'] else x['event']['possible']['hi'] for x in outcomes]
        z={'id':self.r['id'],'tp_price':T,'sl_price':S,'tp_k_actual':abs(T-self.r['fill'])/self.r['atr_price'],'sl_k_actual':abs(S-self.r['fill'])/self.r['atr_price'],'outcomes':outcomes,'unknown':not known,'ambiguous':len(outcomes)>1,'latest_label_ms':max(times)/1000 if times else self.end,'first_TP':a,'first_SL':b}
        for tag in ['f4','f72','f4_flat','f72_flat','f4_print','f72_print']:
            values=[x[tag] for x in outcomes if x[tag] is not None];z[tag+'_lower']=min(values) if values else None;z[tag+'_upper']=max(values) if values else None
        z['print_fill_resolved']=known and len(outcomes)==1 and outcomes[0]['f4_print'] is not None
        return z
    def extrema(self,start,end):
        """Movement bounds over a declared interval, independent of exit search."""
        d=1 if self.r['side']=='long' else -1;A=self.r['atr_price'];e=self.r['fill'];lower_high=lower_low=0;upper_high=upper_low=0;high_event=low_event=None;tick_n=0;minute_n=0
        for seg in self.segments:
            if seg['hi']<start or seg['lo']>end:continue
            if seg['kind']=='tick':
                t=seg['t'];p=seg['p'];i=np.searchsorted(t,start*1000,'left');j=np.searchsorted(t,end*1000,'right');t,p=t[i:j],p[i:j];tick_n+=len(t)
                if len(t):
                    u=(p-e)*d/A;ih=int(np.argmax(u));il=int(np.argmin(u));h=max(0,float(u[ih]));l=max(0,-float(u[il]))
                    if h>lower_high:lower_high=h;high_event=[int(t[ih]),int(t[ih])]
                    if l>lower_low:lower_low=l;low_event=[int(t[il]),int(t[il])]
                    upper_high=max(upper_high,h);upper_low=max(upper_low,l)
            else:
                for b in seg['bars']:
                    b0=int(b[0]);b1=b0+60000
                    if b0>=end or b1<=start:continue
                    minute_n+=1;h=max(0,((b[2] if d==1 else b[3])-e)*d/A);l=max(0,-((b[3] if d==1 else b[2])-e)*d/A);upper_high=max(upper_high,h);upper_low=max(upper_low,l)
                    if b0>=start and b1<=end:
                        if h>lower_high:lower_high=float(h);high_event=[b0*1000,b1*1000]
                        if l>lower_low:lower_low=float(l);low_event=[b0*1000,b1*1000]
        return {'MFE_ATR_lower':float(lower_high),'MFE_ATR_upper':float(max(lower_high,upper_high)),'MAE_ATR_lower':float(lower_low),'MAE_ATR_upper':float(max(lower_low,upper_low)),'MFE_time_us':high_event,'MAE_time_us':low_event,'retained_prints':tick_n,'minute_bars':minute_n,'actual_start_ms':start,'actual_end_ms':end}
