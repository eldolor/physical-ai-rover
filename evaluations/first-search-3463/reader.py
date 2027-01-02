# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""W3's fresh reader, as it wrote it from the section's table and the raw rows alone,
without why.py or its answers; kept as the record. It read rows.jsonl, the 116 judged
rows of why-rows.jsonl.gz less `way`, `view_state` and the like, and its answers.json is reader.json.

Give each row of rows.jsonl one cause, 1-7, by the words of TABLE.md.
Each question is asked of every thing of the target's name; one yes is enough,
except cause 2, which needs all."""
import json

def causes(r):
    grid, seen = r["map"].split("/"), r["seen"].split("/")
    n = len(r["things"])
    pictured = {i for f in r["frames"] for i in f[5]}
    on_map = [grid[y][x] != "?" for x, y in r["things"]]
    was_seen = [seen[y][x] == "1" for x, y in r["things"]]
    done = r["outcome"] == "exhausted"
    limit = r["outcome"] == "out_of_budget"
    each = range(n)
    q = {
        1: bool(pictured),
        2: all(not r["viewing"][i] for i in each),
        3: any(was_seen[i] and i not in pictured for i in each),
        4: done and any(on_map[i] and not was_seen[i] for i in each),
        5: done and any(not on_map[i] for i in each),
        6: limit and any(not was_seen[i] for i in each),
    }
    return [c for c in sorted(q) if q[c]]

def main():
    out = []
    with open("rows.jsonl") as fh:
        for line in fh:
            r = json.loads(line)
            fits = causes(r)
            out.append({k: r[k] for k in ("seed", "house", "k", "find")}
                       | {"cause": fits[0] if fits else 7, "fits": fits})
    with open("answers.json", "w") as fh:
        json.dump(out, fh, indent=1)

if __name__ == "__main__":
    main()
