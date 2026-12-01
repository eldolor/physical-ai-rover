"""3.230.A2: the health samples either side of each held forward, and the run-wide baselines.

Read-only. Usage: python -I a2_samples.py DIR RUN T1 T2 ...  (T = epoch of each held push's stall line)
"""
import json
import statistics
import sys

d, run = sys.argv[1], sys.argv[2]
pushes = [float(x) for x in sys.argv[3:]]
S = [json.loads(line) for line in open(f"{d}/{run}.jsonl")]
S = [s for s in S if s.get("epoch")]


def g(s, path, default=None):
    for k in path.split("."):
        if not isinstance(s, dict):
            return default
        s = s.get(k)
    return default if s is None else s


rows = []
for i in range(1, len(S)):
    a, b = S[i - 1], S[i]
    c = lambda k: (g(b, "h.motor_board.command." + k, 0) or 0) - (g(a, "h.motor_board.command." + k, 0) or 0)
    rows.append(dict(
        e=b["epoch"], t=b["t"], sent=c("sent"), failed=c("failed"), refused=c("refused"),
        sz=(g(b, "h.motor_board.stale_zeroed", 0) or 0) - (g(a, "h.motor_board.stale_zeroed", 0) or 0),
        v=g(b, "h.battery.v"), dv=round((g(b, "h.battery.v") or 0) - (g(a, "h.battery.v") or 0), 2),
        link=bool(g(b, "h.motor_board.link_error")), lvl=g(b, "h.battery.level"),
        chk=g(b, "h.battery.checking"), x=g(b, "p.x_m"), y=g(b, "p.y_m"),
        mv=(g(b, "h.wheel_loop.moving_ticks", 0) or 0) - (g(a, "h.wheel_loop.moving_ticks", 0) or 0)))

print("run-wide: samples", len(rows), "failed/sample mean %.2f p90 %d max %d" % (
    statistics.mean(r["failed"] for r in rows), sorted(r["failed"] for r in rows)[int(.9 * len(rows))], max(r["failed"] for r in rows)))
print("  stale_zeroed steps in", sum(r["sz"] > 0 for r in rows), "samples; link_error set in", sum(r["link"] for r in rows),
      "samples; battery levels seen", sorted({r["lvl"] for r in rows}), "checking ever", sorted({str(r["chk"]) for r in rows}))
dvs = [r["dv"] for r in rows if r["mv"] > 20] or [0.0]
print("  dv per 2 s while driving: mean %.3f sd %.3f min %.2f; share <= -0.07: %.3f; share <= -0.11: %.3f" % (
    statistics.mean(dvs), statistics.pstdev(dvs), min(dvs), sum(x <= -0.07 for x in dvs) / len(dvs), sum(x <= -0.11 for x in dvs) / len(dvs)))
fz = [r["failed"] for r in rows if r["mv"] > 20] or [0]
print("  failed per 2 s while driving: mean %.2f; share with 0: %.2f; share >=5: %.2f" % (
    statistics.mean(fz), sum(x == 0 for x in fz) / len(fz), sum(x >= 5 for x in fz) / len(fz)))
for p in pushes:
    print(f"\npush epoch {p}")
    for r in rows:
        if p - 6 <= r["e"] <= p + 4:
            print("  ", {k: r[k] for k in ("t", "sent", "failed", "refused", "sz", "v", "dv", "link", "mv", "x", "y")})
