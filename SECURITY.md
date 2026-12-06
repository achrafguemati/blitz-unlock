# Security policy

## Supported versions

Security fixes are provided for the latest release line. At the time of
writing that is **2.6.x**.

## Reporting a vulnerability

Please do **not** open a public issue for a security problem.

- Preferred: use GitHub's private vulnerability reporting on
  <https://github.com/achrafguemati/blitz-unlock/security/advisories/new>.
- Alternatively, email <achrafguemati557@gmail.com> with a description,
  reproduction steps, and the affected version.

You can expect an acknowledgement within a few days. Please allow time for a
fix and a release before publishing details.

## Scope

This project modifies local Blitz client files. Reports about Blitz itself,
its servers, payment systems, or account enforcement are out of scope and
should go to Blitz. In scope are issues in this repository, including:

- download or update verification bypasses
- in-app update bridge or trusted-click bypasses
- path traversal or unsafe archive/ASAR handling
- backup, rollback, or restore integrity failures
- privilege or process-handling bugs in the installers
- release or CI supply-chain weaknesses

## In-app updates

The update badge runs in an isolated Electron world. Its bridge to the main
process uses a fresh random token per load and only accepts real user clicks,
so page scripts cannot forge an update request. **Update now** downloads the
installer for the exact release advertised by the patch manifest, verifies it
against that release's `SHA256SUMS.txt`, and fails closed on any mismatch. It
never enables Blitz's auto-updater.

## Verifying releases

Every tagged release publishes `SHA256SUMS.txt` and a GitHub build-provenance
attestation. See the Security section of the README for verification commands.
