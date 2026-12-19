#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
set -e
# ROS_DISTRO comes from the base image: humble (Dockerfile) or jazzy
# (Dockerfile.jazzy, 3.385.G). Only the Humble image has a source underlay.
source /opt/ros/${ROS_DISTRO:-humble}/setup.bash
[ -f /underlay/install/setup.bash ] && source /underlay/install/setup.bash
[ -f /ws/install/setup.bash ] && source /ws/install/setup.bash
exec "$@"
