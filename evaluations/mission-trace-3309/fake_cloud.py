# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Y18 (3.309): the REAL vision service app (`service/vision_analyze/app.py`)
with only its model call replaced, so a live run costs nothing (no Bedrock)
while the service's own request handling and logging are the shipped ones.

    python evaluations/mission-trace-3309/fake_cloud.py <port>

Each /navigate answer is a fixed rotation (LEFT, LEFT, FORWARD, ...), never
`target_reached`: the mission ends on its step budget.
"""

import itertools
import logging
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "service", "vision_analyze"))

import app as app_module  # noqa: E402

_ACTIONS = itertools.cycle(["LEFT", "LEFT", "FORWARD", "RIGHT", "FORWARD"])


def fake_navigate(_image, target, _media_type, searched_rooms=None, model_id=None,
                  prompt_variant=None):
    return {"target_visible": False, "target_direction": "none", "target_reached": False,
            "obstacle_ahead": False, "room_guess": "living room", "action": next(_ACTIONS),
            "reasoning": f"fake cloud, no model call ({target})", "model_id": "fake"}


app_module.describe_image_bytes_navigate = fake_navigate

if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(created).3f %(levelname)s %(name)s %(message)s")
    uvicorn.run(app_module.app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning",
                log_config=None)
