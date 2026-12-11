#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
#
# Provision a file-backed LUKS2 volume for one vault and drop the sentinel inside it.
# The passphrase is read from the environment (fetched from your password manager first),
# NEVER hardcoded and never written to disk.
#
#   VAULT_PASSPHRASE=... VAULT_NAME=health-owner ./provision_luks.sh
set -euo pipefail

: "${VAULT_NAME:?set VAULT_NAME (kebab-case, says nothing about the content beyond the service)}"
: "${VAULT_PASSPHRASE:?set VAULT_PASSPHRASE (pull it from your password manager first)}"
ROOT=${VAULT_ROOT:-/srv/$VAULT_NAME}
IMG=$ROOT/vault.img
MAP=$VAULT_NAME-vault
MNT=$ROOT/vault
SIZE_MB=${VAULT_SIZE_MB:-2048}

sudo mkdir -p "$ROOT"
if [[ ! -f "$IMG" ]]; then
  sudo dd if=/dev/zero of="$IMG" bs=1M count="$SIZE_MB"
  printf '%s' "$VAULT_PASSPHRASE" | sudo cryptsetup luksFormat --type luks2 "$IMG" -
fi
printf '%s' "$VAULT_PASSPHRASE" | sudo cryptsetup open "$IMG" "$MAP" -
if ! sudo blkid "/dev/mapper/$MAP" | grep -q ext4; then
  sudo mkfs.ext4 "/dev/mapper/$MAP"
fi
sudo mkdir -p "$MNT"
sudo mount "/dev/mapper/$MAP" "$MNT"
sudo touch "$MNT/.vault-ok"     # sentinel: exists only inside the mounted encrypted fs
echo "vault $VAULT_NAME mounted at $MNT"
