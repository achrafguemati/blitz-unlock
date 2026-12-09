# Background update experience

Date: 2026-12-09
Status: approved (user chose option A)

## Intent

Pressing **Update now** in the Blitz badge should not open a console window,
should never wait for a keypress, and should not reinstall blitz-unlock when the
running patch is already the latest release. The update should run quietly in
the background and Blitz should restart when it finishes.

## Root causes

- `tools/update_badge_main.js` starts `install.bat` with `cmd.exe /d /k` and no
  `--yes`. `/k` leaves the console open, and `install.bat` pauses at the end
  unless `NO_PAUSE` is set.
- The badge always downloads, checksum-verifies, and runs `install.bat`.
  `install.bat` then downloads and pip-installs the same wheel even when
  `patchLatest === PATCH_VERSION`. A dry run measured 11.3s for that redundant
  bootstrap.

## Goals

- No visible console window during a badge-triggered update.
- No pause or keypress at any point.
- Skip the redundant wheel download/build/install when the running patch
  version already matches the latest release.
- Keep the verified `install.bat` path for an out-of-date patch or a missing
  launcher.
- Keep checksum verification, all-or-nothing patching, rollback, and the 10s
  launch check.

## Non-goals

- Pre-downloading the Blitz installer in the background.
- Changing the CLI patch/update semantics or the launch verification window.
- Enabling Blitz auto-update.

## Chosen approach

### Hidden execution

All updater processes spawned by the badge use `windowsHide: true`. The
fallback path runs `cmd.exe /d /c install.bat --yes` from the verified temp
directory. `--yes` sets `NO_PAUSE`, so the script exits instead of prompting.

### Fast path

When the latest patch release equals the running `PATCH_VERSION` and
`%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd` exists, the badge runs that launcher
with `upgrade` directly, hidden. This skips downloading `install.bat`, the wheel
zip, and `SHA256SUMS.txt`, and skips the pip reinstall. The existing CLI then
checks the Blitz feed, downloads and installs Blitz only if needed, reapplies
patches, and verifies the launch. If the launcher is missing or the patch is
out of date, the badge uses the verified `install.bat` path.

### Feedback and failures

Spawn errors are reported through the existing action-result channel. A
non-zero child exit clears the in-flight flag and reports that the update did
not finish, so the user can retry or open Release notes. A successful child
exit keeps the existing "Blitz will restart" behavior because Blitz may already
be restarting.

### Copy

Remove "terminal window" from every badge string. Use plain background wording:
the update runs in the background and Blitz restarts when it finishes.

## Testing

- Static/VM tests for `windowsHide`, `cmd.exe /d /c`, `--yes`, the direct
  launcher fast path, and the install.bat fallback.
- Renderer tests asserting no "terminal window" copy.
- Generated patch check.
- Manual/Playwright copy check.

## Release

Ship as blitz-unlock 2.8.4. Keep `install.bat` ASCII/CRLF. Do not touch the
user's running Blitz until the final retest of the built release.
