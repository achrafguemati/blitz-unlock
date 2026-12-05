# blitz-unlock

Professional customization and feature unlock tool for the Blitz desktop client.

`blitz-cli` applies UI customization and feature-unlock patches to the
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
  and only then repacked. A patch that would break Blitz is rejected before the
  live `app.asar` is touched.
- A **pristine backup** of the original `app.asar` is always taken from the
  unpatched build (never from an already-patched one).
- The Windows installer launches Blitz after patching and **auto-rolls back** if
  it fails to stay running.


## Install

### From source (this repository)

```bash
# Clone
git clone https://github.com/achrafguemati/blitz-unlock.git
cd blitz-unlock

# Install as a Python package
pip install .

# Run
blitz
```

### One-line install

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/achrafguemati/blitz-unlock/main/install.sh | bash
```

**Windows (PowerShell)**

```powershell
iwr -useb https://raw.githubusercontent.com/achrafguemati/blitz-unlock/main/install.ps1 | iex
```

The installers fetch the repository, install Python/Node.js dependencies, and
run `blitz` against your Blitz installation.

## Usage

```
blitz                        download, install, and patch Blitz
blitz install                download and install Blitz (no patching)
blitz patch                  patch an existing Blitz installation
blitz patch <installer>      install from a local file, then patch
blitz status                 show installation and version status
blitz verify                 launch Blitz and confirm it stays running
blitz rollback               roll back to the last backup snapshot
blitz update                 update blitz-cli itself (reinstall from source)
```

Options:

```
--config <file>     Path to a YAML/TOML configuration file
--dry-run           Show what would be done without making changes
--verbose           Enable debug logging
--no-backup         Skip creating a backup before patching
--force             Patch even if the Blitz version is not in the supported list
```

## Configuration

Create `~/.config/blitz-unlock/config.yaml` (or `.toml`; the legacy
`~/.config/blitz-cli/` path is still read as a fallback):

```yaml
# Patch control
enabled_patches:
  - pro-subscriber
  - cdp-pro-subscriber
  - remove-ad-slots
disabled_patches:
  - ad-block
  - disable-autoupdate
  - ota-suppress

# Behaviour
dry_run: false
verbose: false
no_backup: false
force: false

# Update control
verify_downloads: true
update_channel: stable
```

Environment variables prefixed with `BLITZ_CLI_` override config file values,
e.g. `BLITZ_CLI_VERBOSE=1`.

## Supported platforms

| Platform | Installer | Notes |
|----------|-----------|-------|
| Windows  | `.exe`    | x64 |
| macOS    | `.dmg`    | Intel & Apple Silicon |
| Linux    | `.deb`    | x64 |

## Supported Blitz versions

Patches are authored against Blitz **3.0.35** (the current 3.0.x line). They are
matched by exact source anchors; if a future build changes those lines, the
patch is skipped automatically rather than corrupting the app.

Run `blitz status` to check your installed version. By default, unsupported
versions produce a warning and patching continues; use `--strict-versions` to
abort on unsupported builds, or `--force` if you know the patches apply.

## Patches

| Patch | Description |
|-------|-------------|
| `pro-subscriber` | Injects `PRO_SUBSCRIBER` into the main-process `fetchUser()` result so game handlers and window sizing treat the account as premium. |
| `cdp-pro-subscriber` | Rewrites the web app's `auth.blitz.gg` GraphQL response via the Chrome DevTools Protocol (Fetch domain) so the UI shows Premium. |
| `remove-ad-slots` | Hides ad slot elements and restores full content width after page load. |
| `ad-block` | Blocks ad/tracking hosts at the Electron session level (disabled by default). |
| `disable-autoupdate` | Disables the automatic updater (disabled by default). |
| `ota-suppress` | Suppresses OTA-triggered web app reloads and version notifications (disabled by default). |

Pro patches change the subscription status reported to the local Blitz client.
Back up your data before patching.

## Backup and rollback

Before patching, `blitz-cli` restores the live `app.asar` from a pristine
`app.asar.orig` (created from the original unpatched build the first time) and
then snapshots `app.asar` and the Blitz native binaries in a
`.blitz-cli-backups` directory next to the Blitz install (for example
`%LOCALAPPDATA%\Programs\.blitz-cli-backups`). Each snapshot is recorded with
SHA-256 checksums in a manifest, so a backup can never silently become an
already-patched build.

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

This verifies the snapshot integrity, restores the backed-up files, and
restores Blitz to its pre-patch state.

## Security

- Downloads are verified against SHA-256 checksums when available.
- No unsigned remote code execution (`curl | bash` installs only the package,
  then runs it — no remote script is executed with shell privileges).
- Patches are text-level transformations validated against a schema before
  application.
- Code signatures on macOS are re-applied (ad-hoc) after ASAR repacking.

## Development

```bash
# Clone and create a virtual environment
git clone https://github.com/achrafguemati/blitz-unlock.git
cd blitz-unlock
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# Install in editable mode with dev dependencies
pip install -e ".[dev]"

# Run lint and tests
ruff check src tests
black --check src tests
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
