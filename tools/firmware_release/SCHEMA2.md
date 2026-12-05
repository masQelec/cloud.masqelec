# Firmware publisher: manifest schema 2

Date: 2026-12-05
Development: G3BD-P334D36

## Source-version policies

The preparation command supports two mutually exclusive
source-version policies.

Legacy schema 1:

    --source-version 21.2.1
    --source-version 21.2.5
    --source-version 21.3

Schema 2:

    --same-generation

Schema 2 does not contain source_versions.

Schema 2 requires minimum_addon_version >= 2.3.20.

The minimum addon version is not a minimum firmware
source version.

The current director restricts updates to its supported
major generation.

The publication envelope remains schema 1.

## Publication workflow

1. Synchronize the repository without overwriting local work.
2. Verify the current signed publication.
3. Prepare the next sequence using the existing signing key.
4. Verify the manifest, signature and firmware TAR.
5. Execute the publisher dry run.
6. Obtain authorization for production publication.
7. Execute publication using the same prepared directory.
8. Verify public Release metadata and asset integrity.
9. Verify the signed publication in the production branch.
10. Verify administrative history and journal closure.
11. Synchronize the local repository.

The Kodi maintenance addon supporting the new schema
must be distributed before schema 2 production activation.

## GitHub draft confirmation

GitHub may acknowledge draft creation before subsequent
release discovery returns the created draft.

The publisher now performs bounded read-only confirmation
using delays of 0, 1, 2, 4 and 8 seconds.

There is only one draft creation POST per attempt.

The publisher validates release ownership and identifiers
before continuing.

A foreign release, invalid identifier, unexpected target
commit or inconsistent draft state is not adopted
automatically.

If confirmation is exhausted, publication stops and the
administrative journal remains available for recovery.

The publisher must not blindly recreate releases or
delete existing assets.

## Release mutation

Release publication explicitly preserves:

- tag_name
- target_commitish
- name
- body
- draft
- prerelease
- make_latest

This addresses a previously observed draft tag mutation
during a GitHub PATCH operation.

The revised PATCH behavior is covered by automated tests.
Live GitHub validation passed for both NG and NE publications.

## Recovery

On publication failure:

- Preserve the prepared signed publication.
- Preserve the administrative journal.
- Inspect the remote release and assets.
- Verify tag, release ownership and asset digest.
- Resume using the same prepared publication directory
  when remote and local state are consistent.

Never regenerate the signing key during recovery.

Never overwrite an existing production release to bypass
sequence or ownership validation.

## Previous production state before schema 2

NG:

- Manifest schema: 1
- Sequence: 3
- Tag: firmware-21-ng-000003
- Firmware: 21.3.1
- Build: 20261204191001
- Asset SHA256:
  500fa420e08831bada792466e65bb67f7838265a133104d2cb9d62f4e1985342

NE:

- Manifest schema: 1
- Sequence: 2
- Tag: firmware-21-ne-000002
- Firmware: 21.3.1
- Build: 20261204191100
- Asset SHA256:
  b8d9b8503bb8d45cb37fff5c4bda6b25991cf0cd7404b6d6bdb777de38072d7a

## Schema 2 publication plan (executed)

NG:

- Schema: 2
- Sequence: 4
- Minimum Cloud version: 2.3.20

NE:

- Schema: 2
- Sequence: 3
- Minimum Cloud version: 2.3.20

Reuse the previously audited firmware TAR files.

No firmware rebuild is required.

## Concurrent repository updates

The MASTER may publish encrypted MQC2 configuration
snapshots independently.

Do not overwrite or discard those commits.

Use fast-forward synchronization where possible.

Production metadata publication retains the expected
remote HEAD protection.

If remote HEAD changes during a publication, inspect
the administrative journal and remote state before
resuming.

## Test results

Firmware publication tool regression: 149 PASS.

Coverage includes:

- Legacy schema preparation.
- Schema 2 preparation.
- Strict policy selection.
- Minimum director version.
- Real Ed25519 signing and verification.
- Publication envelope compatibility.
- Monotonic publication sequence.
- Cross-target rejection.
- Delayed GitHub draft visibility.
- Draft confirmation exhaustion.
- Foreign release rejection.
- Explicit release metadata preservation.

No production publication was performed during these
automated tests.


## Final production results

Date: 2026-12-05

G3BD-P334D36K6: PASS

NG:
- Tag: firmware-21-ng-000004
- Manifest schema: 2
- Sequence: 4
- Release ID: 469896583
- Asset ID: 834637990
- Asset size: 256604160 bytes

NE:
- Tag: firmware-21-ne-000003
- Manifest schema: 2
- Sequence: 3
- Release ID: 469897374
- Asset ID: 834641623
- Asset size: 272025600 bytes

Both public releases were verified successfully.

GitHub asset digests matched their signed manifests.
Remote signed metadata matched the prepared files.
Administrative journals were closed.
Previous releases were preserved.
No manual draft correction was required.

The two publications completed on their first
execution using the revised publisher.

Delayed draft visibility recovery was not specifically
observed during this publication.

Production commit:
edffae0caa90edbd6e0bde4f492e1fcb8db9e67c

MASTER validation:
G3BD-P334D36K7: PASS

The device accepted NG sequence 4 and returned UP_TO_DATE.
No firmware reinstallation was necessary.

## Administrative lesson

Temporary metadata extracted from previous publication
envelopes must use safe file permissions.

Use umask 077 before creating manifest.json and manifest.sig.

The publisher correctly rejected group-writable metadata
with UNSAFE_INPUT_FILE during preparation.

Temporary permissions were corrected to 0600 and the
original signed contents were independently verified.

Do not weaken the publisher's safe_file validation.
