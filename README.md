# blitz-unlock

Professional customization and feature unlock tool for the Blitz desktop client.

`blitz-cli` applies UI customization and user-preference patches to the
[Blitz](https://blitz.gg) desktop application (Electron). It hides ad slots,
blocks ad/tracking domains, suppresses unwanted auto-updates and OTA-triggered
reloads, and provides backup/rollback for your Blitz installation.

**What blitz-cli does NOT do:** it does not bypass authentication, licensing,
or security controls. It does not spoof paid subscriptions, modify auth
responses, stub security checks, or forge integrity hashes. Patches are
limited to legitimate UI customization and user preferences.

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

Create `~/.config/blitz-cli/config.yaml` (or `.toml`):

```yaml
# Patch control
enabled_patches:
  - remove-ad-slots
  - cdp-ad-block
disabled_patches:
  - disable-autoupdate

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

Patches are version-gated to known-compatible builds. The current supported
versions are: `1.4.2`, `1.4.3`.

Run `blitz status` to check your installed version. By default, unsupported
versions produce a warning and patching continues; use `--strict-versions` to
abort on unsupported builds, or `--force` if you know the patches apply.

## Patches

| Patch | Description |
|-------|-------------|
| `remove-ad-slots` | Hides ad slot elements and restores full content width after page load. |
| `cdp-ad-block` | Blocks ad/tracking domains at the network level via Chrome DevTools Protocol. |
| `disable-autoupdate` | Disables the automatic updater (user preference). |
| `ota-suppress` | Suppresses OTA-triggered web app reloads and version notifications. |
| `pro-subscriber` | Injects `PRO_SUBSCRIBER` role into `fetchUser()` GraphQL response so Blitz sees the user as premium. |
| `cdp-pro-subscriber` | CDP-based `PRO_SUBSCRIBER` injection into `auth.blitz.gg/graphql` responses (alternative delivery method). |

Pro patches modify the subscription status reported to the Blitz client. Back
up your data before patching.

## Backup and rollback

Before patching, `blitz-cli` creates a timestamped snapshot of `app.asar` and
the Blitz native binaries under `~/.blitz-cli-backups` (or next to the Blitz
install on each platform). Each snapshot is recorded with SHA-256 checksums in
a manifest.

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
