# Changelog

All notable changes to blitz-unlock are documented in this file.

## [2.8.11] — 2026-12-29

### Fixed
- Blitz **3.0.42** turns on Electron's embedded ASAR integrity fuse and adds a
  JavaScript SHA-256 check for `blitz_core.node`. Repacked archives previously
  exited before JavaScript ran (`code 4294930435`), so the release rolled back
  to an unpatched Blitz. Patching now disables only that integrity fuse (with
  a sidecar recorded for rollback) and refreshes `binary-hashes.json` for the
  patched native module, so all 14 patches apply and Blitz launches.

## [2.8.10] — 2026-12-29

### Fixed
- Added Blitz **3.0.42** to the verified builds. All patches apply cleanly to
  its sources, and the ARAM cooldown chunk still matches the exact rewrite
  signature. Patches now persist across Blitz updates to 3.0.42, and `upgrade`
  logs to `%USERPROFILE%\.config\blitz-unlock\blitz-cli.log` so hidden-update
  failures are diagnosable.

## [2.8.9] — 2026-12-26

### Fixed
- `aram-bench-swap` now bypasses Blitz's service-worker cache for the
  Blitz window, so the cooldown chunk rewrite reaches the page instead of
  being shadowed by the cached `var E=2500;` copy. Bench swaps no longer wait
  for Blitz's client-side 2.5-second cooldown.

## [2.8.8] — 2026-12-25

### Fixed
- The Windows installer now refreshes existing patch configuration through
  `blitz_cli config --write-recommended` instead of checking two hardcoded
  patch names. Upgrades now pick up newly recommended patches such as
  `aram-bench-swap`, merge them into the existing configuration, and keep a
  `.bak` copy.

## [2.8.7] — 2026-12-25

### Added
- New `aram-bench-swap` patch, enabled by default. It removes Blitz's
  client-side 2.5-second bench-swap cooldown in ARAM champion select, so the
  next bench swap is accepted immediately. It rewrites only the known remote
  cooldown constant, leaves LCU/server rules, timers, and teammate trades
  untouched, and falls back to the normal wait if Blitz changes the remote code.

## [2.8.6] — 2026-12-24

### Fixed
- Updated the `privacy-install-ping-off` patch anchor for Blitz 3.0.41's
  rewritten updater startup, so all enabled patches apply again.
- Blitz 3.0.41 is now in the verified version list alongside 3.0.35.

## [2.8.5] — 2026-12-09

### Fixed
- Badge-triggered updates now launch through a hidden `wscript.exe` wrapper
  instead of `cmd.exe /d /c`. This keeps the Python updater from opening a
  console window on Windows while the update continues after Blitz closes.
- The badge now shows "Updating Blitz... This can take a minute or two." while
  the updater runs, so the wait is clear.

## [2.8.4] — 2026-12-09

### Changed
- Badge-triggered updates now run detached, without an end-of-script pause.
- When the running patch is already the latest release, the badge runs the
  installed launcher directly instead of downloading and reinstalling the same
  wheel. This removes the repetitive pip work from the update.
- Updater failures now clear the in-progress state and explain that the update
  stopped, instead of leaving the badge on "Updating..." forever.

## [2.8.3] — 2026-12-09

### Changed
- The update badge no longer labels a newer Blitz build as untested or explains
  patch-failure fallbacks. A newer build now shows a normal "Blitz X is
  available" banner with **Update now**.
- The patch-status panel lists only the installed Blitz version, latest Blitz
  version, and patch version. The two verification rows and their "attempted
  anyway" values are gone.
- The up-to-date status now reads "Patch X is active on Blitz Y" instead of
  claiming verification, so unlisted builds get the same clean state.

## [2.8.2] — 2026-12-06

### Changed
- The update badge now sits in the top bar, directly after the Blitz version
  label, instead of floating at the right edge of the navigation bar.
- The badge icon is a filled 18 px shield that matches Blitz's own top-bar
  icons. It is grey at rest, highlights on hover, and keeps the coloured status
  dot. It re-measures the header on resize and stays clear of the nav controls.

## [2.8.1] — 2026-12-06

### Changed
- The patch-status panel is quieter: removed the "On patch failure" row and the
  footer note about check frequency and telemetry. The status, version rows,
  **Check now**, and **Update now** actions are unchanged.

## [2.8.0] — 2026-12-06

### Changed
- `blitz patch`, `blitz upgrade`, and the Windows installer now attempt the
  patches on every Blitz build instead of rejecting versions that are not in
  the verified list. The result decides support: all patches must apply and
  the patched app must launch. On failure, the pristine files are restored and
  Blitz continues running normally without patches.
- `--strict-versions` now opts back into the old preflight rejection for users
  who only want builds verified with this release. `--force` is accepted for
  compatibility but is no longer needed.
- The update badge now offers **Update now** for unverified Blitz builds and
  explains that patches will be attempted with automatic rollback on failure.
  `supported_versions` in the manifest is presented as the verified baseline,
  not as a hard allowlist.

## [2.7.1] — 2026-12-06

### Fixed
- Portable-runtime setup no longer depends on `Get-FileHash`. The installer
  invokes Windows PowerShell, which can inherit a `PSModulePath` from
  PowerShell 7 that hides the cmdlet; SHA-256 is now computed through .NET
  directly. This restores automatic private Python/Node.js provisioning when
  `install.bat` is launched from PowerShell 7 and is covered by the Windows CI
  smoke job.
- The PowerShell bootstrap now uses the same module-free SHA-256 check.

## [2.7.0] — 2026-12-06

### Added
- The Windows installer now provisions a private, per-user Python 3.14.10,
  pip 26.3, and Node.js 24.23.0 runtime when compatible system installs are
  missing. It needs no administrator rights, does not modify the system
  `PATH`, and does not require Python, Node.js, Git, or `winget` to be present.
  `winget` remains a fallback when the standalone downloads cannot run.
- The installer creates `%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd`, so the CLI
  works without Python's `Scripts` directory being on `PATH`.
- Windows CI now runs the batch installer end to end in a disposable profile,
  including the private runtime, wheel install, and CLI startup.

### Changed
- Standalone Python, pip, and Node.js downloads are version-pinned and checked
  against SHA-256 digests embedded in `install.bat` before extraction. The
  release wheel remains checked against the release's `SHA256SUMS.txt`.
- Runtime detection now validates the minimum version plus `pip` or `npx`
  availability; an incomplete private runtime is repaired instead of reused.
  The private Python `_pth` file keeps user site-packages and `PYTHONPATH` out
  of the runtime, and stale `blitz_cli` package directories are removed before
  an upgrade.
- README now documents the no-admin runtime, requirements, ARM64, SmartScreen,
  antivirus, proxy, uninstall, and recovery steps.

### Fixed
- Download and ZIP extraction fallbacks now pass paths through environment
  variables, so an apostrophe in a Windows profile name no longer breaks
  PowerShell quoting.
- A portable Node.js tree can now be installed across drives, and installer
  self-checks run outside the user's current directory so a stray `blitz_cli`
  folder cannot shadow the installed package.

## [2.6.0] — 2026-12-06

### Changed
- blitz-unlock is now distributed and supported on Windows only. The macOS and
  Linux code paths remain in the package as unadvertised best-effort
  development code, but releases publish only `install.bat`; `install.sh` was
  removed.
- The PowerShell bootstrap now downloads `SHA256SUMS.txt`, verifies
  `install.bat`, and fails closed. The batch installer no longer falls back to
  an unverified `main` source zip when the release or its checksums are
  unavailable.
- README corrected: `blitz update` only checks GitHub, the unsupported
  `update_channel` setting was removed, and platform support is documented as
  Windows 10/11 x64.

### Fixed
- The retained macOS code now looks for native modules under
  `Contents/Resources/binaries`, matching the official Blitz bundle, and passes
  `codesign --deep` before `--sign` so ad-hoc signing is valid.
- The installer `User-Agent` now follows the package version instead of a
  hardcoded `2.4`.
- The package version has one source of truth in `_version.py`, and the badge
  build script reads it from there.

## [2.5.0] — 2026-12-06

### Added
- One-click updates from the Blitz patch-status panel. When a patch or Blitz
  update is ready, **Update now** downloads the official release installer,
  verifies its SHA-256 checksum, and runs it in a terminal window. The
  installer updates blitz-unlock and reapplies the patches; Blitz closes and
  reopens automatically.
- Release assets now include `install.sh` alongside `install.bat`, so the
  in-app updater can verify and run the installer on macOS and Linux too.

### Changed
- Friendlier badge wording and clearer update states. The copy-command buttons
  were replaced by a single action button and a **Release notes** link.

### Security
- The badge runs in an isolated Electron world, authenticates its bridge with a
  per-load token, and only accepts real user clicks. **Update now** downloads
  the installer for the exact advertised release, verifies it against that
  release's `SHA256SUMS.txt`, and fails closed on any mismatch.

## [2.4.1] — 2026-12-06

### Fixed
- `install.bat` exits non-zero for an unknown option instead of printing the
  usage text and reporting success to the calling script.
- `install.sh` no longer declares an unused install directory.

### Changed
- CI and release checks now run ShellCheck on `install.sh`.

## [2.4.0] — 2026-12-06

### Added
- `blitz doctor` for installation, dependency, backup, disk, and network
  diagnostics, with `--json` and `--offline`.
- `blitz status --json`, `blitz patches --json`, `blitz config --json`, and
  `blitz --version` for scripting and support.
- `BLITZ_CLI_BLITZ_DIR` overrides Blitz's install directory, for portable
  installs and isolated testing.
- Automatic launch verification after `blitz patch` and `blitz upgrade`. A
  build that does not stay running is rolled back and the rollback itself is
  verified. `--no-verify` opts out. If the restored build still does not start,
  the command exits non-zero instead of reporting a successful upgrade.
- Verified Blitz installer downloads: the update feed's SHA-512 digest and
  size are enforced before execution, with an HTTPS host allowlist, bounded
  manifest reads, and streaming writes to a temporary file.
- Post-install version verification: an update only counts as installed when
  the version on disk matches the version published in Blitz's feed.

### Changed
- `install.sh` now prefers the release wheel over cloning `main`, verifies it
  against `SHA256SUMS.txt`, and keeps a source fallback for unavailable release
  assets. It can also install the package without `git` when the wheel is
  available.
- `install.bat` verifies `blitz-unlock-wheel.zip` against the release's
  `SHA256SUMS.txt` before installing it, and no longer launches Blitz twice:
  the CLI's built-in post-patch launch verification and rollback are used
  directly.
- `--dry-run` now guarantees that Blitz is not killed, no backup is written,
  no installer is downloaded, and no Blitz file is modified.
- Backups are written atomically, listing snapshots no longer creates
  directories, and restore requires an explicit target directory.
- `app.asar` replacement is transactional. The new archive is checked for
  header and file-offset integrity before the live file is swapped, and an
  unchanged `app.asar.unpacked` tree is left in place.
- The pristine `app.asar.orig` is version-gated: a patched or unknown-version
  backup is never restored over the live build.
- Blitz's Windows install is discovered through the uninstall registry as well
  as the standard folders; macOS/Linux cached native modules are found in
  their platform data directories.
- Process cleanup targets the installation path instead of the bare word
  `blitz`, so the CLI cannot terminate itself on Linux.
- macOS signatures are re-applied after every restore, rollback, or repack.
- Configuration loading uses `tomllib` on Python 3.11+ and `tomli` only on
  older versions; config writes are atomic.
- Version comparison now implements SemVer prerelease precedence, while build
  metadata is ignored for equality and hashing.
- Patch paths reject absolute paths and traversal, and JSON commands write
  machine-readable output without log prefixes.
- Patch version bumped to 2.4.0.

### Fixed
- Update manifests that are oversized, non-UTF-8, or point at an untrusted
  host fail closed with a clear error instead of being partially used.
- Installer filenames from the update feed are validated with a
  platform-independent allowlist, so path separators, alternate data streams,
  and shell metacharacters cannot escape the temporary download directory.
- A truncated repack, malformed ASAR entry, or failed unpacked-tree swap can
  no longer leave a live archive that Electron cannot start.
- Snapshot manifests with malformed entries or unsafe paths are rejected, and
  corrupted snapshots cannot be restored.
- `blitz rollback` re-signs the macOS bundle and refreshes cached native
  modules so the restored install launches.

### Security
- Added regression coverage for verified downloads, update-feed validation,
  atomic repacking, dry-run side effects, pristine-backup gating, manifest
  path handling, rollback safety, launch verification, and SemVer semantics.
- Release checks now include the badge generator check and the expanded test
  suite (108 tests).

## [2.3.1] — 2026-12-05

### Added
- One-click Windows installer (`install.bat`). It installs Python 3.12 and
  Node.js LTS with `winget` when they are missing, installs the latest release
  wheel (falling back to the `main` source zip), writes the recommended patch
  configuration, runs the safe update, verifies that Blitz starts, and rolls
  back if patching breaks it.
- Tagged releases publish `install.bat`, `blitz-unlock-wheel.zip`, the wheel
  and sdist, and `SHA256SUMS.txt`.

### Changed
- `install.ps1` is now a small bootstrap that downloads and runs `install.bat`
  instead of keeping a separate, outdated patch configuration flow.
- The Windows install documentation now covers the one-click batch and its
  `--dry-run`, `--verbose`, and `--yes` options.

### Fixed
- `--dry-run` no longer downloads the Blitz installer for `upgrade` or
  `install`.
- The native `blitz_core.node.orig` backup is refreshed when a new Blitz build
  ships a different pristine native module, so a failed patch cannot restore an
  older core.
- The `@electron/asar` repack CLI is pinned to 3.4.1 for reproducible output
  and Node.js 18 compatibility.
- Temporary Blitz installer downloads are cleaned up at process exit.

## [2.3.0] — 2026-12-05

### Added
- `blitz upgrade` (also used by the default `blitz` command) accepts Blitz
  updates from a patched or unpatched install. It installs the latest published
  build first, then attempts to patch it.
- Patching is retried once after a failure. If both attempts fail — or the new
  build is not supported — the pristine files are restored and the updated
  Blitz is left running normally without patches.
- A failed Blitz installer is retried once. If it still fails, a `pre-update`
  snapshot restores the previous files and leaves the install unpatched.
- The update panel now suggests `blitz upgrade` for a supported new Blitz build
  and `blitz patch` (without `--force`) for repatching.

### Changed
- `blitz upgrade` and `blitz patch` never recommend bypassing the version gate
  for an unsupported build.
- Patch version bumped to 2.3.0.

## [2.2.0] — 2026-12-05

### Added
- **Check now** button in the patch-status panel. It asks the main process to
  refresh the manifest and Blitz feed immediately instead of waiting for the
  six-hour interval; the renderer still performs no network requests.
- A note in the panel clarifying that download buttons only open the official
  page and that Blitz auto-update stays disabled.
- The manifest is fetched through the explicit `refs/heads/main` path so a manual
  check is not served a stale GitHub raw CDN response.

### Changed
- The "Blitz update ready" action names the target build (for example,
  "Download Blitz 3.0.37").
- Patching is now fail-closed. Unsupported or undetectable Blitz versions are
  rejected by default instead of patched with a warning; `--force` is the
  explicit override.
- Patch application is all-or-nothing. If any enabled patch cannot find its
  anchor, the run aborts and restores the pristine `app.asar` and native module,
  including cached native copies, so Blitz starts normally without patches.
- A pristine `app.asar.orig` from an older Blitz build is no longer restored
  over a newer live build. After a Blitz update, the pristine copy is refreshed
  from the new unpatched ASAR.
- Patch version bumped to 2.2.0.

## [2.1.0] — 2026-12-05

### Added
- In-app patch-status badge (`update-badge` patch): a shield button in the Blitz
  navigation bar plus a dismissible top banner.
- Update states for "Blitz update ready", "Blitz update, patch pending",
  "Patch update available", "Unsupported build" and "Unknown/offline".
- Main-process version check against the public `patch-manifest.json` and
  Blitz's `latest.yml` feed, cached for six hours; no account or machine data is
  sent and Blitz auto-update remains disabled.
- `patch-manifest.json` as the public source of supported Blitz versions and
  patch versions.
- Build script (`tools/build_update_badge.py`) that embeds the reviewed badge
  sources into the JSON patch, with a `--check` mode enforced by tests.

### Changed
- Patch version bumped to 2.1.0; `blitz update` reports the real package
  version instead of a hard-coded string.

## [2.0.0] — 2026-12-05

### Added
- Professional src-layout Python package (`blitz-unlock` on PyPI)
- Console script entry point: `blitz`
- `python -m blitz_cli` support via `__main__.py`
- Backward-compatible root `blitz.py` shim
- YAML/TOML configuration with `BLITZ_CLI_*` environment variable overrides
- Structured logging (console + optional rotating JSON file log)
- Custom exception hierarchy (`BlitzCLIError` and 8 subclasses)
- ASAR header parsing without full extraction (for version detection)
- ASAR extract → patch → repack with unpacked native module preservation
- SHA-256 verified installer downloads (atomic temp-then-move)
- Manifest-backed backup snapshots with integrity verification
- Atomic rollback to pre-patch state
- Platform abstraction for Windows/macOS/Linux
- macOS .dmg mount/copy, ad-hoc re-signing, quarantine clearing
- Patch schema validation (path traversal rejection, regex validation)
- CI pipeline (ruff, black, mypy, pytest) on Windows/macOS/Linux × Python 3.9–3.12

### Patches
- `pro-subscriber` — Inject `PRO_SUBSCRIBER` into `fetchUser()` GraphQL response
- `cdp-pro-subscriber` — CDP-based `PRO_SUBSCRIBER` injection into auth responses
- `cdp-ad-block` — CDP network-level ad/tracking domain blocking
- `remove-ad-slots` — Hide ad slot elements, restore full content width
- `disable-autoupdate` — Disable automatic updater (user preference)
- `ota-suppress` — Suppress OTA-triggered reloads and version notifications

### Changed
- macOS installer flow fixed (was calling `run_installer` which raises on macOS)
- Double-install bug fixed in `patch` command
- Patch conflict fixed between `cdp-ad-block` and `cdp-pro-subscriber`
- `--list-patches` flag added
- `--strict-versions` / `--force` version gating modes
- `--user` pip install + `~/.local/bin` PATH in shell installer
- PowerShell 5.1 compatibility (no ternary operator)

### Removed
- The original project's bundled licensing/security-control bypass binaries;
  patches are now explicit, auditable JSON files
- `curl | bash` / `iwr | iex` remote script execution
