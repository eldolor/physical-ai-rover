#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
#
# Upload the SPA and the admin console to the static bucket, then invalidate
# CloudFront. The twin goes under a versioned prefix and the root index.html
# is flipped to it last (Y20 part B, 3.310; service/static/release.py).
#
# Run from the repo root:
#   bash service/static/sync.sh <static-bucket> <distribution-id> [region]
#
# Both values come from the serverless stack's outputs:
#   aws cloudformation describe-stacks --stack-name vision-picar-serverless \
#     --query 'Stacks[0].Outputs' --output table
#
# `aws s3 sync` is deliberately NOT used. It guesses content types from file
# extensions, and three keys have none on purpose: control/lab.html is served
# at /admin, /metrics and /lab, so those keys are extensionless and a guessed type makes
# the browser download the console instead of rendering it. Each object is
# put individually with the type and cache policy from assets.json.
#
set -euo pipefail

BUCKET="${1:?usage: sync.sh <static-bucket> <distribution-id> [region]}"
DIST="${2:?usage: sync.sh <static-bucket> <distribution-id> [region]}"
REGION="${3:-us-east-2}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MANIFEST="$ROOT/service/static/assets.json"

# The rows come from service/static/release.py (Y20 part B, 3.310): the
# twin under v/<VERSION>-<sha12>/, then the root objects, then the root
# index.html -- the twin's own with a <base> into the prefix -- LAST, which
# is the flip. release.py reads the same assets.json the tests read, so the
# two cannot drift into disagreeing about what the site consists of. It
# refuses (and nothing is put) when VERSION is malformed or a twin file is
# not committed: the prefix names a commit, so its bytes must be that commit's.
#
# The rows are read ONCE, into a file, and the loop reads that file. A
# `while read` loop rather than `mapfile`: macOS ships bash 3.2, which has
# no mapfile, and the failure is silent -- the array comes back empty, the
# loop body never runs, and the script uploads nothing and exits 0. That is
# the same "looks fine, does nothing" shape as the /app.js bug this project
# has now shipped five times, so it is worth the two extra lines.
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
python3 "$ROOT/service/static/release.py" rows --out-dir "$WORK/gen" > "$WORK/rows.tsv" \
  || { echo "release.py refused -- nothing uploaded"; exit 1; }
# The prefix, from the rows themselves (the first row is the prefix's), so
# the message and the parity check cannot name another commit than was put.
PREFIX="$(head -n 1 "$WORK/rows.tsv" | cut -f2 | cut -d/ -f1-2)"
case "$PREFIX" in v/*) ;; *) echo "first row is not versioned: $PREFIX -- aborting"; exit 1 ;; esac

COUNT=$(wc -l < "$WORK/rows.tsv" | tr -d ' ')
[ "$COUNT" -gt 0 ] || { echo "release.py produced no rows -- refusing to sync nothing"; exit 1; }
echo "==> uploading $COUNT objects to s3://$BUCKET (twin under /$PREFIX/)"

uploaded=0
while IFS=$'\t' read -r src key ctype cache; do
  [ -n "$src" ] || continue
  # The generated root index.html is an absolute path in $WORK.
  case "$src" in /*) path="$src" ;; *) path="$ROOT/$src" ;; esac
  [ -f "$path" ] || { echo "MISSING: $src (listed in assets.json)"; exit 1; }
  case "$cache" in
    none) cc="no-cache, must-revalidate" ;;
    day)  cc="public, max-age=86400" ;;
    # A versioned key's bytes never change (its prefix names the commit).
    immutable) cc="public, max-age=31536000, immutable" ;;
    *)    echo "unknown cache policy: $cache"; exit 1 ;;
  esac
  aws s3api put-object \
    --bucket "$BUCKET" --key "$key" \
    --body "$path" \
    --content-type "$ctype" \
    --cache-control "$cc" \
    --region "$REGION" \
    --output text --query 'ETag' >/dev/null
  printf '    %-34s -> %s\n' "$src" "$key"
  uploaded=$((uploaded + 1))
done < "$WORK/rows.tsv"

# Belt to the braces above: if the loop somehow ran zero times we would
# otherwise invalidate a distribution over an unchanged bucket and report
# success.
[ "$uploaded" -eq "$COUNT" ] || { echo "uploaded $uploaded of $COUNT -- aborting"; exit 1; }

# The versioned prefix is new keys, which no edge has cached; the root
# index.html (the flip) and the lab console are what need this -- the icons
# are content-stable and carry a day of TTL on purpose -- but a wildcard
# invalidation is one request either way and removes the chance of forgetting one. CloudFront
# gives 1000 free invalidation paths a month; this uses one.
echo "==> invalidating $DIST"
INVALIDATION=$(aws cloudfront create-invalidation --distribution-id "$DIST" --paths '/*' \
  --query 'Invalidation.Id' --output text)
# A change is not shipped until the invalidation reports Completed (CLAUDE.md
# section 6); exiting at InProgress let an edge keep serving the old app.js
# while the run looked finished (3.76 H2-12). The waiter polls for ~10 min
# and fails the script if it never completes.
echo "    $INVALIDATION: waiting for Completed"
aws cloudfront wait invalidation-completed --distribution-id "$DIST" --id "$INVALIDATION"
echo "    $INVALIDATION: Completed"
# Parity (CLAUDE.md section 6): the root page must point at this prefix, and
# the prefix must hold this commit's app.js.
echo "==> check: curl -s https://<dist>/ | grep '<base href=\"/$PREFIX/\">'"
echo "           curl -s https://<dist>/$PREFIX/app.js | diff - web-twin/app.js"
