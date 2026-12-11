# llm-sealed-vault

[![tests](https://github.com/lolfr/llm-sealed-vault/actions/workflows/tests.yml/badge.svg)](https://github.com/lolfr/llm-sealed-vault/actions/workflows/tests.yml)

Security architecture for keeping sensitive personal data (health records, a private journal)
inside an encrypted vault while still letting an LLM-backed assistant use it - extracted from a
personal homelab where it runs, with the generic mechanisms rebuilt as a small, tested Python
package.

## Why this exists

A conversational assistant becomes much more useful when it knows that you are on medical leave,
or that a lab value is trending down. It also becomes a liability: anything that enters an LLM's
context can be repeated, logged, or extracted by a prompt injection, and a "summarise my health
records" pipe is a leak waiting to happen.

The approach here is to decide **what the model may learn before any data flows**, and to make
each decision a mechanism rather than a comment:

* the assistant gets **answers without quotations** - booleans, arrows and dates computed inside
  the vault, never a value;
* when an LLM genuinely has to read the sensitive corpus (language work on a private journal),
  it does so inside an **airlock**: a disposable, read-only, local-only container whose output is
  validated by code, not trusted;
* the vault cannot be written to unless the encrypted volume is really mounted, its key is never
  on disk, and the off-site backup holds nothing able to decrypt it.

## What it demonstrates

* **Threat modelling for LLM consumers of sensitive data** - prompt injection, existence oracles,
  side channels through error bodies and logs, accidental route drift ([docs/THREAT-MODEL.md](docs/THREAT-MODEL.md)).
* **Separation of gates as structure, not convention** - the assistant and owner gates are two
  WSGI apps with distinct secrets and no shared route code; a real incident where the boundary
  was "documentary, not effective" and how it was made mechanical.
* **Declared egress, closed by default** - every response checked against a closed-key shape
  before it leaves; non-conforming bodies withheld (fail closed); the egress manifest pinned by a
  test so that widening it is always a reviewed diff.
* **Default-deny allowlist that closes the existence oracle** - "not allowed" and "absent" are
  indistinguishable, byte for byte.
* **An LLM airlock** - the model may read; only code-validated proposals with a verbatim anchor
  come out, the anchor is dropped before storage, logs carry counts only.
* **Metadata-only drift detection** with a two-form output linter (opaque section ids, no free text).
* **Fail-closed operations** - sentinel guard against plaintext writes, key brokered into tmpfs,
  restore drills, an off-site invariant ("no decrypting secret on the backup station") checked
  continuously, and verifiable destruction.

## Architecture

```mermaid
flowchart LR
    subgraph V["Encrypted vault (LUKS2) - nothing outside"]
        DOCS["documents / journal"] --> FACTS[("facts, flags, trends<br/>computed in-vault")]
        SENT[".vault-ok sentinel"]
    end
    KEY["secrets broker (mTLS)"] -- "passphrase -> tmpfs -> wiped" --> SENT

    FACTS -- "booleans, arrows, dates<br/>(declared shapes, default-deny vocabulary)" --> AG["assistant gate"] --> LLM["assistant LLM"]
    FACTS -- "real values (distinct token)" --> OG["owner gate"] --> DASH["owner dashboard<br/>SSO + passkey"]
    FACTS -- "everything, LAN only + passkey" --> HG["human gate"]

    DOCS -- "read-only mount" --> AIR["airlock container<br/>local model only, no caps, RO rootfs"]
    AIR -- "proposals validated by code<br/>(anchor checked, then dropped)" --> DEPOT["depot (inside the vault)"] --> REVIEW["owner keeps / discards"]

    META["section metadata<br/>(opaque id, last date)"] --> DRIFT["drift detector"] -- "theme_drift / section_stale only" --> OUT["downstream statistics"]
```

Full description, layer by layer (disk, boot, guard, secrets, extraction boundary, egress,
network, airlock, backup lifecycle): **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

## What runs in production vs what is design

Being precise about this matters more than the diagram.

| Piece | Status in the homelab |
|---|---|
| Health vault: LUKS2 image, boot unlock via mTLS broker + tmpfs, sentinel guard, assistant/owner/human gates, default-deny allowlist | **In production since 2026-06-14** |
| Gate boundary made mechanical (routes moved, cross-token tests) | **In production since 2026-09-07** |
| Generic vault manager: one restic repo + credentials per vault, "no key off-site" invariant check, mount/empty guards, restore proof in RAM | **In production since 2026-09-11** (two vaults) |
| Gnothi drift detector + two-form linter | **In production since 2026-09-18**, initially shadow-only (no downstream consumer) |
| Gnothi journal stored in its own vault with the same sentinel guard | **In production since 2026-09-19** |
| Gnothi airlock (nightly, disposable container, local model) | **In production since 2026-10-10** |
| Runtime egress-shape enforcement (`egress.py`) | **Written for this repository.** Production enforces the same rule structurally (minimal hand-written routes + negative leak tests); this generalises it with the production linter |
| Multi-subject vaults for a second person, two-step offboarding with delayed confirmation, aggregate-only infra view | **Design only** - not built |
| Secure-Enclave offload for documents the rules cannot read | **Design only** - today such documents go to human review |
| Tier-3 section taxonomy | **Open** - deliberately left to the owner |

## Results (measured in the homelab, not in this repo)

* **LLM-free extraction, by measurement.** Local models that fit on a Raspberry Pi 5 were tried on
  real documents: a 1.5B model misclassified 2 of 3 documents, a 3B model took ~110 s per document
  and was still wrong, a 7B model exceeded 200 s per call. Extraction became deterministic rules;
  the question of leaking to a model disappeared with the model.
* **Production test suite:** 292 tests collected across 32 test files (`pytest --collect-only`,
  2026-12-11). The project brief quoted "245 tests on 30 files": that was the count in late
  August 2026; the 2026-09-07 gate fix alone added 17 tests (245 -> 262) because the four moved
  routes had no coverage at all - which is how they could drift unnoticed.
* **Restore drill:** 2 GiB vault image restored in 3 s, LUKS2 header intact, `integrity_check`
  ok; found that `mount -o ro` fails on an image captured while mounted.
* **Fail-closed drill:** vault closed under running services -> containers refused to start, bare
  disk held 0 files; reopened and mounted in 4 s; data identical before/after.
* **Backup cost, measured before choosing:** backing up the sealed image costs ~8 MiB per pass
  for *any* write (ext4 journal/metadata churn); backing up mounted content costs ~105 KB per
  photo - about 75x less - and makes per-vault deletion possible.
* **Airlock, first two nightly passes:** 54 proposals from the local model, 49 kept as
  *proposals* for the owner, 5 refused by code because their anchor was not found verbatim in the
  source fragment.
* **Two blind guards caught by testing the guard itself:** a backup-station check that could not
  read what it checked (always "ok"), and an `ssh` inside a `while read` loop that silently
  checked only the first vault.

## Repository layout

```
sealed_vault/
  sentinel.py        refuse to start unless the encrypted volume is mounted
  secrets.py         file-first secret resolution (/run/secrets, env fallback for tests)
  gates.py           per-gate token check, constant-time
  shapes.py          closed-key shape linter (no free text, 64-char cap, values never echoed)
  egress.py          declared egress registry: closed by default, fail closed, pinned manifest
  store.py           in-vault fact store (synthetic schema); flags and trends computed here
  assistant_gate.py  booleans / arrows / dates; default-deny vocabulary
  owner_gate.py      real values; imports nothing from the assistant gate
  app.py, wsgi.py    gates mounted as separate WSGI apps
  drift_forms.py     the two declared outputs of the drift detector
  drift.py           metadata-only drift detection (pure functions)
  airlock.py         LLM proposals validated by code; revalidation and erasure cascade
scripts/             entrypoint guard, LUKS provision/unlock, systemd template, airlock job
examples/            illustrative compose file
docs/                ARCHITECTURE.md, THREAT-MODEL.md
tests/               124 tests, synthetic data only
```

## Running it

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q            # 124 passed
```

Try the gates locally (no encryption, guard disarmed):

```sh
export VAULT_DIR=$PWD/.demo-vault ASSISTANT_TOKEN=a OWNER_TOKEN=o
python - <<'EOF'
import os, sys; sys.path.insert(0, "tests")
from conftest import seed
os.makedirs(os.environ["VAULT_DIR"], exist_ok=True)
seed(os.path.join(os.environ["VAULT_DIR"], "facts.db"))
from sealed_vault.app import build_app
c = build_app(today="2026-03-15").test_client()
print(c.get("/assistant/item?name=Analyte A&q=low", headers={"X-Assistant-Token": "a"}).get_json())
print(c.get("/assistant/item?name=Analyte C&q=high", headers={"X-Assistant-Token": "a"}).get_json())
print(c.get("/owner/item?name=Analyte A", headers={"X-Owner-Token": "o"}).get_json())
EOF
```

The LUKS scripts (`scripts/provision_luks.sh`, `scripts/unlock_luks.sh`,
`scripts/vault-unlock@.service`) need root and `cryptsetup`; the unlock script takes a pluggable
`SECRET_FETCH_CMD` in place of the homelab's mTLS secrets broker.

## Status & limitations

* This is an **extract from a personal homelab** (two Raspberry Pi 5 and a few Macs), not a
  product. The package reproduces the mechanisms; it is not the production service.
* **All data here is synthetic.** Item names are fictitious ("Analyte A"...). The production
  extraction rules, item dictionary, web UI (human gate), OCR pipeline and statistics scripts are
  specific to real medical documents and are not published.
* **Stubbed / replaced:** the mTLS secrets broker (any file-dropping secrets mechanism fits
  `secrets.py`; the unlock script takes a fetch command), the inference router and its
  local-only hard gate (the airlock takes an injected `llm` callable), the reverse proxy / SSO /
  passkey layer, the generic vault manager and the backup station (described in the docs, not
  included).
* Simplifications versus production: exact item-name matching (production is accent- and
  case-insensitive substring matching); a simpler trend rule (latest value vs mean of the previous
  ones in a 5-point window).
* The threat model's declared limitations apply: encryption protects the disk, not a running
  host compromised as root; the passphrase transits through RAM during unlock; the vault depends
  on the broker to open. See [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md).

## License

Copyright (C) 2026 Laurent.
Licensed under the GNU Affero General Public License v3.0 or later - see [LICENSE](LICENSE).
