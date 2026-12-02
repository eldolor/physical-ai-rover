"""3.297.1: `AskLabeller.known_rooms` caches its layer on the labeller's
seeds. Since 3.70.S7 seeds can be dropped, so a length is not a key: one
dropped and one added leaves the count where it was and the layer stale."""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))


def _ask_labels():
    root = os.path.join(HERE, "..", "evaluations", "goal-learn-396")
    if root not in sys.path:
        sys.path.insert(0, root)
    import ask_labels
    return ask_labels


def test_layer_is_rebuilt_when_a_seed_is_replaced_at_the_same_count():
    al = _ask_labels().AskLabeller(types.SimpleNamespace(rooms={}, sim_time=0.0), 0.1, 0)
    built = []
    rl = types.SimpleNamespace(seeds=[[1.0, 1.0, "kitchen"]], seeds_version=1)
    rl.layer = lambda m: built.append(1) or {"cells": [], "names": [], "n": len(built)}
    al.rl = rl
    m = {"width": 4, "height": 4}
    first = al.known_rooms(m)
    assert al.known_rooms(m) is first and len(built) == 1      # unchanged: cached
    rl.seeds, rl.seeds_version = [[2.0, 2.0, "bedroom"]], 2    # dropped one, added one
    assert al.known_rooms(m)["n"] == 2
