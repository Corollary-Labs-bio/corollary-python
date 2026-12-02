#!/usr/bin/env bash
# The API with nothing but curl. Needs COROLLARY_API_KEY and, for the last part, jq.
set -euo pipefail
BASE=https://corollary-labs.com/api/v1
AUTH="Authorization: Bearer $COROLLARY_API_KEY"

# Plan and credits.
curl -s "$BASE/me" -H "$AUTH"

# What a model takes and returns.
curl -s "$BASE/models/esmfold2" -H "$AUTH"

# Run it. Fast models answer 200 with their outputs; long ones 202 with a poll_url.
curl -s "$BASE/models/esmfold2/runs" -H "$AUTH" -H "Content-Type: application/json" \
  -d '{ "inputs": { "sequence": "MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQ" } }'

# Ask the research agent, then poll until it is no longer running.
RUN=$(curl -s "$BASE/runs" -H "$AUTH" -H "Content-Type: application/json" \
  -d '{ "input": "Fold this sequence and report its pLDDT: MKTAYIAKQRQISFVKSHFSRQ", "approvals": "auto" }' | jq -r .id)
while :; do
  STATUS=$(curl -s "$BASE/runs/$RUN" -H "$AUTH" | jq -r .status)
  [ "$STATUS" = running ] || [ "$STATUS" = cancelling ] || break
  sleep 3
done
curl -s "$BASE/runs/$RUN" -H "$AUTH" | jq -r .output.text
