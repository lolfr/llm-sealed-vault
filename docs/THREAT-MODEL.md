# Threat model

Assets: medical documents and the facts extracted from them (health vault); a private journal
and intimate profile entries (Gnothi tier 3). Owner: one person, who is also the operator of the
infrastructure. Consumers: a conversational assistant backed by an LLM, the owner's dashboard,
the owner in person.

The central question is not only "who can read the disk" but **"what can an LLM-backed assistant
learn, and what can it be made to say"**. The design answers: the assistant can only say what
was never kept from it, and what is kept from it never enters its context.

## Scenarios

| # | Scenario | What protects | Result |
|---|---|---|---|
| T1 | Host, SD card or SSD stolen / disposed of | LUKS2 volume; passphrase absent from disk | nothing readable |
| T2 | Off-site backup repository compromised | client-side restic encryption, **one key per vault**, and that key is not on the station | nothing readable |
| T3 | Whole off-site backup station carried away | invariant "no decrypting secret on the station", checked continuously | encrypted bytes + a bcrypt hash |
| T4 | Another device on the LAN probes the service | port bound to the host loopback; reverse proxy; passkey | no answer |
| T5 | Observer of public DNS / Certificate Transparency logs | internal-only hostname, internal CA | the service name does not leak |
| T6 | Cloud inference provider | deterministic extraction (no model); airlock task hard-gated to local models in the inference router | no data sent |
| T7 | The assistant is manipulated (prompt injection, jailbreak) into revealing a value | the value never entered its context: booleans, arrows, dates only | nothing to reveal |
| T8 | Existence oracle: the assistant probes item names to learn what was measured | default-deny allowlist; "not allowed" and "absent" answer byte-for-byte the same | no inference possible |
| T9 | Assistant token leaks | behind it: booleans, *allowed* names, sampling dates | no values, no leave dates, no full item list |
| T10 | A developer adds a convenient route to the wrong gate | two separate WSGI apps, distinct tokens, per-route cross-token tests, pinned egress manifest | the test suite goes red |
| T11 | A route returns more than it should (debug field, prose, an error message quoting data) | closed-key shape check on every body, 64-char string cap, `problem+json`-only errors | body withheld (fail closed) |
| T12 | Service starts while the vault is not mounted (boot order, broker down) | sentinel `.vault-ok` checked in entrypoint, app factory and worker | refuses to start; no plaintext write |
| T13 | Backup runs while the vault is closed or empty | mount guard + non-empty guard on every pass, with alert | pass refused, not a silent empty success |
| T14 | The LLM in the airlock invents, quotes, or over-claims | anchor must exist verbatim; closed provenance set (never MEASURED); length bounds; per-fragment cap; anchor dropped before storage | proposal refused, or stored as a *proposal* with a reference only |
| T15 | Airlock logs leak the corpus | counts only; LLM errors logged by exception type, not message | nothing to read in logs |
| T16 | Drift detector output leaks tier-3 content | metadata-only inputs by signature; two declared forms; opaque section ids | a direction or a stale flag, never text |
| T17 | An erased journal fragment survives in derived data | erasure cascade on ingest | derived addenda removed |
| T18 | An infra dashboard becomes a side channel about a subject's vaults | health endpoints expose infrastructure state only (designed: an aggregate count across vaults) | no per-subject detail |
| T19 | Root on the running host | - | **not covered**: the vault is mounted, hence readable (L1) |

## Declared limitations

These are written down rather than left to be assumed.

**L1 - Encryption protects the disk, not the running machine.** Once mounted, the content is
readable by the machine's administrator. The model covers theft and disposal, not a remote
takeover. For a second subject on the same infrastructure, the non-porosity of their vaults
protects against accident, code convenience and a compromised third party - **not** against a
deliberate root-level access by the operator. This must be told to that subject, not implied.

**L2 - The passphrase transits through RAM.** For the duration of the mount it exists in a tmpfs
before being wiped. A memory capture at the right moment would see it. That is the price of
unattended unlock; the alternative is manual entry at every boot.

**L3 - The vault depends on the secrets broker.** Broker unavailable at boot -> no passphrase ->
no mount -> containers refuse to start. The behaviour is correct (it fails on the safe side) but
it is a real unavailability and an assumed circular dependency (the broker is a container).

**L4 - Offloading hard documents to a stronger machine is not built.** The design foresees a
per-document offload whose key would be sealed in a Mac's Secure Enclave (physical presence
required) and which would send only a redacted excerpt. Today that door is simply closed: the
document goes to human review.

**L5 - Manual corrections are fragile to re-processing.** Values corrected by hand are stored
with the extracted facts; re-running extraction on an old document overwrites them. An
operational limitation, not a security one.

**L6 - Backup-path deviation (local safety net).** Besides the off-site station, a local mutual
backup between homelab machines exists while the off-site station stabilises. On that path the
vault content is protected by the password of a *shared* repository, not by the vault's own.
Documented as a deviation to revisit.

**L7 - Allowlist names are visible to the assistant.** By decision, the *names* of allowed items
are exposed (it needs a vocabulary to ask questions). Only the curation decides what is allowed.

## What is verified, and how

In the production health vault (292 tests collected across 32 test files on 2026-12-11), four
families of tests exist only to keep these properties:

* a **negative tightness test** that fails if an assistant-gate answer contains any sensitive
  field;
* a refusal test without token (and with an empty configured token);
* a test that a document in error appears in no answer (errors go to human review, never to a
  silently wrong fact);
* since 2026-09-07, **one test per moved route that fails if the assistant token can open it**.

This repository re-creates those families on synthetic data (`tests/`), plus tests for the
egress registry, the forms linter, the drift detector and the airlock.

Operational rehearsals (recorded in the homelab notes):

* **Restore drill (2026-09-07)**, on a copy: 2 GiB image restored in 3 s; LUKS2 header intact;
  passphrase brokered through the same mTLS path as the boot unit; `PRAGMA integrity_check` ok on
  both the consistent snapshot and the database captured hot. Trap found: the image is captured
  while mounted, so ext4 is not cleanly unmounted and **`mount -o ro` fails** - mount read-write
  (journal replay) or `-o ro,noload`. Better learnt in a drill than during a real restore.
* **Vault drill (2026-10-14)**: vault closed under its running services -> both containers went
  into a restart loop with "vault NOT mounted - refusing to start"; the bare disk held **0
  files**; reopening served the passphrase and mounted in 4 s; services came back healthy on
  their own; record counts identical before and after. Three runbook gaps were fixed as a result
  (stop consumers before `close`; a oneshot unit needs `restart`, not `start`; the off-site
  invariant check must run as the user who holds the SSH key, otherwise it reports a false
  "unreachable").
* **Vault manager, 9 cases before going live (2026-09-11)**, including a planted fake passphrase
  on the station (check must shout and exit 1) and an effective `destroy`. That test found a
  **blind guard**: the check ran without the rights to read the station's protected directories,
  so "passphrase absent" was concluded whatever the truth. A second blind spot appeared with the
  second vault: `ssh` without `-n` swallowed the rest of the registry inside a `while read`
  loop, so only the first vault was ever checked while the tool reported success. Both fixed; a
  completeness guard (checked vs declared) was added.

The recurring lesson, stated in the original notes: *a guard that reassures without being able
to fail is worse than no guard*. Every guard here has a test that makes it fail.
