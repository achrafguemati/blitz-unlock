# Changelog

All notable changes to blitz-unlock are documented in this file.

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
- All licensing/security-control bypass functionality from original `blitz-cli`
- `curl | bash` / `iwr | iex` remote script execution
