# Architecture

This document describes the security architecture of two services from a personal homelab:

* a **health vault** - medical PDFs (lab reports, prescriptions, leave certificates) stored in an
  encrypted volume, facts extracted locally, answers served through separate gates;
* **Gnothi** - a personal-profile service whose most sensitive layer ("tier 3": a private journal
  and profile entries) lives in a vault of the same pattern, and whose LLM work goes through an
  airlock.

Both follow three rules that were written down before the first line of code:

> **Rule 1 - Nothing sensitive leaves the homelab.** No outbound call, no cloud inference
> provider, no plaintext backup at a third party.
>
> **Rule 2 - The vault does not open by itself, and nothing is written next to it.** The volume
> is encrypted, its key is never on disk, and the processes refuse to start if the volume is not
> mounted.
>
> **Rule 3 - What leaves is decided route by route.** No generic pipe to the content: every new
> question the vault answers is a minimal answer added explicitly.

The code in `sealed_vault/` reproduces the mechanisms; module names are given for each layer.

---

## Overview

```mermaid
flowchart LR
    subgraph HOST["Host (Raspberry Pi 5)"]
        direction LR
        subgraph VAULT["Encrypted volume - LUKS2, aes-xts-plain64, 512-bit key"]
            PDF["Original documents<br/>(named by SHA-256)"]
            EXT["Extraction, in place<br/>text layer -> OCR -> deterministic rules"]
            DB[("Fact store<br/>SQLite, inside the vault")]
            S[".vault-ok sentinel"]
            PDF --> EXT --> DB
        end
        UNLOCK["unlock unit<br/>(after the container runtime)"]
        BROKER["secrets broker<br/>(mTLS, per-service ACL)"]
        BROKER -- "passphrase -> tmpfs, then wiped" --> UNLOCK
        UNLOCK -- "cryptsetup open, mount, touch" --> S
    end

    DB --> AG["Assistant gate<br/>booleans, arrows, dates<br/>no value, ever"]
    DB --> OG["Owner gate<br/>real values<br/>distinct token"]
    DB --> HG["Human gate<br/>everything incl. the PDF<br/>LAN only + passkey"]

    AG --> LLM["Conversational assistant (LLM)"]
    OG --> DASH["Owner dashboard<br/>(SSO + WebAuthn step-up)"]
```

The same picture, as it was drawn in the original design note:

```
                   +---------------------------------+
                   |        ENCRYPTED VAULT          |        +----------------------+
                   |     LUKS2 - aes-xts-plain64     |   +--->|  Assistant gate      |
                   |                                 |   |    |  yes/no, up/down     |
 +--------------+  |  +---------------------------+  |   |    |  x no number, ever   |
 | Upload       |  |  | Original documents        |  |   |    +----------------------+
 | web page     |--+->| named by their SHA-256    |  |   |
 | passkey      |  |  +---------------------------+  |   |    +----------------------+
 | LAN only     |  |  +---------------------------+  |   +--->|  Owner gate          |
 +--------------+  |  | Extraction, in place      |  |   |    |  real values         |
                   |  | text layer -> OCR ->      |  |   |    |  distinct token      |
                   |  | deterministic rules       |  |   |    +----------------------+
                   |  +---------------------------+  |   |
                   |  +---------------------------+  |   |    +----------------------+
                   |  | Fact store                |  |   +--->|  Human gate          |
                   |  | SQLite, inside the vault  |  |        |  everything, + PDF   |
                   |  +---------------------------+  |        |  passkey, LAN only   |
                   |                                 |        +----------------------+
                   |  No working copy outside.       |
                   |  Unmounted = unreadable.        |
                   +---------------------------------+
```

The document enters once and never leaves whole: three gates, three levels of detail, three
different authentications.

---

## Layer 1 - Disk: a volume that does not exist until it is opened

A 2 GiB file-backed image, formatted LUKS2 (aes-xts-plain64, 512-bit key, 4096-byte sectors),
carrying ext4, mounted on the host and bind-mounted into the containers as `/vault`.
Everything lives inside, and nowhere else: original documents, extracted text, the fact
database, and timestamped backups taken before risky operations. Documents are stored under
their SHA-256 (free de-duplication, and an end-to-end integrity check at restore time); writes
go through a temporary file and an atomic rename, so a power cut never leaves half a blob.

Scope: encryption at rest protects the disk **at rest** - stolen SD card or SSD, disposal, a
copied image file. It does not protect a running, compromised machine (limitation L1).

Scripts: `scripts/provision_luks.sh`.

## Layer 2 - Boot: the key is written nowhere

The passphrase lives in the homelab password manager and is distributed only by a **secrets
broker** that requires a client certificate (mTLS, signed by an internal CA). The ACL gives each
service only the fields it needs. At boot:

```
  UNLOCK SEQUENCE                               MEANWHILE
  ---------------                               ---------
  1 - container runtime starts               + - - - - - - - - - - - - +
      (the broker is itself a container)       service containers
          |                                  |  x refuse to start      |
          v                                     sentinel absent
  2 - unlock unit waits for the network,     |  = no write possible    |
      then for a healthy broker
          |                                  |  restart policy retries |
          v                                     until the mount
  3 - client certificate presented (mTLS)    + - - - - - - - - - - - - +
          |
          v
  4 - passphrase written to RAM only (tmpfs /run, mode 700)
          |
          v
  5 - cryptsetup open, mount, touch .vault-ok  -------> start allowed
          |
          v
  6 - passphrase wiped
```

The unlock unit is idempotent (already mounted -> nothing to do) and patient (after a boot
incident it waits up to five minutes for the container network instead of aborting). The stop
action does the reverse in the right order: stop the consumers, unmount, close.

Scripts: `scripts/unlock_luks.sh`, `scripts/vault-unlock@.service` (the fetch step is pluggable
here; the broker is not part of this repository).

## Layer 3 - The guard: an empty file that prevents a silent disaster

The scenario this layer forbids: the volume is not mounted (broker down, unlucky boot order,
manual operation). The mount point is then a plain empty directory on the host disk. The
container runtime mounts it anyway. The service starts, sees nothing wrong, creates a fresh
database and starts writing sensitive data **in plaintext on the unencrypted disk** - with no
alert anywhere.

The counter-measure is deliberately primitive: an empty file `.vault-ok` created *inside* the
encrypted filesystem. An empty directory does not contain it, by construction. The check runs
in the container entrypoint **before** the server or worker starts, and again in the app factory
and the worker loop for code paths that would not go through the entrypoint. The restart policy
turns the refusal into a retry loop that resolves itself once the volume is mounted.

Effect: an unavailability replaces a silent leak.

The same guard protects the journal service of Gnothi (`JOURNAL_REQUIRE_VAULT`). A related
trick in the airlock job: bind mounts use `--mount type=bind,...` rather than `-v`, because `-v`
silently *creates* an empty directory when the source is missing, while `--mount` fails.

Code: `sealed_vault/sentinel.py`, `scripts/docker-entrypoint.sh`. Tests: `tests/test_sentinel.py`.

## Layer 4 - Secrets: three, none in the repository

| Secret | Role |
|---|---|
| LUKS passphrase | opens the volume at boot |
| assistant token | assistant gate - booleans |
| owner token | owner gate - real values |

A one-shot sidecar presents the client certificate to the broker, writes the values to an
internal volume, and exits; the main container starts only after it succeeded and mounts that
volume read-only. The code reads the file first and falls back to an environment variable only
for tests. Trade-off: no broker, no vault (limitation L3).

Code: `sealed_vault/secrets.py`.

## Layer 5 - The boundary: extraction talks to nobody

Reading a lab report is exactly the job one would give an LLM, and exactly what one does not
want to do with health data. The original design put a three-lock hard gate in the homelab
inference router: the task policy describes no path to an external provider, the routing
function may not escalate, and the single call site refuses any external backend for health
tasks. Then measurement decided more radically: the models that fit on a Raspberry Pi were
unusable on real documents (a 1.5B model was fast but misclassified 2 documents out of 3; a 3B
model took about 110 s per document and was still wrong; a 7B model, starved of RAM, took more
than 200 s per call). Extraction switched to **pure deterministic rules** (text layer, else
French OCR, then regular expressions and a dictionary of canonical item names). There is no
model in that loop, so there is nothing to leak to.

Cost, stated honestly: rules must be widened format by format (reports from several labs and
years needed three widening passes). In exchange extraction is reproducible,
explainable and testable line by line. Any pipeline error sends the document to human review
rather than producing a silently wrong fact.

(The extraction rules themselves are specific to real documents and are **not** published.)

## Layer 6 - Egress: answer without quoting

The assistant never receives a number. Not the value, not the unit, not the reference range. It
receives booleans and shapes, all computed **inside** the vault: "is Analyte A low?" -> yes/no;
"is it going up?" -> an arrow.

| Gate | Auth | What passes | What never passes |
|---|---|---|---|
| **Assistant** | `X-Assistant-Token` | booleans, names of *allowed* items, sampling dates | value, unit, range, raw text, free-text notes, leave dates, the full item list, curves |
| **Owner** | `X-Owner-Token` (distinct secret) | real values, units, flags, dated points, the *full* item list, curve shapes, leave dates | raw document text |
| **Human** | passkey, LAN only | everything, including the PDF and manual correction | - |

**Default-deny vocabulary.** A table lists the items the assistant may ask about. Empty, the
assistant sees nothing. An item that is present but not allowed answers `found: false` -
**exactly like** an absent one. The allowlist does not only filter answers, it closes the
existence oracle. The owner curates it with checkboxes, never with SQL.

**The boundary was documentary, not effective** (fixed 2026-09-07). Four owner-only routes
lived under the assistant prefix with a comment "OWNER ONLY, never the LLM" - and the assistant
token on them. Whoever held that token could read leave dates and the full list of measured
items (that last route ignored the allowlist, so it made enumerable what curation hides). They
were moved behind the owner token with no compatibility alias, and each now has two tests: it
answers the owner token, it refuses the assistant token. Lesson kept in the code: the two gates
are **two distinct WSGI applications** with no shared route code, and leak tests target the
*full path*, because `/assistant/item` and `/owner/item` legitimately coexist with radically
different answers.

**Declared egress, closed by default.** `sealed_vault/egress.py` generalises Rule 3 into a
runtime mechanism: a route exists only if declared with a response shape; every 2xx body is
checked by the closed-key linter before leaving; a body that does not fit is withheld (500,
fail closed); error bodies must be bare RFC 9457 `problem+json`; the gate's manifest is pinned
by a test so that widening egress is always a reviewed diff. In production the same rule is
enforced structurally (hand-written minimal routes + negative leak tests); the runtime check is
a generalisation written for this repository.

Code: `assistant_gate.py`, `owner_gate.py`, `app.py`, `egress.py`, `shapes.py`.
Tests: `test_assistant_gate.py`, `test_gate_separation.py`, `test_egress.py`.

## Layer 7 - Network: reachable from nowhere, except through one gate

The container port is published on the host loopback only. Humans come through the reverse
proxy on an internal hostname: the `*.int` wildcard resolves only inside the network and does
not exist in public DNS; the certificate comes from an internal CA (so the service name never
appears in public Certificate Transparency logs); a WebAuthn passkey forward-auth sits in front.
No Internet exposure - an explicit decision. Fallback if the proxy is down: an SSH tunnel to the
loopback port, which already requires access to the machine.

---

## Gnothi: the airlock for LLM work on tier-3 data

Gnothi separates data by sensitivity **in the schema**, not as an afterthought:

| Tier | Content | Regime |
|---|---|---|
| 0 | raw factual streams (listening, reading, food) | ordinary lifeOS events |
| 1 | aggregated behaviour (habits, rhythms) | ordinary lifeOS events |
| 2 | shareable personal context (values, relationships) | ordinary lifeOS events |
| 3 | ultra-sensitive (private journal, intimate profile entries) | own encrypted vault, never on the shared bus, never processed by a cloud LLM |

### Drift detector - reads only metadata

Instead of asking generic questions to fill gaps, Gnothi watches tiers 0-2 for shifts (rhythm,
recurring themes, broken habits) and **recommends** re-reading a specific tier-3 section. It
never reads tier-3 content - only the section's opaque id and the date of its last sign of life
- and it can emit exactly two declared forms:

```json
{"form":"theme_drift","domain":"body","signal":"steps","direction":"down",
 "observed_on":"2026-02-07","sigma":1.2,"confidence":0.6,"source":"stats-engine"}

{"form":"section_stale","section":"s-3c9e","stale":true,
 "last_sign":"2026-02-11","threshold_days":7,"origin":"journal"}
```

Two corrections made in design review are encoded in the linter (`drift_forms.py`):
a section is an **opaque id**, never a title (the existence of a section with a given title is
already content); and the upstream engine's human-readable sentence can never ride along (closed
key set, plus no string over 64 characters whatever the key). Violation messages name the key and
the rule, never the value. Code: `drift_forms.py`, `drift.py`.

### The airlock - the model reads everything, only validated drafts come out

Turning journal fragments into draft profile entries is language work; rules cannot do it, so a
**local** model is in the loop. It runs in a disposable container:

```
 owner-side tool (host, root) --export--> vault/airlock/depot/input.json
   (section ids + prompts + fragments already read; never a profile entry)
                                                     |
 DISPOSABLE container: uid 1000, read-only rootfs, --cap-drop ALL, no-new-privileges, 150 MB
   /data  = vault/journal         READ-ONLY
   /depot = vault/airlock/depot
   network = the inference router only, task "local strict" (no external provider, no fallback
             to one; the task carries no `expect` field, because the router once logged the full
             prompt of tasks that did)
                                                     |
                                                     v
                                  depot/output-<ts>.json  (proposals validated by CODE)
 gate  <--ingest--  "proposed" addenda, each with source "journal:<sha256>"; the owner keeps or discards
```

* **Read-only / write-only.** The container reads the corpus and writes only the depot; the
  ingesting gate reads only the depot and writes only addenda. Never both in one process. The
  gate re-validates everything ("the gate does not take the depot's word for it").
* **The model decides nothing.** Existing section, existing prompt or none, provenance from
  {OBSERVED, DEDUCED, HYPOTHESIS} (never MEASURED), 40-400 characters, and an **anchor** that must
  be found verbatim in the fragment. The anchor is used for validation and dropped; the stored
  addendum keeps a reference, never a quotation. At most two proposals per fragment.
* **Erasure cascades.** A fragment erased from the journal takes with it the addenda derived
  only from it; otherwise erasure would be cosmetic.
* **Logs carry counts only** - never a word of the journal nor a section title. An LLM error is
  logged by exception *type*, because a chatty router could echo the input back.
* **Owner's property.** The airlock never writes a journal fragment or a profile entry itself,
  never notifies; proposals wait for the owner at the terminal.

Code: `sealed_vault/airlock.py`, `scripts/run_airlock.sh`. Tests: `tests/test_airlock.py`.

---

## Vault lifecycle: backup, restore, destroy

A generic vault manager (a shell tool in the homelab, described here, not published) took the
health vault's hard-coded scripts and made them a **service x subject** mechanism:

* **Every vault has its own credentials and its own restic repository** on an off-site,
  append-only backup station. Nothing is shared between two vaults, even of the same subject.
* **What is backed up is the mounted content, not the sealed image.** Measured before deciding:
  restic never re-uploads a whole LUKS image (global dedup), but every real write session costs
  about **8 MiB per pass, flat**, because ext4 journal and metadata scattered across the image
  invalidate ~1 MiB chunks - versus about **105 KB per photo** for mounted content (~75x less),
  plus file-level restore and per-vault deletion.
* **Off-site invariant: no secret able to decrypt a vault resides on the backup station.** It
  holds encrypted bytes and a bcrypt hash of the REST account. Consequences, all by *not doing*
  something: no retention/prune on vault repos (they grow tens of MB a year), freshness probed by
  the mtime of the newest snapshot file (no key needed), and **destroying a vault off-site is an
  `rm -rf` of its repository, which needs no key**. The invariant is checked continuously by a
  `check` command that alerts if a passphrase file appears on the station.
* **Two mandatory guards on each backup pass**: refuse (and alert) if the vault is not mounted,
  and refuse if it is mounted but empty - backing up an empty mount point is a silent success
  with zero protection.
* **Restore is rehearsed, in RAM.** The `prove` step restores the latest snapshot to `/dev/shm`
  (never `/tmp`: restoring plaintext to disk is exactly what the vault prevents) and compares it
  to the live vault: SQLite copies by content (`integrity_check` + counts, opened `immutable=1`
  so the check does not create `-wal`/`-shm` files), blobs by their SHA-256 name.

Offboarding (designed for a second subject, not built): the subject triggers it from their app;
after a one-hour delay a confirmation goes **only** to the vault's owner (no shared code path
with operator alerts); the link is valid 10-15 minutes; **inaction closes the request with no
destruction** - silence at any step is a stable state, never a default action. Effective
destruction must cover three places: the live vault, the off-site repository, and the broker
entries.
