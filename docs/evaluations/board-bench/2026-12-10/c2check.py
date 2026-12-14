import json, glob, sys, time, calendar
t0 = calendar.timegm(time.strptime(sys.argv[1], "%Y-%m-%dT%H:%M:%S"))
t1 = t0 + float(sys.argv[2])
rows, nbytes = [], 0
for f in sorted(glob.glob("/home/picar/hw-metrics/hw-*.jsonl")):
    for line in open(f):
        try: row = json.loads(line)
        except ValueError: continue
        if row.get("kind") == "sample" and t0 <= row["wall"] < t1:
            rows.append(row); nbytes += len(line)
secs = {int(r["wall"]) for r in rows}
def g(r, *k):
    for x in k:
        r = r.get(x) if isinstance(r, dict) else None
    return r
cpu = [g(r, "procs", "metrics", "cpu_pct") for r in rows]; cpu = [c for c in cpu if isinstance(c, (int, float))]
rss = [g(r, "procs", "metrics", "rss_mb") for r in rows]; rss = [c for c in rss if isinstance(c, (int, float))]
late = [g(r, "robot", "wheel_loop", "late_ticks") for r in rows]; late = [c for c in late if isinstance(c, int)]
rerr = sum(1 for r in rows if g(r, "robot", "error"))
tj = [g(r, "temp_c", "tj-thermal") for r in rows]; tj = [c for c in tj if isinstance(c, (int, float))]
vin = [g(r, "rails", "VDD_IN", "mw") for r in rows]; vin = [c for c in vin if isinstance(c, (int, float))]
span = t1 - t0
print(json.dumps({
  "window_s": span, "rows": len(rows), "seconds_covered": len(secs), "coverage_pct": round(100 * len(secs) / span, 2),
  "logger_cpu_mean": round(sum(cpu) / len(cpu), 2) if cpu else None, "logger_cpu_max": max(cpu, default=None),
  "logger_cpu_n": len(cpu), "logger_rss_max_mb": max(rss, default=None),
  "late_ticks_first": late[0] if late else None, "late_ticks_last": late[-1] if late else None,
  "late_ticks_max": max(late, default=None), "robot_error_rows": rerr,
  "growth_mb_per_h": round(nbytes / 1e6 * 3600 / span, 2),
  "tj_lo_hi": [min(tj, default=None), max(tj, default=None)],
  "vdd_in_mw_lo_hi": [min(vin, default=None), max(vin, default=None)],
  "mode": g(rows[-1], "robot", "mode") if rows else None}, indent=1))
