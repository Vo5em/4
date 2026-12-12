"""Finite OHLC path-envelope research simulator. Never sends orders."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import math
def tick_price(p,tick,up):
    p,t=Decimal(str(p)),Decimal(str(tick))
    return float((p/t).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)*t)
def barriers(r,tp=None,sl=None,mirror=False):
    direction=(1 if r['side']=='long' else -1)*(-1 if mirror else 1);a=r['atr_price'];e=r['fill'];tick=r['tick']
    if tp is None and sl is None and not mirror:return direction,(r['tp']-e)*direction/a,(r['sl']-e)*direction/a
    dt=abs(r['tp']-e) if tp is None else tp*a;ds=abs(r['sl']-e) if sl is None else sl*a
    t=tick_price(e+direction*dt,tick,direction==1);s=tick_price(e-direction*ds,tick,direction==-1)
    return direction,(t-e)*direction/a,(s-e)*direction/a
def replay(r,bars,model,horizon_ms):
    """Returns a path envelope and unresolved flag. No imputed final exit."""
    mirror=model['name']=='MIRROR_CURRENT'
    direction,tp,stop=barriers(r,model.get('tp'),model.get('sl'),mirror)
    e=r['fill'];a=r['atr_price'];tick=r['tick'];n=r['notional'];rate=r['rate'];taker=r.get('taker_rate',.001)
    def price(x):return e+direction*x*a
    def normalized(p):return (p-e)*direction/a
    name=model['name'];arm=model.get('arm_ATR');trail=model.get('trail_ATR');fraction=model.get('fraction')
    if model.get('favorable_exit_ATR') is not None:
        tp=normalized(tick_price(price(model['favorable_exit_ATR']),tick,direction==1))
    be=e*(1+rate)/(1-rate) if direction==1 else e*(1-rate)/(1+rate)
    be=normalized(tick_price(be,tick,direction==1))
    deadline=r['open_ms']+model['minutes']*60000 if 'minutes' in model else None
    states=[{'peak':0.,'stop':stop,'remaining':1.,'legs':()}];terminal=[];max_states=1
    def close(state,p,reason,bar_start,bar_end):
        legs=state['legs']+((state['remaining'],p,reason),)
        gross=sum(n*f*(p/e-1)*direction for f,p,_ in legs)
        base_exit=sum(n*f*p/e*rate for f,p,_ in legs)
        mixed_exit=sum(n*f*p/e*(taker if any(x in why for x in ['SL','TIME','BE','TRAIL']) else rate) for f,p,why in legs)
        all_taker=sum(n*f*p/e*taker for f,p,_ in legs)
        terminal.append({'net':gross-n*rate-base_exit,'mixed_net':gross-n*rate-mixed_exit,'taker_net':gross-n*taker-all_taker,'slip1_net':gross-n*rate-base_exit-n*.0002,'slip2_net':gross-n*rate-base_exit-n*.0004,'gross':gross,'fees':n*rate+base_exit,'reason':reason,'bar_start':max(r['open_ms'],bar_start),'exit_ms':bar_end,'duration_min_low':max(0,(bar_start-r['open_ms'])/60000),'duration_min_high':max(0,(bar_end-r['open_ms'])/60000),'legs':legs})
    def update_peak(st,x):
        st['peak']=max(st['peak'],x)
        if arm is not None and st['peak']>=arm:
            if name=='BE_05ATR' and st['peak']>=be:st['stop']=max(st['stop'],be)
            if trail is not None:st['stop']=max(st['stop'],st['peak']-trail)
    def stop_reason(st):
        if st['stop']>stop+1e-10:return 'TRAIL' if trail is not None else 'BE'
        return 'SL'
    def point(st,x,b0,b1,gap=False):
        if x<=st['stop']+1e-12:
            close(st,price(x if gap else st['stop']),stop_reason(st),b0,b1);return None
        if x>=tp-1e-12:
            # A gap can also execute a partial target before the remaining TP.
            if fraction and st['remaining']==1 and x>=arm and tp>arm:
                st['legs']+=((fraction,price(x),'PARTIAL'),);st['remaining']-=fraction
            close(st,price(x if gap else tp),'TP',b0,b1);return None
        if fraction and st['remaining']==1 and x>=arm:
            st['legs']+=((fraction,price(x),'PARTIAL'),);st['remaining']-=fraction
        update_peak(st,x);return st
    def leg(st,x0,x1,b0,b1):
        if x1>x0:
            if fraction and st['remaining']==1 and x0<arm<=x1 and arm<tp:
                st['legs']+=((fraction,price(arm),'PARTIAL'),);st['remaining']-=fraction
            if x0<tp<=x1:
                close(st,price(tp),'TP',b0,b1);return None
            update_peak(st,x1)
        elif x1<=st['stop']<=x0:
            close(st,price(st['stop']),stop_reason(st),b0,b1);return None
        return st
    first=True;used=0
    for b in bars:
        b0=int(b[0]);b1=b0+60000
        if b1<=r['open_ms']:continue
        if b1>horizon_ms:break
        if not states:break
        used+=1;h,l,c=map(normalized,[b[2],b[3],b[4]])
        if first and b0<r['open_ms']:
            sequences=[[0,c],[0,h,c],[0,l,c],[0,h,l,c],[0,l,h,c]]
        else:
            o=normalized(b[1]);sequences=[[o,h,l,c],[o,l,h,c]]
        next_states=[]
        for state in states:
            for path in sequences:
                st={**state};st=point(st,path[0],b0,b1,gap=True)
                for x0,x1 in zip(path,path[1:]):
                    if st is None:break
                    st=leg(st,x0,x1,b0,b1)
                if st is None:continue
                if deadline is not None and b1>=deadline:
                    close(st,b[4],'TIME',b1,b1);continue
                next_states.append(st)
        unique={}
        for st in next_states:
            key=(round(st['peak'],12),round(st['stop'],12),st['remaining'],st['legs']);unique[key]=st
        states=list(unique.values());max_states=max(max_states,len(states));first=False
    # Distinct states are finite: no sampling of a lucky order, no forced exit.
    result={'id':r['id'],'unknown':bool(states),'known_outcomes':len(terminal),'bars_used':used,'max_alive_states':max_states,'model':name}
    if terminal:
        for field in ['net','mixed_net','taker_net','slip1_net','slip2_net']:
            result[field+'_lower']=min(x[field] for x in terminal);result[field+'_upper']=max(x[field] for x in terminal)
        worst=min(terminal,key=lambda x:x['net']);best=max(terminal,key=lambda x:x['net'])
        result.update(worst=worst,best=best,ambiguous=abs(worst['net']-best['net'])>1e-8,duration_low=min(x['duration_min_low'] for x in terminal),duration_high=max(x['duration_min_high'] for x in terminal),latest_label_ms=max(x['exit_ms'] for x in terminal),reasons=sorted(set(x['reason'] for x in terminal)),definite_win=all(x['net']>0 for x in terminal) and not states,possible_win=any(x['net']>0 for x in terminal))
    else:result.update(ambiguous=False,latest_label_ms=horizon_ms,reasons=[],definite_win=False,possible_win=False)
    return result
