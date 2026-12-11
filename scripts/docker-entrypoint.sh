#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Laurent
#
# Fail-closed guard: never let any process write sensitive data to a VAULT_DIR that is NOT
# the mounted encrypted filesystem. The sentinel VAULT_DIR/.vault-ok exists only inside the
# unlocked volume (created at provision / boot unlock). Runs before the real CMD (web server
# or worker), so a missing mount is a fast, clean exit -> the restart policy retries until the
# unlock unit has mounted the vault.
set -e
if [ "${VAULT_REQUIRE:-0}" = "1" ] && [ ! -e "${VAULT_DIR:-/vault}/.vault-ok" ]; then
  echo "[vault] not mounted (${VAULT_DIR:-/vault}/.vault-ok absent) - refusing to start (no plaintext writes)" >&2
  exit 1
fi
exec "$@"
