# blitz-unlock

Professional customization and feature unlock tool for the Blitz desktop client
on Windows.

`blitz-unlock` applies UI customization and feature-unlock patches to the
[Blitz](https://blitz.gg) desktop application (Electron). It reports the account
as a premium subscriber to the client (main process and web UI), hides ad slots,
optionally blocks ad/tracking domains, suppresses unwanted auto-updates and
OTA-triggered reloads, and provides safe backup/rollback for your Blitz
installation.

**Scope:** this is a personal-use customization tool. It does not touch Blitz's
servers, payment systems, or other users' accounts. Changes are applied locally
to the Blitz client files on your own machine and are fully reversible with
`blitz rollback`.

## Safety guarantees

- Patches are applied to an extracted copy, **syntax-checked with `node --check`**,
  repacked into a sibling archive, validated for header and file-offset
  integrity, and only then swapped into place atomically. A failed pack cannot
  leave Electron with a truncated `app.asar`.
- A **pristine backup** of the original `app.asar` is always taken from the
  unpatched build, never from an already-patched one. The backup must match the
  live Blitz version before it can be restored.
- After patching, the CLI **launches Blitz and confirms it stays running**. If
  the patched build exits, the pristine files are restored and a second launch
  verifies the rollback. The Windows installer uses the same flow. Use
  `--no-verify` only if you intentionally do not want Blitz launched. If even
  the restored build does not start, the command exits with an error and asks
  you to reinstall Blitz.
- Updates always install the latest Blitz build first and patch afterwards. The
  downloaded installer is verified against the size and SHA-512 digest in
  Blitz's update feed. Every build is attempted, including versions released
  after this patch version. If patching fails twice, Blitz is left running
  normally without patches instead of being broken.
- `--dry-run` never kills Blitz, downloads an installer, writes a backup, or
  changes a Blitz file.


## Install

### Requirements

- Windows 10 (1809 or newer) or Windows 11, x64. Windows 11 on ARM64 can run
  the x64 runtimes under emulation.
- About 400 MB of free disk space and an internet connection for the first run.
- No administrator rights, Python, Node.js, Git, or package manager required.

The installer uses a compatible Python 3.10+ and Node.js 18+ already on the
machine when available. Otherwise it downloads pinned, checksum-verified
standalone builds into `%LOCALAPPDATA%\blitz-unlock\runtime` and uses them only
for blitz-unlock. It never edits the system `PATH`, never needs admin rights,
and does not disturb other Python or Node.js installations. If the standalone
downloads cannot run on the machine, it tries `winget` as a fallback.

### Windows (one-click)

1. Download [install.bat](https://github.com/achrafguemati/blitz-unlock/releases/latest/download/install.bat).
2. Double-click it. If Windows SmartScreen warns about the downloaded file,
   choose **More info** -> **Run anyway** to continue.

The batch file downloads the latest release bundle and verifies it against the
published `SHA256SUMS.txt`. It refuses to install when the checksums are
missing or do not match. It then writes the recommended patch configuration,
updates Blitz, applies the patches, and verifies that Blitz starts. If patching
breaks Blitz, it rolls back to the pristine files automatically.

It can also be run from a terminal:

```bat
install.bat --dry-run
install.bat --verbose
install.bat --yes
```

`--dry-run` does not change Blitz, write the recommended configuration, or
create the launcher. The first run can still download and install the
blitz-unlock package and its private runtimes.

The installer creates a launcher at
`%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd`, so the `blitz` command does not need
to be on `PATH`:

```bat
"%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd" status
```

### Windows (PowerShell one-liner)

```powershell
iwr -useb https://raw.githubusercontent.com/achrafguemati/blitz-unlock/main/install.ps1 | iex
```

The PowerShell script is only a bootstrap. It downloads `install.bat` and
`SHA256SUMS.txt` from the latest release, verifies the batch file's SHA-256
digest, and runs it only when they match. It never falls back to an unverified
copy. The batch installer also provisions Python and Node.js when they are
missing.

### From source (developers)

```bash
# Clone
git clone https://github.com/achrafguemati/blitz-unlock.git
cd blitz-unlock

# Install as a Python package
pip install .

# Run
blitz
```

## Usage

```
blitz                        safe update: install latest, patch twice, fall back to normal
blitz upgrade                same as above; accepts updates from a patched install
blitz install                download and install Blitz (no patching)
blitz patch                  patch an existing Blitz installation
blitz patch <installer>      install from a local file, then patch
blitz status                 show installation and version status
blitz status --json          machine-readable status
blitz doctor                 check Blitz, Node.js, backups, disk, and network health
blitz verify                 launch Blitz and confirm it stays running
blitz rollback               roll back to the last backup snapshot
blitz patches                list patches and their enabled state
blitz config                 show the active configuration
blitz update                 check GitHub for a newer blitz-unlock release (check only)
blitz --version              show the installed blitz-unlock version
```

`blitz update` never installs anything. To upgrade blitz-unlock, rerun the
Windows installer (or reinstall the wheel) and then run `blitz patch`.


Options:

```
--config <file>     Path to a YAML/TOML configuration file
--dry-run           Show what would be done without making changes
--verbose           Enable debug logging
--quiet             Show warnings and errors only
--no-backup         Skip creating a backup before patching
--no-verify         Do not launch Blitz after patching (not recommended)
--force             Accepted for compatibility; unverified builds are attempted anyway
--strict-versions   Only patch Blitz versions verified in this release
```

`--no-verify` is available on `patch` and `upgrade`. The default is to launch
Blitz once after patching so a broken build is caught immediately. On a headless
or remote machine, use `--no-verify` and run `blitz verify --no-launch` instead.

The CLI writes logs to stdout and keeps JSON output clean, so
`blitz status --json | jq` works without filtering log lines.

## Configuration

Create `~/.config/blitz-unlock/config.yaml` (or `.toml`; the legacy
`~/.config/blitz-cli/` path is still read as a fallback):

```yaml
# Patch control
enabled_patches:
  - pro-subscriber
  - cdp-pro-subscriber
  - remove-ad-slots
  - disable-autoupdate
  - ota-suppress
  - privacy-anon-machine-id
  - privacy-machine-info-off
  - privacy-crash-reports-off
  - privacy-machine-segment-off
  - privacy-install-ping-off
  - privacy-machine-id-file
  - privacy-block-telemetry
  - update-badge
disabled_patches:
  - ad-block

# Behaviour
dry_run: false
verbose: false
no_backup: false
force: false

# Update control
verify_downloads: true
```

Environment variables prefixed with `BLITZ_CLI_` override config file values,
e.g. `BLITZ_CLI_VERBOSE=1` or `BLITZ_CLI_VERIFY_DOWNLOADS=0`. Environment
variables use the upper-case field name after the prefix.

`BLITZ_CLI_BLITZ_DIR` is a path override rather than a config field. It points
the CLI at a custom Blitz install (for example a portable build or an isolated
test copy). When it is unset, the CLI checks the standard install folders and
the Windows uninstall registry.

`verify_downloads` is enabled by default. It requires Blitz's update feed to
publish a SHA-512 digest and size for the installer, and refuses to run an
installer that does not match. Disable it only for a feed you control or an
offline test.

## Supported platforms

blitz-unlock is distributed and supported on **Windows 10 (1809 or newer) and
Windows 11, x64**. On Windows 11 ARM64, the x64 Python and Node.js runtimes run
under Microsoft's emulation; native ARM64 builds are not published yet.

Blitz does not publish a Linux client. macOS and Linux code paths remain in the
package as unadvertised, best-effort development code; they are not covered by
the installers, release assets, or support.

## Supported Blitz versions

Patches are verified against Blitz **3.0.35** and are matched by exact source
anchors. That version is the compatibility baseline, not a hard allowlist:
`blitz patch`, `blitz upgrade`, and the Windows installer attempt the patches on
every detected Blitz build, including versions released after this blitz-unlock
version. Support is decided by the result, not by a version number.

Patching is all-or-nothing. If any enabled patch cannot find its anchor, the
result fails JavaScript validation, or the repacked build does not launch, the
run aborts and restores the pristine files **before** leaving a broken app in
place. Blitz keeps its normal, unpatched files and stays usable.

Run `blitz status` to see whether the installed build is in the verified list.
`blitz patch` warns when a build is untested, then tries anyway. If the patches
do not apply, it reports that the build is not supported by this release and
leaves Blitz unpatched. `--strict-versions` opts back into rejecting unverified
builds before any file is touched. `--force` is accepted for compatibility but
is no longer needed.

`blitz upgrade` (and running `blitz` with no command) installs the latest
published Blitz build and tries to patch it twice. If both attempts fail, the
new Blitz is left in its normal, unpatched state so it still launches. A patched
install can therefore accept any Blitz update without getting stuck; you keep
the Premium/privacy patches when they apply cleanly and otherwise keep a working
client.

## Update indicator

With the `update-badge` patch enabled, Blitz shows a small shield button in the
top bar, directly after the Blitz version label, and a one-line banner when
action is needed.
It never enables Blitz's auto-updater. It only downloads an installer or
changes Blitz after you press **Update now**.

The indicator compares three values:

- the running Blitz version (from the Electron app, not the page URL)
- the latest Blitz version published in Blitz's public `latest.yml` feed
- the versions listed as verified by the current [patch manifest](patch-manifest.json)

| State | Indicator | Meaning |
|-------|-----------|---------|
| Up to date | green dot | The running Blitz build is verified and no newer build is published. |
| Blitz update ready | orange banner | A newer Blitz build is out and this patch was verified against it. **Update now** installs it and reapplies the patches. |
| Blitz update, untested | orange banner | A newer Blitz build is out but has not been verified yet. **Update now** installs it and attempts the patches; if they fail, Blitz runs normally without patches. |
| Patch update available | orange banner | A newer blitz-unlock release is published. **Update now** installs it and reapplies the patches. |
| Unknown | grey dot | The manifest or feed could not be reached; the check retries automatically. |

Click the shield (or **Details** in the banner) to see the installed and latest
versions, whether each is verified, a **Check now** button, and an **Update now**
button when an update is ready. Dismissing a banner only hides that event; a new
version brings it back.

**What Update now does**

1. Downloads `install.bat` for the exact release advertised by the patch
   manifest.
2. Verifies the installer against that release's `SHA256SUMS.txt`. If the
   release is unavailable or the checksum does not match, nothing runs.
3. Opens a terminal window and runs the official installer. It updates
   blitz-unlock, installs the latest Blitz build when needed, reapplies the
   recommended patches, and checks that Blitz starts. If patching fails twice,
   Blitz stays on the new build and runs normally without patches.
4. Blitz closes and reopens automatically. The terminal shows progress and
   errors; if you close it before it finishes, reopen Blitz and try again.

If Blitz 3.0.37 is published, the panel reports it immediately:

- **Patch verified against 3.0.37:** an orange "Blitz 3.0.37 is ready" state and
  an **Update now** button. It installs Blitz 3.0.37, reapplies the patches, and
  restarts Blitz. If patching fails twice, the new build stays installed and
  runs normally without patches.
- **Patch not verified yet:** an orange "Blitz 3.0.37 is available (untested)"
  state, still with an **Update now** button. It installs Blitz 3.0.37 and
  attempts the patches. If they apply, Blitz restarts patched; if not, the
  pristine files are restored and Blitz runs normally without patches.

The check runs on launch, at most once every six hours while Blitz is open, and
whenever you press **Check now**. It sends no account, machine, or usage data:
one GET for the public manifest and one GET for Blitz's public version feed (the
same feed the official updater reads). Pressing **Update now** also downloads
the installer, checksum file, and release assets from GitHub. Disable the patch
in `config.yaml` if you prefer no update checks at all.

The `supported_versions` field in `patch-manifest.json` now lists builds that
have been verified, not builds that are allowed. When a new Blitz build is
tested, add it to `supported_versions`, set `latest_blitz_version`, and commit.
Bump the package version when the patch code or behavior changes. Older builds
see "update ready" once the new version is marked verified; unverified builds
still see the update prompt and attempt the patches.

## Patches

| Patch | Description |
|-------|-------------|
| `pro-subscriber` | Injects `PRO_SUBSCRIBER` into the main-process `fetchUser()` result so game handlers and window sizing treat the account as premium. |
| `cdp-pro-subscriber` | Rewrites the web app's `auth.blitz.gg` GraphQL response via the Chrome DevTools Protocol (Fetch domain) so the UI shows Premium. Also drops science/GA/geo-IP requests and scrubs the stored hardware fingerprint. |
| `remove-ad-slots` | Hides ad slot elements and restores full content width after page load. |
| `disable-autoupdate` | Disables the automatic updater so a new Blitz build cannot replace the patched files unexpectedly. |
| `ota-suppress` | Suppresses OTA-triggered web app reloads and version notifications. |
| `privacy-anon-machine-id` | Returns a random per-install id instead of the hardware machine id to the renderer. |
| `privacy-machine-info-off` | Stops exposing CPU, GPU, RAM, monitor and window-size data to the renderer. |
| `privacy-crash-reports-off` | Disables Electron/Sentry crash-dump uploads. |
| `privacy-machine-segment-off` | Removes the `SHA-256(machineId)` fingerprint lookup against `data.v2.iesdev.com`. |
| `privacy-install-ping-off` | Removes the first-install `APP_INSTALL` ping that sends the raw machine id to `science.v2.iesdev.com`. |
| `privacy-machine-id-file` | Writes the random per-install id to `.machineId` instead of the real hardware id. |
| `privacy-block-telemetry` | Blocks Blitz science analytics, Google Analytics/GTM and the geo-IP lookup at the Electron session layer. |
| `update-badge` | Adds the top-bar patch-status indicator, the update banner, and a manual **Check now** action. It compares the installed Blitz version with the public patch manifest and Blitz's `latest.yml` feed; it does not enable auto-update. |
| `ad-block` | Blocks ad/tracking hosts at the Electron session level (disabled by default; conflicts with `privacy-block-telemetry`, enable only one). |

Pro patches change the subscription status reported to the local Blitz client.
Back up your data before patching.

## Privacy

The default privacy patches remove the client-side data collection that is not
needed for the app to work:

- `science.v2.iesdev.com` analytics events (page views, game events, ad events)
- Google Analytics / Google Tag Manager
- the `utils.iesdev.com/api/geo-ip` country lookup
- Electron crash-dump uploads
- the `SHA-256(machineId)` machine-segment lookup
- raw hardware-id exposure through the renderer IPC and `.machineId`

After patching, `$blitz:app:science` in the web app contains no machine id,
computer specs or location; the random id is stored in `%APPDATA%\.blitz-anon-id`.
The main window and overlay are unaffected, and first-party `blitz.gg` /
`iesdev.com` content requests still work.

**Limits.** This reduces the client-side fingerprint, but it cannot make the
patch invisible. Blitz's auth server knows the account's real subscription; the
Premium unlock rewrites only the response the client sees. Premium-only server
endpoints, account-level analytics and any future integrity check still run on
Blitz's side. If a ban matters to you, use a disposable account. No client patch
can guarantee undetectability.

Blitz's own auto-updater stays disabled because a new build can change the
source anchors and the native verifier layout. Updates are explicit instead:
run `blitz upgrade` (or provide an installer to `blitz patch <installer>`).
The new build is installed first, then patched. Unverified builds, failed
anchors, and failed launch checks are handled safely — the pristine files are
restored and Blitz runs normally without patches. The
[update indicator](#update-indicator) tells you when a new build is available
and whether this patch version has verified it.

## Backup and rollback

Before patching, blitz-unlock restores the live `app.asar` from a pristine
`app.asar.orig` (created from the original unpatched build the first time) and
then snapshots `app.asar` and the Blitz native binaries in a
`.blitz-cli-backups` directory next to the Blitz install (for example
`%LOCALAPPDATA%\Programs\.blitz-cli-backups`). Each snapshot is recorded with
SHA-256 checksums in a manifest, so a backup can never silently become an
already-patched build. A patched or unreadable `app.asar.orig` is never restored
over a different live version; the CLI refuses and asks you to reinstall
instead. `blitz upgrade` also writes a `pre-update` snapshot; if the installer
fails twice, those files are restored and the install is left unpatched so
Blitz still starts.

Blitz 3.0.35 ships a native ASAR verifier in
`resources/binaries/blitz_core.node`. The patcher applies a two-byte fail-open
fix to that verifier (keeping the instruction length identical), keeps the
pristine module as `blitz_core.node.orig`, and patches the copies Blitz caches
under `%APPDATA%\Blitz\blitz-deps\`. Without this, any repacked ASAR makes Blitz
exit with code 3 and write `E6 Error.` to `crash.log`.

To roll back:

```bash
blitz rollback
```

This verifies the snapshot integrity, restores the backed-up files, refreshes
cached native modules, and restores Blitz to its pre-patch state.

If a patched build fails its automatic launch check, the CLI performs this
rollback itself and then launches Blitz again to confirm the unpatched install
still starts. The same information is available without changing anything:

```bash
blitz status
blitz doctor
blitz rollback --list
```

## Uninstall

1. Restore Blitz before removing the tool:

   ```bat
   "%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd" rollback
   ```

   If the launcher is already gone, run `python -m blitz_cli rollback` with the
   Python that installed the package, or reinstall Blitz.

2. Remove blitz-unlock itself:

   - **Private runtime (the default on machines without Python):** delete
     `%LOCALAPPDATA%\blitz-unlock`. There is no system Python package to
     uninstall.
   - **Existing system Python:** run `python -m pip uninstall blitz-unlock`,
     then delete `%LOCALAPPDATA%\blitz-unlock` to remove the launcher. Shared
     dependencies such as `requests` may remain; they are safe to leave.

3. Optional: delete `%USERPROFILE%\.config\blitz-unlock` to remove the patch
   configuration.

Uninstalling blitz-unlock never uninstalls Blitz. Backups under
`%LOCALAPPDATA%\Programs\.blitz-cli-backups` can be deleted after confirming
that Blitz starts without patches.

## Security

- Blitz installer downloads are **verified by default**. The update feed's
  size and SHA-512 digest are enforced, the download host must be an approved
  `blitz.gg` host, and manifests are size-bounded and UTF-8 checked before use.
- Release artifacts are published with `SHA256SUMS.txt`, and the release
  workflow verifies that the tag matches both `pyproject.toml` and
  `blitz_cli.__version__` before building. Each artifact also receives a
  GitHub build-provenance attestation.
- The standalone Python, pip, and Node.js downloads in `install.bat` are
  version-pinned and checked against SHA-256 digests embedded in the installer
  before they are extracted. A changed download is refused.
- Before installing a downloaded release, you can verify it:

  ```bash
  sha256sum -c SHA256SUMS.txt
  gh attestation verify blitz_unlock-2.8.2-py3-none-any.whl \
    --repo achrafguemati/blitz-unlock
  ```
- Patch files are JSON schema-validated. Absolute paths and `..` traversal are
  rejected before extraction, so a patch cannot write outside the extracted
  ASAR tree.
- Repacked archives are checked for header, entry, and offset integrity before
  the live file is replaced. Backups are checksummed and restored atomically.
- The CLI itself sends no account, machine, or usage data. Its only network
  requests are the Blitz update feed, GitHub release checks, and the public
  patch manifest used by the optional badge.

The Windows installers are convenience bootstraps. If you want to review every
step, clone the repository and run `pip install .` as shown above. The batch
installer downloads the release wheel bundle over HTTPS and verifies it against
the release's `SHA256SUMS.txt`; the PowerShell bootstrap verifies `install.bat`
against the same checksum file before running it. If the release or checksums
are unavailable, both stop with manual-download instructions instead of
installing unverified source. Neither executes a third-party installer script
with shell privileges.

## Troubleshooting

Start with the diagnostics, which do not modify Blitz:

```bat
"%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd" doctor
"%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd" doctor --offline
"%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd" status
"%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd" status --json
```

If that launcher is not available, use `python -m blitz_cli` with the Python
that installed the package.

- **SmartScreen warns about `install.bat`** — choose **More info** ->
  **Run anyway**. You can check the file first with
  `Get-FileHash .\install.bat -Algorithm SHA256` and compare it with the
  `install.bat` entry in the release's `SHA256SUMS.txt`.
- **Antivirus or Windows Defender blocks the download or runtime** — allow
  `%LOCALAPPDATA%\blitz-unlock` and the installer's `%TEMP%` folder. The
  installer downloads official Python, pip, and Node.js builds only from
  python.org, files.pythonhosted.org, and nodejs.org, and verifies each against
  a built-in SHA-256 digest before extracting it. Nothing is installed with
  administrator rights.
- **Download fails behind a proxy or firewall** — the installer uses the
  Windows system proxy settings. If your network needs an explicit proxy, set
  `HTTPS_PROXY` before running it. The required hosts are `github.com`,
  `objects.githubusercontent.com`, `raw.githubusercontent.com`,
  `www.python.org`, `files.pythonhosted.org`, `pypi.org`, and `nodejs.org`.
- **"Python 3.10+ could not be installed automatically" or "Node.js 18+ could
  not be installed automatically"** — check the internet connection and free
  disk space, then rerun. As a fallback, install Python 3.10+ and Node.js 18+
  manually and run the installer again. To force a clean private runtime,
  delete `%LOCALAPPDATA%\blitz-unlock\runtime` first.
- **Windows 11 ARM64** — the installer uses x64 Python and Node.js under
  Microsoft's emulation. If those binaries cannot start, it tries `winget`. A
  native ARM64 bundle is not published yet.
- **Patched Blitz exits immediately** — the CLI should already have rolled
  back. Run `rollback` if it did not, then `verify` to confirm the unpatched
  build starts.
- **"not supported by blitz-unlock"** — the patches were attempted on the
  installed Blitz build and at least one anchor did not match. Blitz was
  restored and is running unpatched. Update blitz-unlock to pick up new anchors,
  or keep using this build without patches. `--force` no longer changes this;
  only `--strict-versions` restores the old preflight rejection.
- **Blitz not found** — set `BLITZ_CLI_BLITZ_DIR` to the folder containing
  `Blitz.exe`, then rerun `doctor`.
- **`npx` or Node.js missing** — the installer should provision a private
  Node.js. If you installed the Python package manually, install Node.js 18 or
  newer; the repack step uses `@electron/asar` through `npx`.
- **A patch update is available** — rerun the installer, or run `patch` after
  updating the package. The update badge shows the same command.
- **The installer window closes before you can read an error** — open Command
  Prompt in the download folder and run `install.bat --yes`. The window stays
  open and shows the failing step.

## Development

```bash
# Clone and create a virtual environment
git clone https://github.com/achrafguemati/blitz-unlock.git
cd blitz-unlock
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# Install in editable mode with dev dependencies
pip install -e ".[dev]"

# Regenerate the embedded update-badge patch after editing tools/update_badge_*.js
python tools/build_update_badge.py
python tools/build_update_badge.py --check   # CI mode

# Run lint and tests
ruff check src tests tools
black --check src tests tools
mypy src
pytest -v

# Build the package
python -m build
```

## License

MIT

## Disclaimer

This tool is not affiliated with Blitz or IES Developments. Use at your own
risk. Modifying the Blitz client may violate Blitz's terms of service and
could result in account restrictions. Back up your data before patching.
