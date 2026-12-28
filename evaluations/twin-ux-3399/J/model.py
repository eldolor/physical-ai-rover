# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.J on paper: how often C's `false_reports.py` samples the card between
a move that ends a stand-still and the page clearing it.

    python evaluations/twin-ux-3399/J/model.py [endings]

A model, not a measurement. Its inputs are the timings `run.py` recorded
(simulator, cloud container, Chromium): the script reads odometry every
0.281 s and the card in every second pass, 15 to 25 ms after that pass's
odometry answer; the page's odometry read takes 5 to 17 ms, now and then 40.
The simulator's moves are jumps past 2 cm or 2 degrees, so the page and the
script see the same move, each at its first read after it. A sample is false
when the script's read has the move and the card, read next, does not.
"""
import random
import sys

LOOP_S, RUNS = 0.281, 200_000


def read_s(r):
    return r.uniform(0.005, 0.017) if r.random() < 0.95 else r.uniform(0.017, 0.045)


def ending(r, gap_s, timer_s):
    """False samples at one ending. The move is at 0."""
    # The page: reads start `gap_s` after the last landed (None: every 0.7 s).
    took = read_s(r)
    period = 0.7 if gap_s is None else (max(0.010, took) if gap_s == "own" else gap_s) + took
    clear = r.uniform(0, period) + took / 2          # served after the move, then landed
    if timer_s:
        # Redrawn by the timer, or by the next status poll 0.68 s on.
        clear += min(r.uniform(0, timer_s), 0.68)
    # The script: a card pass every second loop, its odometry read just before.
    t, false = r.uniform(0, 2 * LOOP_S), 0
    while t + r.uniform(0.015, 0.025) < clear:
        false += 1
        t += 2 * LOOP_S
    return false


def main(endings):
    r = random.Random(3399)
    print(f"{'page':34} {'false/ending':>12} {'P(0 in %d endings)' % endings:>20} {'reads/s':>8}")
    for name, gap, timer in [("today: 0.7 s read, 1 s timer", None, 1.0),
                             ("redraw on landing alone", None, 0),
                             ("and 250 ms between reads", 0.25, 0), ("100 ms", 0.1, 0),
                             ("50 ms", 0.05, 0), ("25 ms", 0.025, 0), ("10 ms", 0.01, 0), ("0 ms", 0.0, 0),
                             ("10 ms, or as long as the read took", "own", 0)]:
        got = [ending(r, gap, timer) for _ in range(RUNS)]
        clean = sum(1 for g in got if not g) / RUNS
        rate = 1 / 0.7 if gap is None else 1 / ((0.0125 if gap == "own" else gap) + 0.0115)
        print(f"{name:34} {sum(got) / RUNS:12.3f} {clean ** endings:20.2f} {rate:8.1f}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 7)
