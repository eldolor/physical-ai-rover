#!/usr/bin/env bash
# Build the ROS image in a cloud session (3.189), where the only egress is an
# HTTPS proxy that re-terminates TLS with its own CA, and packages.ros.org
# (HTTP-only for apt) is unreachable. Not for the desktop or the Jetson: they
# run `docker build -t ... service/slam` and are unaffected.
#
#   bash service/slam/build-cloud.sh [TAG]       # default vision-picar-ros:cloud
#
# What it does: (1) builds a local base from ros:jazzy-ros-base that trusts
# the proxy CA, sends apt through the proxy over HTTPS and takes the ROS
# packages from the OSUOSL mirror; (2) builds service/slam/Dockerfile on it
# with BASE_IMAGE. The CA is copied into a temporary directory and never
# lands in the repo; the CA and the proxy URL (127.0.0.1:<port>, no
# credentials in a cloud session) do end up inside the local-only image,
# which must not be pushed or saved anywhere.
# Jazzy since 3.385.F; the Humble way back is not built here.
set -euo pipefail

TAG="${1:-vision-picar-ros:cloud}"
case "$TAG" in
    *:latest) echo "refusing :latest (the shared tag)"; exit 2;;
    *:*) ;;
    *) echo "give a tag as name:tag, e.g. vision-picar-ros:plan-3.N"; exit 2;;
esac
: "${HTTPS_PROXY:?HTTPS_PROXY is not set (is this a cloud session?)}"
CA="${PROXY_CA:-/root/.ccr/agent-proxy-ca.crt}"
[ -r "$CA" ] || { echo "no proxy CA at $CA (set PROXY_CA)"; exit 2; }
MIRROR="${ROS_APT_MIRROR:-https://ftp.osuosl.org/pub/ros/packages.ros.org/ros2/ubuntu}"
HERE="$(cd "$(dirname "$0")" && pwd)"
BASE="${TAG%%:*}-base:${TAG##*:}"

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
cp "$CA" "$TMP/proxy-ca.crt"
cat > "$TMP/Dockerfile" <<DOCKER
FROM ros:jazzy-ros-base@sha256:72ddfbf080e5aa3f12270626523dbfd8f38a2becb494ef19d40850196bf33adb
COPY proxy-ca.crt /usr/local/share/ca-certificates/proxy-ca.crt
RUN update-ca-certificates \\
 && printf 'Acquire::https::Proxy "%s";\\n' "$HTTPS_PROXY" > /etc/apt/apt.conf.d/99proxy \\
 && sed -i -E 's#http://(archive|security)\\.ubuntu\\.com#https://\\1.ubuntu.com#g' /etc/apt/sources.list.d/ubuntu.sources \\
 && sed -i 's#http://packages.ros.org/ros2/ubuntu#$MIRROR#g' /etc/apt/sources.list.d/*.sources \\
 && grep -q '$MIRROR' /etc/apt/sources.list.d/*.sources \\
 && ! grep -rqE 'http://(archive|security)\.ubuntu\.com' /etc/apt/sources.list.d
ENV GIT_SSL_CAINFO=/etc/ssl/certs/ca-certificates.crt
DOCKER

# --network host: the proxy listens on the host's 127.0.0.1.
docker build --network host -t "$BASE" "$TMP"
docker build --network host \
    --build-arg "BASE_IMAGE=$BASE" \
    --build-arg "HTTPS_PROXY=$HTTPS_PROXY" --build-arg "https_proxy=$HTTPS_PROXY" \
    -t "$TAG" "$HERE"
docker image ls "$TAG"
