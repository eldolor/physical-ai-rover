# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/hold_run.py -- 3.230.C: wheels driven and held (traction-stuck).

The Rover at a doormat's lip, 2026-11-27 (3.230.A2): a forward the safety
layer let through, delivered to the board, and the wheels turned less than a
millimetre in a second. Not an obstacle (the lidar saw nothing; the vet
refused nothing), not slip (3.263: the wheels would count on), not a fault.
3.35's stall rule ends a brain verb that way and calls it a block; under a
nav2 goal nothing saw it for 20 s (`brain/explore.py` `STALL_S`).

`HoldRun` is where the APPLIED setpoint (the vetted command the wheel loop
writes) and the MEASURED wheel travel (the encoders, `get_wheel_state()`)
meet. A *hold* is a stretch of at least HOLD_S in which every applied
setpoint asked for a translation of at least MIN_LINEAR_M_S, one way, and
the wheels' mean travel was under HOLD_RATIO of what was asked and under
HOLD_MAX_M. What it is NOT, by construction:

* a vet refusal: the vet's zero is the applied setpoint, under the floor, so
  it ends the stretch (criterion C4 (ii));
* a command under the board's floor speed, a settle pass or a pivot: the
  same (C4 (iii));
* stale feedback: an unusable wheel reading ends the stretch and is counted
  as `no_feedback`, never a hold (C4 (iv));
* a setpoint the board's route did not deliver (3.230.A's H2): the stretch
  still forms, but its verdict is `not_delivered`, a fault, not a place (C1).

Read-only bookkeeping: it vetoes nothing and moves nothing (rule 4). Pure and
thread-safe, as `robot/veto_run.py`: the wheel loop feeds it, request threads
read it.
"""
import math
import threading
from collections import deque
from typing import Optional

# The verb floor (`robot/ros_drive.py` MIN_LINEAR_M_S): slower is no
# translation the board can be held to account for.
MIN_LINEAR_M_S = 0.02
# How long the wheels must be held before it is a hold. 3.35's verb stall is
# 0.6 s of no progress; this one also has the ramp from rest inside it (the
# travel before contact counts against it), so a little longer.
HOLD_S = 1.0
# Held: the wheels' mean travel over the stretch under this share of what the
# applied setpoints asked, and under HOLD_MAX_M (A2's held creeps moved 0 to
# 6 mm; the simulator's step lets a centimetre through after a pause). A 0.6 s
# feedback gap inside a 1 s window of level driving still shows 0.4 s of
# travel (40 %): not one.
HOLD_RATIO = 0.25
HOLD_MAX_M = 0.015
# Samples further apart than this are not one stretch (the wheel loop runs at
# 20 Hz; a late tick is 0.1 s; nav2's stand-in in the sweeps pauses its
# stream about 0.3 s between polls, as a controller's cycle never does).
GAP_S = 0.50
# A hold is reported while its last held sample is at most this old.
REPORT_GAP_S = 1.0
# A hold found again within this of its run's last held sample is that run
# (counted and logged once): longer than HOLD_S, since a blip of travel keeps
# the window un-held for one whole window.
CONTINUE_GAP_S = 1.5
# The verdicts.
TRACTION = "traction"
NOT_DELIVERED = "not_delivered"


def _num(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def wheel_mean_m(w: Optional[dict]) -> Optional[float]:
    """The wheels' mean position as distance (m), or None when the reading
    cannot be used (no encoders, stale feedback: `usable` False)."""
    if not isinstance(w, dict) or not w.get("usable"):
        return None
    try:
        r = _num(w["wheel_radius_m"])
        left = _num(w["left"]["position_rad"])
        right = _num(w["right"]["position_rad"])
    except (KeyError, TypeError):
        return None
    if r is None or left is None or right is None:
        return None
    return r * (left + right) / 2.0


def hold_line(rec: dict) -> str:
    """C1's one line per detection: the setpoint applied, whether the board's
    route delivered it, the wheels' measured speed, the forward clearance and
    its source."""
    clear = rec.get("clearance_cm")
    shown = "none in range" if clear is None else f"{clear:.1f}cm"
    return (f"hold ({rec['verdict']}) for {rec.get('driver') or 'unknown'}: setpoint "
            f"{rec['setpoint_m_s']:+.3f} m/s applied {rec['for_s']:.2f} s, "
            f"{'delivered' if rec['delivered'] else 'NOT delivered'}, wheels measured "
            f"{rec['measured_m_s']:+.3f} m/s ({rec['wheel_m'] * 100:.1f}cm of "
            f"{rec['asked_m'] * 100:.1f}cm), clearance "
            f"{'ahead' if rec['setpoint_m_s'] > 0 else 'astern'} {shown} "
            f"({rec.get('clearance_source') or 'unknown'})")


class HoldRun:
    """Feed `sample()` once a wheel-loop period with the applied setpoint
    (translation, m/s, signed) and the wheel reading taken this period; a
    zero command calls `idle()`. `snapshot()` is the live hold, if any."""

    def __init__(self, hold_s: float = HOLD_S, gap_s: float = GAP_S,
                 report_gap_s: float = REPORT_GAP_S):
        self.hold_s, self.gap_s, self.report_gap_s = hold_s, gap_s, report_gap_s
        self._lock = threading.Lock()
        self._samples: deque = deque()      # (t, wheel mean m, applied m/s, delivered)
        self._run: Optional[dict] = None    # the live hold
        self.holds = 0                      # traction verdicts (runs, not samples)
        self.not_delivered = 0              # held with the route not delivering
        self.no_feedback = 0                # stretches ended by stale feedback
        self.last: Optional[dict] = None    # the last verdict, as logged

    def _clear(self) -> None:
        # The stretch's samples only: a run whose last held sample is within
        # CONTINUE_GAP_S goes on if the hold comes back (a flicker, a pause
        # between pushes at one lip is one hold, counted and logged once).
        self._samples.clear()

    def idle(self) -> None:
        """No translation commanded (a zero, a pure turn, a refusal): the
        stretch is over."""
        with self._lock:
            self._clear()

    def reset(self) -> None:
        """A goal sent or cancelled: what came before was not its own."""
        with self._lock:
            self._samples.clear()
            self._run = None

    def sample(self, t: float, applied_m_s: float, wheels: Optional[dict],
               delivered: Optional[bool] = True, driver: Optional[str] = None,
               clearance=None) -> Optional[dict]:
        """One period. `applied_m_s`: the vetted translation now written to
        the wheels; `wheels`: the reading taken this period (the travel since
        the last sample is the previous setpoint's doing); `delivered`: the
        board's route delivered the setpoints (None: it cannot say -- taken
        as delivered, the serial route and the simulator). `clearance`: a
        callable answering (cm, source) the way this setpoint goes, asked
        only when a hold is first found. Returns the record when a hold is
        found this period (once per run), else None."""
        pos = wheel_mean_m(wheels)
        v = _num(applied_m_s)
        with self._lock:
            if pos is None or _num(t) is None:
                if self._samples:
                    self.no_feedback += 1
                self._clear()
                return None
            if v is None or abs(v) < MIN_LINEAR_M_S:
                self._clear()
                return None
            if self._samples:
                t0, _p0, v0, _d0 = self._samples[-1]
                if (t - t0 > self.gap_s or t < t0
                        or math.copysign(1.0, v) != math.copysign(1.0, v0)):
                    self._clear()
            self._samples.append((t, pos, v, delivered is not False))
            # Keep one sample older than the window, so the window is whole.
            while len(self._samples) > 2 and t - self._samples[1][0] >= self.hold_s:
                self._samples.popleft()
            first = self._samples[0]
            span = t - first[0]
            if span < self.hold_s - 1e-9:
                return None
            asked = 0.0
            for (ta, _pa, va, _da), (tb, _pb, _vb, _db) in zip(self._samples, list(self._samples)[1:]):
                asked += va * (tb - ta)
            moved = pos - first[1]
            progress = moved if asked > 0 else -moved       # along the setpoint
            held = progress < HOLD_RATIO * abs(asked) and abs(moved) < HOLD_MAX_M
            if not held:
                return None
            delivered_all = all(s[3] for s in self._samples)
            verdict = TRACTION if delivered_all else NOT_DELIVERED
            if self._run is not None and t - self._run["last"] <= CONTINUE_GAP_S:
                # One hold, one run, counted and logged once (reviews): a
                # later undelivered sample only marks it not delivered.
                self._run["last"] = t
                self._run["for_s"] = round(t - self._run["start"], 2)
                if not delivered_all and self._run["delivered"]:
                    self._run.update(verdict=NOT_DELIVERED, delivered=False)
                return None
            cm, source = None, None
            if clearance is not None:
                try:
                    cm, source = clearance(v)
                except Exception:  # noqa: BLE001 -- a log line's field, never a decision
                    cm, source = None, "unreadable"
            rec = {"verdict": verdict, "start": first[0], "last": t, "for_s": round(span, 2),
                   "setpoint_m_s": round(v, 3), "asked_m": round(asked, 4),
                   "wheel_m": round(moved, 4), "measured_m_s": round(moved / span, 4),
                   "delivered": delivered_all, "driver": driver,
                   "clearance_cm": None if cm is None else round(float(cm), 1),
                   "clearance_source": source}
            self._run = rec
            if verdict == TRACTION:
                self.holds += 1
            else:
                self.not_delivered += 1
            self.last = dict(rec)
            return dict(rec)

    def snapshot(self, now: float) -> Optional[dict]:
        """The live hold as `GET /world/goal` reports it (C1's fields), or
        None: none, or its last held sample is over `report_gap_s` old."""
        with self._lock:
            run = self._run
            if run is None or now - run["last"] > self.report_gap_s:
                return None
            return {"verdict": run["verdict"], "for_s": run["for_s"],
                    "age_s": round(max(0.0, now - run["last"]), 2),
                    "setpoint_m_s": run["setpoint_m_s"], "wheel_m": run["wheel_m"],
                    "delivered": run["delivered"], "driver": run["driver"],
                    "clearance_cm": run["clearance_cm"], "clearance_source": run["clearance_source"]}

    def status(self) -> dict:
        """For `/health`: counts and the last verdict (a description, M5)."""
        with self._lock:
            return {"holds": self.holds, "not_delivered": self.not_delivered,
                    "no_feedback": self.no_feedback,
                    "last": None if self.last is None else dict(self.last)}
