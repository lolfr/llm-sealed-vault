#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
#
# Boot-time unlock + mount of one vault. Instantiated by vault-unlock@<name>.service.
#
# The passphrase is NEVER on disk. In the original homelab it is served by a secrets broker
# over mTLS (client certificate scoped to this vault) into a tmpfs, used, then wiped. Here the
# fetch step is pluggable: SECRET_FETCH_CMD must write the passphrase to the file given as
# its first argument (e.g. a wrapper around your broker, `vault kv get`, `systemd-creds`...).
#
# Ordering is fail-safe: the broker may itself be a container, so this unit runs AFTER the
# container runtime; meanwhile the services refuse to start (sentinel guard), so nothing can
# be written next to the vault.
set -euo pipefail

VAULT_NAME=${1:?usage: unlock_luks.sh <vault-name>}
ROOT=${VAULT_ROOT:-/srv/$VAULT_NAME}
IMG=$ROOT/vault.img
MAP=$VAULT_NAME-vault
MNT=$ROOT/vault
RUNDIR=/run/vault-unlock/$VAULT_NAME          # tmpfs (/run) - RAM only
: "${SECRET_FETCH_CMD:?set SECRET_FETCH_CMD (writes the passphrase to the file given as \$1)}"

# Idempotent: nothing to do if already mounted.
if mountpoint -q "$MNT"; then
  echo "[unlock] $MNT already mounted"; exit 0
fi

# Patient, not brittle: the broker may need minutes to come up after a cold boot.
for _ in $(seq 1 60); do
  mkdir -p "$RUNDIR"; chmod 700 "$(dirname "$RUNDIR")" "$RUNDIR"
  PASS_FILE=$RUNDIR/passphrase
  if $SECRET_FETCH_CMD "$PASS_FILE" && [ -s "$PASS_FILE" ]; then break; fi
  rm -rf "$RUNDIR"; sleep 5
done
[ -s "${PASS_FILE:-/nonexistent}" ] || { echo "[unlock] no passphrase obtained - abort" >&2; exit 1; }

if [ ! -e "/dev/mapper/$MAP" ]; then
  cryptsetup open "$IMG" "$MAP" - < "$PASS_FILE"
fi
mkdir -p "$MNT"
mount "/dev/mapper/$MAP" "$MNT"
touch "$MNT/.vault-ok"                         # sentinel proving the encrypted fs is mounted

rm -rf "$RUNDIR"                               # wipe the passphrase from tmpfs
echo "[unlock] vault $VAULT_NAME unlocked and mounted at $MNT"
