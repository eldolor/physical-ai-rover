#!/usr/bin/env bash
cd /tmp/claude-1000/s/461058454603/scratchpad/wt-5dc2
D=/tmp/claude-1000/s/461058454603/scratchpad/desk
date '+%F %T %Z' > $D/build.start
docker build --progress=plain -t vision-picar-ros:plan-3.385 service/slam > $D/build.log 2>&1
rc=$?
echo "$(date '+%F %T %Z') rc=$rc" > $D/build.end
exit $rc
