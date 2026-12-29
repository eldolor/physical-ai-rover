# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.452.B: each new test seen red, by `red_first.py`'s own way (throwaway copies, one fault each).
3.452.A's plants run too: three of them named text that 3.452.B changed, so they are here again.

    python evaluations/goal-lease-3452/red_first_b.py SCRATCH_DIR [PLANT ..]     (commit first)
"""
import concurrent.futures
import importlib.util
import re
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("red_first_3452", Path(__file__).with_name("red_first.py"))
a = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(a)
S, H = a.S, "control/health.py"
MOVED = {
    "a settled loop trusted": (S, '(free or goal_stop["over"] == now_gen)', "free"),
    "no clear answer read as a refusal": (S, "unclear = reply is None and is_autonomy(driver)", "unclear = False and is_autonomy(driver)"),
    "a Stop's hold lifted": (S, 'ours = lease["post_hold"] == now_gen\n            free = goal_stop["ending"] is None ', "ours = free = True "),
}
B = {
    "a refusal's body is not read": (S, "unclear = reply is None and is_autonomy(driver)",
                                     "unclear = (reply or {}).get('accepted') is not True and is_autonomy(driver)"),
    "every error is open": (S, "is_autonomy(driver) and not goal_never_taken(error)", "is_autonomy(driver)"),
    "every error is a refusal": (S, "is_autonomy(driver) and not goal_never_taken(error)", "False"),
    "an error with no request is a refusal": (S, "    except (AttributeError, RuntimeError):      # none, or an error with no request\n        return False",
                                              "    except (AttributeError, RuntimeError):\n        return True"),
    "a failed pose read is open": (S, 'if request.method != "POST" or', "if False and"),
    "a refused connection is open": (S, "if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):", "if False:"),
    "a 401 is open": (S, "if e.response.status_code in (401, 404):", "if e.response.status_code == 404:"),
    "a 404 is open": (S, "if e.response.status_code in (401, 404):", "if e.response.status_code == 401:"),
    "a 503 is open": (S, "return isinstance(body, dict) and bool(body.get(\"error\"))", "return False"),
    "any 503 is a refusal": (S, "return isinstance(body, dict) and bool(body.get(\"error\"))", "return True"),
    "any status is a refusal": (S, "    if e.response.status_code != 503:\n        return False", "    if e.response.status_code != 503:\n        return True"),
    "settled by the first read": (S, "(GOAL_LANDS_S if unclear else GOAL_STOP_SETTLE_S)", "GOAL_STOP_SETTLE_S"),
    "one read only": (S, "if settled_at is None or unclear else None)", "if settled_at is None else None)"),
    "done once it saw the known goal": (S, "                        if not spared:\n                            goal_stop[\"over\"] = gen ",
                                        "                        if spared:\n                            return\n                        if not spared:\n                            goal_stop[\"over\"] = gen "),
    "the id not looked at": (S, 'spared = live and goal_stop["known"] is not None and goal.get("goal_id") == goal_stop["known"]', "spared = False"),
    "every loop spares the first goal": (S, 'spared = live and goal_stop["known"] is not None and goal.get("goal_id") == goal_stop["known"]',
                                         'spared = live and goal.get("goal_id") == "g1"'),
    "the hold stays over a spared goal": (S, 'elif spared and goal_stop["ending"] == gen:\n                            goal_stop["hold"] = False',
                                          'elif spared and goal_stop["ending"] == gen:'),
    "a verb's end holds a spared goal again": (S, 'goal_stop["hold"] = False\n                            goal_stop["ending"] = None\n                    if live',
                                               'goal_stop["hold"] = False\n                    if live'),
    "the loop's end leaves the hold": (S, 'if goal_stop["ending"] == gen:\n                                    goal_stop["hold"] = False',
                                       'if goal_stop["ending"] == gen:\n                                    pass'),
    "the hold binds a verb already turning": (S, '_end_goal_unstopped("unclear", verbs_too=False)', '_end_goal_unstopped("unclear")'),
    "a retired post left to another's lease": (S, "if unclear and (ours or not covered) and", "if unclear and not covered and"),
    "a landed goal still reads as over": (S, "                            goal_stop[\"over\"] = None     # one landed", "                            pass     # one landed"),
    "a shutdown waits for no unclear loop": (S, '            goal_stop["known"] = None       # 3.452.B: nor is',
                                             '            ending = None if goal_stop["unclear"] else ending       # nor is'),
    "a retired id reaches the bridge": (S, 'if over:\n                            return lease_over(person, "refused")', "if False:\n                            pass"),
    "a lease is not looked at": (S, 'covered = lease["gen"] == now_gen and (', "covered = False and ("),
    "an unleased goal of its own is not looked at": (S, '(key is not None and lease["id"] == key[1]))', "False)"),
    "a shutdown spares a goal": (S, '            goal_stop["known"] = None       # 3.452.B: nor is any goal spared now\n', ""),
    "an ended goal is still known": (S, '        goal_stop["known"] = None       # 3.452.B: that goal is over, never spared\n', ""),
    "a canceled goal is still known": (S, '            goal_stop["known"] = None       # 3.452.B: it is being ended\n', "            pass\n"),
    "no id keeps the last": (S, 'goal_stop["known"] = reply.get("goal_id") ', 'goal_stop["known"] = reply.get("goal_id") or goal_stop["known"] '),
    "a new goal does not end the loop": (S, '                                goal_stop["gen"] += 1\n                                goal_stop["hold"] = False',
                                         '                                goal_stop["hold"] = False'),
    "health does not say why": (S, 'goal_stop["why"] = why or goal_stop["why"]', "pass"),
    "health's report leaves the hold out": (H, '            "nav2_hold": body.get("nav2_hold"),\n', ""),
    "the hold is a fault": (H, "    return {\n        \"name\": \"robot\",\n        \"url\": url,\n        \"status\": UNHEALTHY if problems",
                            "    if (body.get(\"nav2_hold\") or {}).get(\"held\"):\n        problems.append(\"held\")\n"
                            "    return {\n        \"name\": \"robot\",\n        \"url\": url,\n        \"status\": UNHEALTHY if problems"),
    "a lapse in the goal route is not recorded": (S, 'return {"accepted": False, **person_stop_refusal(person, latch)}\n                    reply = failed',
                                                  'return {"accepted": False, **person_stop_refusal(person, latch, record=False)}\n                    reply = failed'),
}
# A's own, whose text or meaning is as it was.
a.PLANTS = {**a.PLANTS, **MOVED, **B}

if __name__ == "__main__":
    red = set()
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for name, failed, last in pool.map(lambda n: a.run(n, sys.argv[1]), sys.argv[2:] or ["the branch", "dev", *a.PLANTS]):
            if name != "dev":           # `dev` has no `nav2_hold`, so any test that reads it is red there
                red |= set(failed)
            print(f"{name}: {last}\n    " + "\n    ".join(failed or ["-"]), flush=True)
    every = set(re.findall(r"^def (test_\w+)", (a.REPO / a.TESTS).read_text(), re.M))
    print("never red on a plant:", sorted(every - {re.sub(r"\[.*", "", t) for t in red}) or "none")
