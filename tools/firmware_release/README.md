# KodiELEC Firmware Publisher

## Architecture

Production firmware distribution uses exclusively GitHub Releases
in masQelec/cloud.masqelec.

The local administrative tools belong to cloud.masqelec.
The runtime firmware director belongs to service.cloud.masqelec.

Generation 21 supports:

- Amlogic-ng.arm
- Amlogic-ne.aarch64

Publication metadata:

    firmware/21/Amlogic-ng.arm/publication.json
    firmware/21/Amlogic-ne.aarch64/publication.json

The metadata is stored in branch 21.

Firmware TAR files are stored as GitHub Release assets,
not as Git objects.

Release tags:

    firmware-21-ng-000002
    firmware-21-ne-000002

The sequence is independent for each platform.

No Google Drive configuration or rclone transport is required
for production firmware distribution.

Legacy rclone adapters remain exclusively for laboratory tests.

## Administrative environment

Run from Ubuntu.

Requirements:

- Python 3
- OpenSSL with ED25519 support
- GitHub CLI authenticated with repository write permission
- Access to the sibling service.cloud.masqelec source repository

Administrative root:

    ~/.config/masqelec/firmware-publisher/

The private signing key must remain outside all Git repositories.

Never distribute the private signing key, upload it to GitHub,
or include it in addon ZIP files.

An encrypted offline backup of the definitive key is required
before production activation.

Do not regenerate the definitive signing key.

## Commands

Inspect the supported command arguments:

    python3 firmware_release.py prepare --help
    python3 firmware_release.py verify --help
    python3 firmware_release.py disable --help
    python3 firmware_release.py publish --help

Publication dry run:

    python3 firmware_release.py publish \
        --target Amlogic-ng.arm \
        --folder "$PUBLICATION_FOLDER"

Effective publication, only after explicit authorization:

    python3 firmware_release.py publish \
        --target Amlogic-ng.arm \
        --folder "$PUBLICATION_FOLDER" \
        --execute

Use Amlogic-ne.aarch64 for NE.

## Publication procedure

1. Validate the compiled TAR and its metadata.
2. Generate and sign the publication.
3. Validate the publication locally.
4. Check the current authenticated remote sequence.
5. Persist the administrative transaction journal.
6. Create or resume the draft GitHub Release.
7. Upload the TAR without overwriting existing assets.
8. Verify the complete draft asset.
9. Publish the release.
10. Download the public asset and verify SHA256.
11. Atomically update publication.json using expectedHeadOid.
12. Verify public metadata and the asset identity.
13. Persist the confirmed publication history.
14. Close the transaction journal.

Disabled publications require metadata only.

The first publication for each platform must match exactly
the distributed signed disabled bootstrap, sequence 1.

## Recovery

If a publication is interrupted, rerun the command with
the same publication folder.

Do not delete the journal, reset the sequence, overwrite
an existing asset, or regenerate the signing key.

Conflicting or incomplete assets require administrative review.

A failed metadata confirmation may indicate GitHub cache
propagation delay. Preserve the journal and retry.

Revocation uses a new signed disabled publication with a
strictly increasing sequence.

Revocation does not delete previous firmware TAR files and
cannot undo an already completed native installation.

## Runtime security

The addon validates:

- Fixed repository and platform routes
- ED25519 signature
- Trusted public key fingerprint
- Release sequence and source compatibility
- TAR size, SHA256 and internal package structure
- Available storage and flash capacity
- Playback, recording and maintenance activity
- Reboot readiness
- Installed identity and KERNEL/SYSTEM hashes
- Post-boot service health

Recovery takes priority over discovering new releases.

Unknown files and uncertain transactions are preserved.

Public trust resources must not be writable by group or others.
Installation permissions must be validated on actual Kodi devices.

## Limitations

The native firmware installer does not provide an atomic A/B
rollback mechanism. Power loss during native installation may
require external recovery.

The old Settings updater must be inactive before enabling
the Cloud firmware director.

The bootstrap floor must remain compatible with existing
persistent release registries.

Generation migration requires explicit validation.

## Validation status

2026-12-04:

- Cloud regression: 2590 PASS
- Firmware administrative regression: 114 PASS
- MQC2 administrative regression: 22 PASS
- Total: 2726 PASS
- Complete NG/NE laboratory cycles: PASS
- Public GitHub repository access: PASS
- Administrative GitHub read-only snapshot: PASS

The director remains disabled until physical validation,
exclusive updater verification and production authorization.

Real GitHub Release asset publication remains pending.
