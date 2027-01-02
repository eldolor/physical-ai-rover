# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.B: can `count.py judge` fail? On made-up rows a good set is met, and each planted fault makes its own bar not met. Then bar 6's
`same()` on a made-up recording, whole and with samples that the estimator never got.

    python evaluations/imu-dies-frames-come-3461/judge_check.py"""
# ruff: noqa: E501, E701, E702, E731
import contextlib
import copy
import io
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import count as c  # noqa: E402


def good():
    rows=[]
    for bar,(f,cases,sides) in c.CASES.items():
        for case,n in cases.items():
            for side in sides:
                for i in range(n):
                    r={"bar":bar,"case":case,"side":side,"seed":i,"at":"abc" if side=="built" else c.BEFORE}
                    d=case.split()[0]
                    r.update({"1":dict(minutes=20.1,deaths=0,trips=0,alerts=0,refused=0,moves=20,went=20),
                     "2":dict(minutes=5.1,deaths=0,trips=0,far_m=60.,refused=0,alerts=0,rounds=35,**({"same":dict(frames=6000,angles_differ=0,answers_differ=0,limits=9,trips=0,withheld=0,after_death=0)} if side=="built" else {})),
                     "3":dict(refused_s=.45,told_s=.44,rule="x",right_rule=True,says="",turned=True,trips=0,gone_m=.04,dead_before=0,last_new_s=.05),
                     "4":dict(died_m=None if d=="ok" else .3 if case.endswith("far") else .03,over=False,ended=True,trips=int(d=="ok"),left_m=.1,closest_m=-.04,says=["tilt: x"],**({"same":dict(frames=200,angles_differ=0,answers_differ=0,limits=9,trips=int(d=="ok"),withheld=0,after_death=50)} if side=="built" else {})),
                     "7":dict(went=True,told_s=.5),
                     "8":dict(asked=250,free=0,trips=0,lived_frames=14,held_frames=20) if case.endswith("blink") else dict(free_s=1.6,error_deg=.1,true_pitch=-6. if case.endswith("tipped") else 0.,tripped=True,refused_again=0),
                     "9":dict(state="no_imu",dead=None,unusable=False,deaths=0,refusals=0,went=True),
                     "10c":dict(step_s=1.33,looked=True,died_into_s=None if case=="ok" else .5,told_s=None if case=="ok" else .5,right_rule=case!="ok",alerts=0,last_new_s=.05),
                     "12":dict(refused_s=.45,dead_s=.45,false_trip=False,trip=0,backed_m=0.,last_new_s=.05)}[bar])
                    rows.append(r)
    return rows
bad = []


def tell(ok, *what):
    print("ok " if ok else "BAD", *what)
    if not ok:
        bad.append(what)


def run(rows):
    o=io.StringIO()
    with contextlib.redirect_stdout(o):
        try: ok=c.judge(rows)
        except Exception as e: return {"raised":repr(e)},False
    return {json.loads(l)["bar"]:json.loads(l)["met"] for l in o.getvalue().splitlines() if "bar" in json.loads(l)},ok
base=good(); m,ok=run(base); print("good set",ok,[b for b,x in m.items() if not x]); assert ok
def plant(bar,name,change,side="built",case=None,hits=None,expect=None):
    rows=copy.deepcopy(base); r=next(r for r in rows if r["bar"]==bar and r["side"]==side and (case is None or r["case"]==case))
    change(r,rows); m,ok=run(rows); want=expect or bar
    tell(not ok and m.get(want) is False,bar,name,m.get("raised") or [b for b,x in m.items() if not x])
up=lambda **k:(lambda r,rows:r.update(k))
plant("3","missed answer",up(refused_s=None)); plant("3","late",up(refused_s=.61)); plant("3","no turn",up(turned=False))
plant("3","told late in a false trip",lambda r,rows:rows.append({**r,"false_trip":{"end":"front"},"told_s":.9}),expect="10, what is told")
plant("3","not told in a false trip",lambda r,rows:rows.append({**r,"false_trip":{"end":"front"},"told_s":None}),expect="10, what is told")
plant("3","wrong rule",up(right_rule=False),expect="10, what is told")
plant("8","tripped when back",up(free_s=None,error_deg=False,tripped_when_back={})); plant("8","error",up(error_deg=-1.1)); plant("8","no pitch",up(error_deg=False)); plant("8","free early",up(free_s=1.3))
plant("8","tipped did not trip",up(tripped=False),case="hold tipped"); plant("8","refused again",up(refused_again=1)); plant("8","not tipped",up(true_pitch=0.),case="hold tipped"); plant("8","blink not asked",up(asked=0),case="hold blink"); plant("8","blink never lived",up(lived_frames=0),case="hold blink"); plant("8","blink never died",up(held_frames=1),case="gyro blink"); plant("8","blink free",up(free=1),case="hold blink")
plant("4","near past the line",up(died_m=-.05),case="hold near"); plant("4","far too far",up(died_m=2.0),case="hold far",side="dev"); plant("4","never died",up(died_m=None),case="hold far")
plant("4","over far",up(over=True),case="hold far"); plant("4","over near",up(over=True),case="hold near"); plant("4","control stopped short",up(closest_m=.3),case="ok -"); plant("4","stopped by another",up(says=["obstacle"]),case="hold far"); plant("4","said nothing",up(says=[]),case="hold far")
for k in ("withheld","angles_differ","answers_differ"): plant("4",k,lambda r,rows,k=k:r["same"].update({k:1}),case="hold far",expect="6")
plant("7","later",up(told_s=.56)); plant("7","never",up(told_s=None)); plant("9","refused",up(refusals=1)); plant("1","alert",up(alerts=1)); plant("1","did not go",up(went=19)); plant("2","short way",up(far_m=20.)); plant("2","death",up(deaths=1))
plant("10c","late",up(told_s=.91)); plant("10c","after the step",up(died_into_s=1.6)); plant("10c","healthy alert",up(alerts=1),case="ok"); plant("10c","no look",up(looked=False))
plant("12","late",up(refused_s=.61)); plant("12","never",up(refused_s=None))
def many(r,rows):
    for x in [x for x in rows if x["bar"]=="12" and x["side"]=="built"][:41]: x["false_trip"]=True
plant("12","10.25 points more",many)
plant("3","void and not done again",up(void=True)); plant("7","void and not done again",up(void=True))
tell(run(base+[{**r,"void":True,"refused_s":None,"told_s":9.} for r in base if r["bar"]=="3"][:5])[1],"3","void rows are left out")
# what is still to do of a run, from its rows alone
V,F,G=dict(void=True),dict(false_trip={"end":"front"}),dict(told_s=.4)
for name,bar,rows,want in (("nothing yet","3",[],3),("good","3",[G],None),("void","3",[V],3),("two void","3",[V,V],3),("three void","3",[V]*3,None),("false trip","3",[F],1003),("trip, void","3",[F,V],1003),("trip, three void","3",[F,V,V,V],None),
                          ("three trips","3",[F]*3,None),("a void false trip","3",[{**V,**F}],3),("trip, bar 12","12",[F],None),("broke","3",[dict(broke="x")],None),("late and broke","3",[dict(broke="x",void=True)],3)):
    got=c.following((bar,"a","built",3),rows)
    tell((got and got[3])==want,"to do:",name,got)
ONE="one build, committed, and no run twice"
plant("3","told too soon",up(told_s=.3)); plant("3","told too soon",up(told_s=.3),expect="10, what is told"); plant("3","refused too soon",up(refused_s=.3)); plant("3","dead before",up(dead_before=1)); plant("12","too soon",up(dead_s=.3)); plant("10c","too soon",up(told_s=.3))
plant("4","control went over",up(over=True),case="ok -")
plant("1","another build",up(at="def"),expect=ONE); plant("1","the same run twice",lambda r,rows:next(x for x in rows if x is not r and x["bar"]=="1" and x["case"]==r["case"]).update(seed=r["seed"]),expect=ONE)
for r in base: r.update(at="abc-dirty") if r["side"]=="built" else None
tell(run(base)[0][ONE] is False,ONE,"dirty")
for r in base: r.update(at="abc") if r["side"]=="built" else None
for b in c.CASES:
    plant(b,"broke",up(broke="x")); plant(b,"a run missing",lambda r,rows:rows.remove(r))


def rec(skip):
    est,got=c.dev_estimator(),{"arrived":[],"samples":[],"calls":[{"t":5.0,"call":"unusable","args":[],"att":{"usable":True,"pitch_deg":0,"roll_deg":0,"pitch_rate_dps":0,"roll_rate_dps":0,"age_s":0,"dead":"gyro_repeats"}}]}
    rng=random.Random(1)
    for i in range(300):
        f=[int(rng.gauss(0,9)),0,8192,0,int(rng.gauss(0,9)),0]
        if not skip(i):
            est.update(dict(zip(("ax","ay","az","gx","gy","gz"),f)),i*.05,0.); got["samples"].append([i*.05,*f,0.,est.pitch,est.roll,est.pitch_rate,est.roll_rate])
        got["arrived"].append(f)
    class P:
        def get(s,_): return s
        def json(s): return got
    return c.same(type("S",(),{"person":P()})())
for n,f in (("all fed",lambda i:False),("none after the death",lambda i:i>100),("one in the middle",lambda i:i==150)): got = rec(f); tell((not got["withheld"]) == (n == "all fed"), "6", n, got)


class Stub:
    """A stack whose guard trips LATE s after a death that is never told (bar 3), or LATE s after the IMU is back (bar 8; it is called dead for 1.6 s)."""
    def __init__(self, **_):
        self.died = self.back = None
        self.trips, self.person, self.body, self.last_new_s = 0, self, self, 0.05

    def imu(self, how):
        t = c.now()
        self.died, self.back = (self.died, t) if how == "ok" else (t, None)
        return t

    def tick(self):
        if BAR == "8" and self.back and c.now() - self.back > LATE:
            self.trips = 1

    def look(self):
        self.tick()
        return {"x_m": 0.0, "heading_deg": 0.0, "trips": self.trips, "pitch": 2.5, "true_pitch": -6.0 if case.endswith("tipped") else 0.0}

    def dead(self):
        return BAR == "8" and self.died and (self.back is None or c.now() - self.back < 1.6)

    def http(self, *_):
        return self

    def put(self, *_, **__):
        return self

    def get(self, *_):
        return self

    def wheels(self, v):
        self.tick()
        if not self.trips and self.dead():
            return {"reason": "tilt_unusable: the IMU is dead (accel_repeats)"}
        if self.trips or BAR == "3" and self.died and c.now() - self.died > LATE:
            self.trips = 1
            return {"reason": "tilt: backing away (the front dipped 0.7cm)"}
        return {"reason": None}

    def post(self, *_, **__):
        return self

    def json(self):
        return {"executed": True, "back": self.back, "heading_deg": 0.0}

    def close(self):
        pass


c.m.Stack = Stub
c.tilt = lambda s, _=None: (c.now(), {"unusable": bool(s.dead()), "dead": "accel_repeats" if s.dead() else None, "trips": s.trips, "last_trip": {"end": "front"}, "state": "watching"}, {"imu_deaths": 0})
rng = random.Random(1)
rng.noise = "1"
for BAR, case, LATE, left_out in (("3", "hold standing", 1.0, False), ("3", "hold standing", 0.3, True), ("8", "hold", 0.5, False), ("8", "hold", 1.6, False), ("8", "hold tipped", 0.5, False)):
    row = {"bar": BAR, "case": case, "side": "built", "seed": 0, "at": "abc", **c.CASES[BAR][0](None, case, rng, False)}
    m, _ = run([r for r in base if (r["bar"], r["case"], r["seed"]) != (BAR, case, 0)] + [row])
    tell(bool(row.get("false_trip")) == left_out and m[BAR] is False, BAR, case, "a trip at", LATE, row)       # left out: the run is missing until another seed takes its place
sys.exit(1 if bad else 0)
