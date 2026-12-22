import sys, json, statistics as S
def q(v, p):
    v = sorted(v); return v[min(len(v) - 1, int(round(p * (len(v) - 1))))]
for path in sys.argv[1:]:
    rows = [json.loads(l) for l in open(path)]
    rest = [r["board_rest_deg"] for r in rows]
    dist = [abs(x - 90) for x in rest]
    coast = [r["coast_deg"] for r in rows]
    send = [r["send_s"] for r in rows]
    drv = [r["driver_rest_deg"] - r["board_rest_deg"] for r in rows if r["driver_rest_deg"] is not None]
    print(path, "n", len(rows), "done", sum(r["outcome"] == "done" for r in rows))
    print(f"  under 89.0: {sum(x < 89.0 for x in rest)}  above 91.5: {sum(x > 91.5 for x in rest)}")
    print(f"  rest: median {S.median(rest):.2f}, {min(rest):.2f} to {max(rest):.2f}, sd {S.stdev(rest):.2f}")
    print(f"  dist from 90: median {S.median(dist):.2f}, p90 {q(dist, .9):.2f}")
    print(f"  coast (rest less board at send): median {S.median(coast):.3f}, p10 {q(coast,.1):.3f}, p90 {q(coast,.9):.3f}")
    print(f"  board at send less 90: median {S.median([r['board_send_deg']-90 for r in rows]):.3f}")
    print(f"  start to send: median {S.median(send):.4f} s")
    print(f"  driver rest less board rest: median {S.median(drv):.3f}, max abs {max(map(abs, drv)):.3f}")
    print(f"  load: {min(r['load'] for r in rows):.1f} to {max(r['load'] for r in rows):.1f}; lead {rows[0].get('lead_deg')}")
