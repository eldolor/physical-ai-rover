# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.392.C: the hand drive on the phone (criterion 4), read from board_sampler.py's rows.

    python analyze_hand_drive.py phone-hand-drive.jsonl
"""
import json,datetime,sys
R=[]
for l in open(sys.argv[1]):
    try: R.append(json.loads(l))
    except ValueError: pass
f=lambda t: datetime.datetime.fromtimestamp(t).strftime('%H:%M:%S.%f')[:-4]
print(len(R),'samples',f(R[0]['t']),f(R[-1]['t']), 'max gap s',round(max(b['t']-a['t'] for a,b in zip(R,R[1:])),2))
bad=[r for r in R if 'wheel' not in r]; print('samples without wheel',len(bad),bad[:2])
G=[r for r in R if 'wheel' in r]
seg=[]
for a,b in zip(G,G[1:]):
    if b['wheel']['moving_ticks']>a['wheel']['moving_ticks']:
        if seg and a['t']-seg[-1][1]<0.45: seg[-1][1]=b['t']; seg[-1][2]+=b['wheel']['moving_ticks']-a['wheel']['moving_ticks']
        else: seg.append([a['t'],b['t'],b['wheel']['moving_ticks']-a['wheel']['moving_ticks']])
print('moving segments'); 
for s in seg: print(f(s[0]),f(s[1]),'dur',round(s[1]-s[0],2),'ticks',s[2])
print('total moving s',round(sum(s[1]-s[0] for s in seg),1))
last=G[0]['fired']['wall']; n=0
print('firings')
for r in G:
    w=r['fired']['wall']
    if abs(w-last)>0.01:
        last=w; prev=[(a,b) for a,b in zip(G,G[1:]) if b['wheel']['moving_ticks']>a['wheel']['moving_ticks'] and b['t']<=w+0.25]
        lm=prev[-1][1]['t'] if prev else None
        print(f(w),'last moving sample',f(lm) if lm else None,'age s',round(w-lm,2) if lm else None,r['fired'],r['trip'])
stops=[]
for r in G:
    if r['stop'] and (not stops or abs(stops[-1]['wall']-r['stop']['wall'])>0.01): stops.append(r['stop']); print('stop',f(r['t']),r['stop'])
print('end wheel',G[-1]['wheel'],'refusals',G[-1]['refusals'],'rss max kB',max(r['tailscaled']['rss_kb'] for r in G))
