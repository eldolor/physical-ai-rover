#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
set -e
# ROS_DISTRO comes from the base image: humble (Dockerfile) or jazzy
# (Dockerfile.jazzy, 3.385.G). Only the Humble image has a source underlay.
source /opt/ros/${ROS_DISTRO:-humble}/setup.bash
if [ -f /underlay/install/setup.bash ]; then
  source /underlay/install/setup.bash
elif [ "${ROS_DISTRO:-humble}" = humble ]; then
  # Humble without the underlay runs apt's tf2 0.25.23, whose deadlock froze
  # nav2 (R6): refuse to start rather than run on it.
  echo "entrypoint: Humble image without /underlay (tf2 0.25.24, slam_toolbox): refusing to start" >&2
  exit 1
fi
[ -f /ws/install/setup.bash ] && source /ws/install/setup.bash
exec "$@"
