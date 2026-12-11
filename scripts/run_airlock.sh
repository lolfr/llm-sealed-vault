#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
#
# One nightly airlock pass (see sealed_vault/airlock.py and docs/ARCHITECTURE.md).
# Three steps, and no network path between the corpus and the profile - they only share a
# depot directory inside the same encrypted volume:
#   1. the owner-side tool (root) exports section ids + prompts to $VAULT/airlock/depot;
#   2. a DISPOSABLE container reads the corpus READ-ONLY, calls the local-only inference task,
#      and writes code-validated proposals to the depot;
#   3. the gate ingests them as "proposed" addenda; the owner keeps or discards each one.
# The log of this job carries COUNTS only.
set -u
VAULT=${VAULT:?mounted vault path}
IMAGE=${AIRLOCK_IMAGE:-sealed-vault-airlock:latest}
NET=${AIRLOCK_NETWORK:?a docker network whose only reachable service is the inference router}

"${EXPORT_CMD:?owner-side export command}" || { echo "export failed"; exit 0; }

# --mount (not -v): a missing source is an ERROR, instead of Docker silently creating an empty
# directory on the bare disk where the vault should be.
docker run --rm --name sealed-vault-airlock \
  --network "$NET" \
  --user 1000:1000 --read-only --tmpfs /tmp \
  --cap-drop ALL --security-opt no-new-privileges --memory 150m \
  --mount "type=bind,src=$VAULT/journal,dst=/data,readonly" \
  --mount "type=bind,src=$VAULT/airlock/depot,dst=/depot" \
  "$IMAGE" "$@"

"${INGEST_CMD:?gate-side ingest command}"
