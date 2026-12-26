# The ROS 2 container -- the ONLY place ROS exists in this project
# (tests/test_ros_containment.py). Jazzy since 3.385.F (the user, 2026-12-20):
# Ubuntu 24.04, as JetPack 7.2 is. The way back is Dockerfile.humble, which
# builds the same src/.
#
#   docker build -t vision-picar-ros:<tag> service/slam
#
# One container, so DDS stays container-internal (PLAN-ros-alignment.md
# section 4). It reaches robot/server.py over HTTP at ROBOT_URL, and
# publishes the bridge's HTTP port back out.
#
# No source builds here, unlike the Humble image (3.385.G record, checked
# before this file was written):
#   * tf2's ABBA deadlock between Buffer::waitForTransform and
#     testTransformableRequests (ros2/geometry2 #982; Jazzy's backport #989,
#     c281fc00a73d) is in Jazzy's 0.36.23, which apt ships. The build fails
#     below if apt ever installs an older tf2.
#   * slam_toolbox's `restamp_tf` (#797) is in Jazzy's 2.8.5, which apt
#     ships. The build fails below if the installed library lacks it.
# BASE_IMAGE is the stock image's multi-arch index, pinned by digest
# (created 2026-12-16); build-cloud.sh-style overrides still work.
ARG BASE_IMAGE=ros:jazzy-ros-base@sha256:72ddfbf080e5aa3f12270626523dbfd8f38a2becb494ef19d40850196bf33adb
FROM ${BASE_IMAGE}

RUN apt-get update && apt-get install -y --no-install-recommends \
        python3-numpy \
        ros-jazzy-xacro \
        ros-jazzy-robot-state-publisher \
        ros-jazzy-joint-state-publisher \
        ros-jazzy-ros2-control \
        ros-jazzy-ros2-controllers \
        ros-jazzy-twist-mux \
        ros-jazzy-slam-toolbox \
        ros-jazzy-rmw-cyclonedds-cpp \
        ros-jazzy-navigation2 \
        ros-jazzy-nav2-collision-monitor \
        ros-jazzy-nav2-regulated-pure-pursuit-controller \
        ros-jazzy-tf2-ros \
        ros-jazzy-tf2-tools \
        ros-jazzy-foxglove-bridge \
        liburdfdom-tools \
        libcurl4-openssl-dev \
        nlohmann-json3-dev \
        python3-requests \
    && rm -rf /var/lib/apt/lists/*

# The two Humble defects, checked in the image itself: Humble's slam_toolbox
# carried a version number without the code once (R6), so a version alone is
# not trusted.
RUN set -e; \
    v=$(dpkg-query -W -f='${Version}' ros-jazzy-tf2 | cut -d- -f1); \
    echo "tf2 $v"; \
    dpkg --compare-versions "$v" ge 0.36.23 || { echo "tf2 $v predates the deadlock fix (0.36.23)"; exit 1; }; \
    echo "slam_toolbox $(dpkg-query -W -f='${Version}' ros-jazzy-slam-toolbox)"; \
    grep -l restamp_tf /opt/ros/jazzy/lib/lib*toolbox*.so \
        || { echo "slam_toolbox has no restamp_tf"; exit 1; }

WORKDIR /ws
COPY src /ws/src
RUN . /opt/ros/jazzy/setup.sh && colcon build --symlink-install \
        --cmake-args -DCMAKE_BUILD_TYPE=Release

# Cyclone DDS, not Fast DDS (R6: Fast DDS stopped delivering map -> odom to
# nav2's controller 20 s after start on Humble). Nothing measured says Jazzy's
# Fast DDS is free of it, so the image keeps the middleware G was proved on.
ENV RMW_IMPLEMENTATION=rmw_cyclonedds_cpp

COPY entrypoint.sh /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]
CMD ["bash"]
