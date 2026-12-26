#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
#
# Build and upload the two Lambda zips.
#
# Run from the repo root:  bash service/lambda/build.sh <deployment-bucket>
#
# Two things here are not incidental and will bite if changed:
#
#   * --platform manylinux2014_aarch64, because the functions run on arm64.
#     pydantic and pydantic-core ship compiled wheels, so a package built on
#     a Mac installs happily and then fails at import inside Lambda with a
#     missing-.so error that says nothing about architecture. This is the
#     same trap CLAUDE.md records for ECS images, one packaging format over.
#
#   * Both manylinux tags: pillow 13 ships only manylinux_2_28 wheels, which
#     the Lambda's python3.12 runtime (glibc 2.34) runs. The locks are
#     resolved for aarch64-manylinux_2_28 (docs/engineering/platform).
#
#   * --only-binary=:all:, so pip refuses to "helpfully" build a source
#     distribution for the local machine when a wheel is unavailable, which
#     is how the wrong architecture gets in without an error.
#
set -euo pipefail

BUCKET="${1:?usage: build.sh <deployment-bucket> [region]}"

# Both secrets, before anything is built (handoff 4i). The deploy command
# printed at the end expands them, and an empty one deploys that function
# with NO auth. The secrets files define VISION_SECRET and WALKS_SECRET;
# export these from them (docs/engineering/operations/ENGINEERING.md).
for name in VISION_SHARED_SECRET WALKS_SHARED_SECRET; do
  if [ -z "${!name:-}" ]; then
    echo "STOP: $name is empty -- the printed deploy command would deploy with NO auth." >&2
    echo "  export VISION_SHARED_SECRET=\"\$VISION_SECRET\" WALKS_SHARED_SECRET=\"\$WALKS_SECRET\"" >&2
    exit 2
  fi
done
REGION="${2:-us-east-2}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUILD="$ROOT/.build/lambda"
STAMP="$(date -u +%Y%m%d-%H%M%S)"

rm -rf "$BUILD"; mkdir -p "$BUILD/vision" "$BUILD/walks"

deps() {  # deps <target-dir> <lockfile>  (hash-checked; Y20, 3.289)
  pip install \
    --require-hashes \
    --platform manylinux2014_aarch64 \
    --platform manylinux_2_28_aarch64 \
    --implementation cp \
    --python-version 3.12 \
    --only-binary=:all: \
    --target "$1" \
    --quiet \
    -r "$2"
}

echo "==> vision"
# The service's OWN requirements, plus what Lambda adds. Derived rather than
# duplicated: a hand-written copy of this list missed pillow-heif and the
# first deploy died at import. uvicorn comes along unused, which is a few MB
# of a 250MB budget and cheaper than a list that can drift.
# One lock covers both files (service/lambda/requirements-vision.lock).
deps "$BUILD/vision" "$ROOT/service/lambda/requirements-vision.lock"
# FLAT, at the zip root -- app.py does `from vision_core import ...`, which
# is the layout its Dockerfile creates with one WORKDIR. Nesting these under
# service/vision_analyze/ makes that import fail at cold start. (Written
# nested first; tests/test_serverless_routes.py is what caught it.)
cp "$ROOT/service/vision_analyze/app.py"           "$BUILD/vision/"
cp "$ROOT/service/vision_analyze/vision_core.py"   "$BUILD/vision/"
# What the service shares with the brain (3.440), from brain/ itself: the
# service directory holds only symlinks to these. A missing one stops here.
cp "$ROOT/brain/rooms.py"                          "$BUILD/vision/"
cp "$ROOT/brain/vision_text.py"                    "$BUILD/vision/"
# The model ids, region pins and choices (Y17, 3.284), flat beside
# vision_core.py, which looks there first and refuses to start without it.
cp "$ROOT/config/models.json"                      "$BUILD/vision/"
cp "$ROOT/service/lambda/vision_handler.py"        "$BUILD/vision/"

echo "==> walks"
deps "$BUILD/walks" "$ROOT/service/lambda/requirements-walks.lock"
mkdir -p "$BUILD/walks/control" "$BUILD/walks/config"
cp "$ROOT/control/"*.py                            "$BUILD/walks/control/"
# The Lab console's page and files, for the FastAPI routes that serve them
# locally (CloudFront serves them from S3); ui.css where admin_server.py
# looks for it, beside control/.
mkdir -p "$BUILD/walks/web-shared"
cp "$ROOT/control/lab.html" "$ROOT/control/lab.css" "$ROOT/control/lab.js" \
   "$ROOT/control/admin.js" "$ROOT/control/metrics.js" "$ROOT/control/evaluations.js" \
   "$ROOT/control/board_health_lab.js" "$ROOT/control/backups_lab.js" \
   "$BUILD/walks/control/"
cp "$ROOT/web-shared/ui.css"                       "$BUILD/walks/web-shared/"
mkdir -p "$BUILD/walks/web-twin/js"                # 3.371: the theme control, the Lab's too
cp "$ROOT/web-twin/js/theme.js"                    "$BUILD/walks/web-twin/js/"
cp "$ROOT/config/robot.yaml"                       "$BUILD/walks/config/"
# 3.417: admin_server.create_app reads server.allowed_origins through
# control/brain_config.load_allowed_origins, which imports config.schema.
cp "$ROOT/config/__init__.py" "$ROOT/config/schema.py" "$BUILD/walks/config/"
# admin_prices.py reads the prices and the judge's model from here (Y17).
cp "$ROOT/config/models.json"                      "$BUILD/walks/config/"
cp "$ROOT/service/lambda/walks_handler.py"         "$BUILD/walks/"

for name in vision walks; do
  ( cd "$BUILD/$name" && zip -qr "../$name-$STAMP.zip" . -x '*.pyc' -x '*/__pycache__/*' )
  key="lambda/$name-$STAMP.zip"
  aws s3 cp "$BUILD/$name-$STAMP.zip" "s3://$BUCKET/$key" --region "$REGION" --only-show-errors
  size=$(python3 -c "import os;print(f'{os.path.getsize(\"$BUILD/$name-$STAMP.zip\")/1048576:.1f}')")
  echo "    $name: ${size}MB -> s3://$BUCKET/$key"
done

echo
echo "Deploy with:"
echo "  aws cloudformation deploy --template-file cloudformation/serverless.yaml \\"
echo "    --stack-name vision-picar-serverless --capabilities CAPABILITY_NAMED_IAM \\"
echo "    --region $REGION --parameter-overrides \\"
echo "      LambdaCodeBucket=$BUCKET \\"
echo "      VisionCodeKey=lambda/vision-$STAMP.zip \\"
echo "      WalksCodeKey=lambda/walks-$STAMP.zip \\"
echo "      VisionSharedSecret=\"\$VISION_SHARED_SECRET\" \\"
echo "      WalksSharedSecret=\"\$WALKS_SHARED_SECRET\" \\"
echo "      ReplayVisionUrl=\"<this stack's SiteUrl, e.g. https://dXXXX.cloudfront.net>\""
echo "  (Both secrets were set when this ran; paste it in the same shell.)"
