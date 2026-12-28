# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.434.F: a brain told to stop while a mission runs stops the robot first.

uvicorn runs an app's shutdown hooks only once every open connection has
closed, so a `/stop` sent from a hook waits on them. `ShutdownStop` sends it at
the signal, the way the robot server stops itself (3.268): a handler chained in
front of uvicorn's sets an Event, and a thread started at start-up does the
rest. The hook (`brain_server._finish_ended_mission`) is the fallback for an app
stopped with no signal, and waits for what this started.

It only stops and refuses: no motion command is sent from here. Every thread is
a daemon, so none keeps the brain alive, and none begins a `/stop` once the hooks
are done (`over`). One begun before, or an end already in hand, may still send
its own then, if the hooks gave up on it.
"""

import logging
import signal
import threading
import time
from typing import Callable, Optional

from control.mission_runner import call_with_timeout
from control.remote_robot import VOID_TIMEOUT_S, StartUnanswered
from control.stop_sent import StopSent
from robot.interface import DRIVER_MANUAL, driver_priority

logger = logging.getLogger("shutdown_stop")

SIGNALS = (signal.SIGTERM, signal.SIGINT)
# While a move the brain sent before the door shut is unanswered, this often.
REPEAT_S = 0.1
# A repeat is not waited for past this: the next one is sent beside it.
REPEAT_STOP_S = 1.0
# The read of who drives, before each repeat.
HOLDER_READ_S = 0.5
# 3.399.R: a start whose resume got no answer is voided again this often.
VOID_EVERY_S = 1.0
# 3.448: the shutdown hook's tries at the same, to its own deadline.
HOOK_VOID_EVERY_S = 0.5
# The hook's one relatch, and never over half of what is left: the void after it
# needs the rest.
HOOK_RELATCH_S = 2.0
JOIN_SLACK_S = 0.05
END_REASON = "the brain is shutting down"


class ShutdownStop:
    """One per brain. `state` is the brain server's own mission state."""

    def __init__(self, state: dict):
        self._state = state
        self._lock = threading.Lock()
        self._began = False
        self.over = threading.Event()               # the hooks are done
        self._threads: list = []
        self._launched = threading.Event()          # `begin()` has started them all
        self._installed: Optional[dict] = None
        # A person's Stop a start has lifted, until its mission runs.
        self._lifted: Optional[str] = None
        self._no_lift_in_flight = threading.Event()
        self._no_lift_in_flight.set()
        # 3.399.R: the ID of a start with no answer, until its void has one.
        self._voiding: Optional[str] = None

    @property
    def waiting(self) -> bool:
        """3.399.R: a start may have lifted a person's Stop and the robot
        server has not said. No other start until its void is answered."""
        return self._voiding is not None

    @property
    def began(self) -> bool:
        """The brain is stopping: no start, no late confirmation."""
        return self._began

    # ---------- the signal ----------

    def install(self) -> None:
        """Only from the main thread, and only over a Python handler (under
        uvicorn, its `handle_exit`), as robot/server.py's. The handler sets an
        Event and calls the one it replaced: it runs between two bytecodes of
        the event loop's thread, which may hold any lock."""
        if threading.current_thread() is not threading.main_thread():
            return
        fired, got = threading.Event(), {"signum": None}

        def waiter():
            fired.wait()
            if got["signum"] is not None:
                self.begin(f"signal {got['signum']}")

        replaced = {}
        for sig in SIGNALS:
            prev = signal.getsignal(sig)
            if not callable(prev):
                continue

            def on_signal(signum, frame, prev=prev):
                try:
                    if got["signum"] is None:
                        got["signum"] = signum
                        fired.set()
                finally:
                    prev(signum, frame)
            signal.signal(sig, on_signal)
            replaced[sig] = (prev, on_signal)
        if replaced:
            threading.Thread(target=waiter, daemon=True, name="shutdown-signal").start()
            self._installed = {"replaced": replaced, "fired": fired}

    def uninstall(self) -> None:
        installed, self._installed = self._installed, None
        if installed is None:
            return
        for sig, (prev, ours) in installed["replaced"].items():
            if signal.getsignal(sig) is ours:
                signal.signal(sig, prev)
        installed["fired"].set()                    # no signal came: the waiter just ends

    # ---------- the stop ----------

    def begin(self, why: str) -> None:
        """Stop the robot and end the mission. Once; waits for nothing."""
        with self._lock:
            first, self._began = not self._began, True
        if not first:
            self._launched.wait(1.0)        # a signal's, still starting them: no I/O in it
            return
        try:
            self._launch(why)
        finally:
            self._launched.set()

    def _launch(self, why: str) -> None:
        runner, robot = self._state.get("runner"), self._state.get("robot")
        self._no_person(runner)
        door = getattr(robot, "door", None)
        in_flight = door.shut() if door is not None else 0
        alive = _not_finished(runner)
        starting = self._state.get("building") is not None or bool(self._state.get("nogo_starting"))
        logger.info("the brain is stopping (%s): door shut, %d in flight, mission %s", why, in_flight,
                    "alive" if alive else "starting" if starting else "none")
        if robot is None or not (alive or starting or in_flight):
            return              # a stop here would only end a person's verb
        # Paused under a person's hand: the one /stop is the runner's own.
        paused = alive and getattr(runner, "paused", False) is True
        if not paused:
            # Its own, whatever the runner does: an end already begun sends no
            # second one, and a start has no runner yet.
            self._run_or_here(self._stop_once, robot, name="shutdown-stop")
        if alive:
            self._run_or_here(self._end, runner, name="shutdown-end")
        if in_flight and not paused:
            try:
                self._run(self._repeat, robot, door, name="shutdown-repeat")
            except RuntimeError:        # each repeat needs a thread too
                logger.exception("no thread to repeat the shutdown's /stop")

    def end_late(self, runner) -> None:
        """A runner that started as the signal landed, after `begin()` had
        looked: by its own start, and again by the hook. The door was shut, so it has not moved."""
        if runner is not None and runner.is_running():
            self._no_person(runner)
            self._run_or_here(self._end, runner, name="shutdown-end")

    def settle(self, within_s: float) -> bool:
        """Whether the direct stop and the repeats are done, waited for."""
        by = time.monotonic() + within_s
        waited = [t for t in self._threads if t.name in ("shutdown-stop", "shutdown-repeat")]
        for t in waited:
            t.join(max(0.0, by - time.monotonic()))
        return not any(t.is_alive() for t in waited)

    def _run(self, fn: Callable, *args, name: str) -> threading.Thread:
        thread = threading.Thread(target=fn, args=args, daemon=True, name=name)
        thread.start()
        self._threads.append(thread)        # started: `settle()` joins it
        return thread

    def _run_or_here(self, fn: Callable, *args, name: str) -> None:
        """With no thread to be had, on this one: a `/stop` never sent is the worse
        error, and one that raised here would end the hook before its other waits."""
        try:
            self._run(fn, *args, name=name)
        except RuntimeError:
            logger.exception("no thread for %s: it runs here", name)
            fn(*args)

    @staticmethod
    def _no_person(runner) -> None:
        """3.99: no person's Stop asked for this end."""
        if runner is not None and not getattr(runner, "operator_stopped", False):
            runner.loop_cancelled = True

    def _end(self, runner) -> None:
        if self.over.is_set():
            return
        try:
            runner.stop(END_REASON)
        except Exception:  # noqa: BLE001 -- the hook's other waits still have to come
            # It starts threads before its `/stop`: with none to be had it sends none.
            logger.exception("ending the mission at the shutdown failed")
            sent = getattr(runner, "end_stop", None)
            if isinstance(sent, StopSent) and not sent.done.is_set():
                sent.settle(self._stop_once(self._state.get("robot")))

    def _stop_once(self, robot) -> Optional[BaseException]:
        """Why the robot server did not take it, or None."""
        if self.over.is_set():
            return RuntimeError("the brain is gone")
        try:
            robot.stop()
        except Exception as e:  # noqa: BLE001 -- the robot server's watchdog is what is left
            logger.warning("the shutdown's /stop did not reach the robot: %s", e)
            return e
        return None

    def _repeat(self, robot, door) -> None:
        """A move on the wire when the door shut may be handled after the
        first `/stop`, and the robot server would run it. So a `/stop` again
        until it is answered, and one after; none once a person drives, whose
        verb a stop would end too."""
        answered = False
        while not (answered or self.over.is_set()):
            answered = door.wait_quiet(REPEAT_S)
            if self._person_drives(robot):
                logger.info("a person drives: the shutdown repeats no /stop")
                return
            if self.over.is_set():
                return
            try:
                call_with_timeout(robot.stop, timeout_s=REPEAT_STOP_S)
            except Exception as e:  # noqa: BLE001 -- the next one tries again
                logger.warning("a repeated /stop failed: %s", e)

    @staticmethod
    def _person_drives(robot) -> bool:
        """False when it cannot be read: the brain's own move left running is
        worse than a person's verb cut."""
        try:
            holder = call_with_timeout(robot.get_health, timeout_s=HOLDER_READ_S).get("authority_holder")
        except Exception:  # noqa: BLE001 -- see above
            return False
        return holder is not None and driver_priority(holder) == DRIVER_MANUAL

    # ---------- a start in flight ----------

    def lift(self, resume: Callable[[], Optional[str]]) -> Optional[str]:
        """A start's `resume_autonomy()`, which lifts a person's Stop: not once
        the brain is stopping, and remembered until the mission runs."""
        with self._lock:
            if self._began:
                return None
            self._no_lift_in_flight.clear()
        try:
            self._lifted = self.ask(resume)
            return self._lifted
        finally:
            self._no_lift_in_flight.set()

    def ask(self, start: Callable):
        """3.399.R: a start's one call to the robot server. With no answer its
        ID is held here before anyone hears of the failure, and voided until
        the robot server answers or this process ends (then it is lost: the
        safety spec's "Not covered")."""
        try:
            return start()
        except StartUnanswered as e:
            if getattr(self._state.get("robot"), "void_start", None) is not None:
                self._voiding = e.start_id
                self._run(self._void, e.start_id, name="void-start")
            raise

    def hold_put_back(self, start_id: Optional[str]) -> bool:
        """3.448: a refused start's put-back got no answer. The start's ID is held
        as one with no answer is, and undone by the same thread: the robot server's
        marks decide whether the Stop goes back, so a newer one, or a later start,
        wins. False: this robot client cannot (it is as it was before 3.448)."""
        if not start_id or getattr(self._state.get("robot"), "void_start", None) is None:
            return False
        self._voiding = start_id            # no start until it is answered
        try:
            self._run(self._void, start_id, name="void-start")
        except RuntimeError:                # no thread to be had: nothing would ever answer it
            self._voiding = None
            return False
        self._lifted = None                 # a shutdown undoes it by this ID, no other
        return True

    def _void(self, start_id: str) -> None:
        while not self._void_once(start_id):
            if self.over.wait(VOID_EVERY_S):
                return
        logger.info("the start with no answer is undone on the robot server")

    def _void_once(self, start_id: str) -> bool:
        if not self._state["robot"].void_start(start_id):
            return False
        if self._voiding == start_id:
            self._voiding = None
        return True

    def lift_settled(self) -> None:
        """Its mission runs, or the Stop was put back."""
        self._lifted = None

    def put_back_lifted(self, within_s: float) -> bool:
        """The hook's: a start uvicorn canceled never reached its own
        `put_back()`, and the event loop is held. False: not known put back."""
        by = time.monotonic() + within_s
        robot = self._state.get("robot")
        start_id = getattr(robot, "start_id", None)
        can_void = start_id is not None and hasattr(robot, "void_start")
        settled = self._no_lift_in_flight.wait(within_s / 2 if can_void else within_s)
        if can_void and (not settled or self.waiting):
            # 3.399.R: its resume is still out, or got no answer. Voided first,
            # it lifts nothing when it lands; voided after, it is undone.
            return self._void_until(start_id, by)
        if not settled:
            return False
        lifted = self._lifted
        relatch = getattr(robot, "relatch_autonomy", None)
        if not lifted or relatch is None:
            return True
        left = by - time.monotonic()
        # 3.448: handled late, with a void after it, it undoes the start once.
        wait_s = min(HOOK_RELATCH_S, left / 2) if can_void else left
        try:
            call_with_timeout(relatch, lifted, timeout_s=max(0.01, wait_s))
        except Exception as e:  # noqa: BLE001 -- named by the hook
            logger.warning("a person's Stop could not be put back: %s", e)
            return can_void and self._void_until(start_id, by)
        self.lift_settled()
        return True

    def put_back_beside(self, within_s: float) -> Callable[[], bool]:
        """3.448: `put_back_lifted()` on a thread of its own. The answer waits for
        it, to the same deadline. With no thread to be had, one void at once."""
        by, got = time.monotonic() + within_s, []
        try:
            thread = self._run(lambda: got.append(self.put_back_lifted(within_s)), name="shutdown-put-back")
        except RuntimeError:
            done = self._void_inline(within_s)
            return lambda: done

        def answer() -> bool:
            thread.join(max(0.0, by - time.monotonic()) + JOIN_SLACK_S)
            return got == [True]
        return answer

    def _void_inline(self, within_s: float) -> bool:
        """One void on this thread, bounded by its own limit alone: none is sent with
        less than that left. False: not known put back."""
        if not (self._lifted or self.waiting or not self._no_lift_in_flight.is_set()):
            return True
        robot = self._state.get("robot")
        start_id = getattr(robot, "start_id", None)
        if start_id is None or not hasattr(robot, "void_start") or within_s < VOID_TIMEOUT_S:
            return False
        try:
            return self._void_once(start_id)
        except Exception as e:  # noqa: BLE001 -- named by the hook
            logger.warning("a start could not be voided at shutdown: %s", e)
            return False

    def _void_until(self, start_id: str, by: float) -> bool:
        """3.448: the hook's void, tried until it is answered or `by`."""
        while True:
            try:
                if call_with_timeout(self._void_once, start_id,
                                     timeout_s=max(0.01, by - time.monotonic())):
                    return True
            except Exception as e:  # noqa: BLE001 -- named by the hook
                logger.warning("a start could not be voided at shutdown: %s", e)
            left = by - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(HOOK_VOID_EVERY_S, left))


def _not_finished(runner) -> bool:
    """A mission that runs, or whose end has not sent its own stop yet
    (`is_running()` turns first; `finished` is the end's last act)."""
    if runner is None:
        return False
    finished = getattr(runner, "finished", None)
    return runner.is_running() or (finished is not None and not finished.is_set())
