import json, glob, sys
sys.path.insert(0, "/home/picar/vision-picar-service")
from tools.jetson.hw_rollup import metrics_of
p = glob.glob("/home/picar/hw-metrics/rollups/mission-*.json")[0]
r = json.load(open(p))
rows = []
for f in sorted(glob.glob("/home/picar/hw-metrics/hw-*.jsonl")):
    for line in open(f):
        try: row = json.loads(line)
        except ValueError: continue
        if row.get("kind") == "sample" and r["start_wall"] <= row["wall"] <= r["end_wall"]:
            rows.append(row)
ext = {}
for row in rows:
    for n, (v, _) in metrics_of(row).items():
        lo, hi = ext.get(n, (v, v)); ext[n] = (min(lo, v), max(hi, v))
bad = [n for n, s in r["metrics"].items() if ext.get(n) != (s["lo"], s["hi"])]
print("rollup", r["id"], "part", r["part"], "rows", r["rows"], "rows in window", len(rows),
      "metrics", len(r["metrics"]), "mismatch", bad, "end_wall", r["end_wall"])
print("tj", r["metrics"]["temp.tj"], "robot.cpu", r["metrics"].get("proc.robot.cpu"))
