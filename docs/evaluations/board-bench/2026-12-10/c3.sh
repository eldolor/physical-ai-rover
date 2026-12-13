T0=$(date +%s.%N)
sudo -n systemctl restart picar-stack
for i in $(seq 1 1200); do
  if curl -s -m1 -o /dev/null -w "%{http_code}" localhost:8000/health | grep -q 200; then break; fi
  sleep 0.25
done
TA=$(date +%s.%N)
sleep 20
python3 - "$T0" "$TA" <<'PY'
import json, glob, sys
t0, ta = float(sys.argv[1]), float(sys.argv[2])
rows = []
for f in sorted(glob.glob("/home/picar/hw-metrics/hw-*.jsonl")):
    for line in open(f):
        try: r = json.loads(line)
        except ValueError: continue
        if r.get("kind") == "sample" and t0 - 5 <= r["wall"] <= ta + 20: rows.append(r)
secs = sorted({int(r["wall"]) for r in rows})
gaps = [b - a for a, b in zip(secs, secs[1:]) if b - a > 1]
err = [r for r in rows if isinstance(r.get("robot"), dict) and "error" in r["robot"]]
back = next((r["wall"] for r in rows if r["wall"] >= ta and not (isinstance(r.get("robot"), dict) and "error" in r["robot"])), None)
print(json.dumps({"restart_to_answer_s": round(ta - t0, 1), "rows": len(rows), "gaps_over_1s": gaps,
  "rows_robot_unreachable": len(err), "first_error": err[0]["robot"]["error"][:80] if err else None,
  "back_in_rows_after_answer_s": round(back - ta, 2) if back else None}, indent=1))
PY
