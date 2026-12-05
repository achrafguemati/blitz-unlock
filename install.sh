#!/usr/bin/env bash
# Blitz CLI Installer — macOS & Linux
# Run with: curl -fsSL https://raw.githubusercontent.com/achrafguemati/blitz-unlock/main/install.sh | bash
#
# Installs blitz-unlock as a Python package and runs it against your Blitz install.
set -euo pipefail

INSTALL_DIR="$HOME/.blitz-unlock"
REPO="${BLITZ_CLI_REPO:-https://github.com/achrafguemati/blitz-unlock.git}"

step() { echo; echo ">> $*"; }
ok()   { echo "   $*"; }
warn() { echo "   $*"; }
fail() { echo "   ERROR: $*" >&2; exit 1; }

OS="$(uname -s)"

# ── Python ────────────────────────────────────────────────────────────────────
step "Checking Python"
if command -v python3 &>/dev/null; then
    ok "Python found: $(python3 --version)"
else
    warn "Python not found — installing ..."
    if [[ "$OS" == "Darwin" ]]; then
        command -v brew &>/dev/null || \
            fail "Install Python 3 from https://www.python.org/downloads/ (or install Homebrew, then rerun)."
        brew install python@3
    elif command -v apt-get &>/dev/null; then
        sudo apt-get update -qq && sudo apt-get install -y python3 python3-pip python3-venv
    elif command -v dnf &>/dev/null; then
        sudo dnf install -y python3 python3-pip
    else
        fail "Could not install Python automatically. Install from https://python.org."
    fi
fi

PYTHON_CMD="python3"

# ── Node.js ───────────────────────────────────────────────────────────────────
step "Checking Node.js"
if command -v node &>/dev/null; then
    ok "Node.js found: $(node --version)"
else
    warn "Node.js not found — installing ..."
    if [[ "$OS" == "Darwin" ]]; then
        command -v brew &>/dev/null || \
            fail "Install Node.js from https://nodejs.org/ (or install Homebrew, then rerun)."
        brew install node
    elif command -v apt-get &>/dev/null; then
        sudo apt-get update -qq && sudo apt-get install -y nodejs npm
    elif command -v dnf &>/dev/null; then
        sudo dnf install -y nodejs npm
    else
        fail "Could not install Node.js automatically. Install from https://nodejs.org."
    fi
fi

if ! command -v curl &>/dev/null && ! command -v wget &>/dev/null; then
    warn "Neither curl nor wget was found; the source install will be used."
fi

# ── Install blitz-unlock as a Python package ─────────────────────────────────
step "Installing blitz-unlock Python package"
"$PYTHON_CMD" -m pip install --upgrade pip >/dev/null 2>&1 || true

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

RELEASE_BASE="${BLITZ_CLI_RELEASE_BASE:-https://github.com/achrafguemati/blitz-unlock/releases/latest/download}"

download() {
    local url="$1" dest="$2"
    if command -v curl &>/dev/null; then
        curl -fsSL --retry 3 --connect-timeout 20 --max-time 600 "$url" -o "$dest"
    elif command -v wget &>/dev/null; then
        wget -q --tries=3 --timeout=30 -O "$dest" "$url"
    else
        return 1
    fi
}

verify_release_zip() {
    local archive="$1" sums="$2"
    "$PYTHON_CMD" - "$archive" "$sums" <<'PY'
import hashlib
import sys
from pathlib import Path

archive, sums = Path(sys.argv[1]), Path(sys.argv[2])
expected = None
for line in sums.read_text(encoding="utf-8").splitlines():
    parts = line.split()
    if len(parts) == 2 and parts[1].lstrip("*") == "blitz-unlock-wheel.zip":
        expected = parts[0].lower()
        break
if expected is None:
    sys.exit("SHA256SUMS.txt does not list blitz-unlock-wheel.zip")
actual = hashlib.sha256(archive.read_bytes()).hexdigest()
if actual != expected:
    sys.exit(f"checksum mismatch: expected {expected}, got {actual}")
PY
}

extract_zip() {
    local archive="$1" dest="$2"
    if command -v unzip &>/dev/null; then
        unzip -q "$archive" -d "$dest"
    else
        "$PYTHON_CMD" - "$archive" "$dest" <<'PY'
import sys
import zipfile

zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])
PY
    fi
}

install_from_source() {
    command -v git &>/dev/null || \
        fail "git is required to install from source. Install git and rerun."
    step "Fetching blitz-unlock source"
    rm -rf "$TMP/blitz-unlock"
    git clone --depth 1 "$REPO" "$TMP/blitz-unlock" 2>/dev/null || \
        fail "Failed to clone $REPO. Check the repository URL and your network."
    "$PYTHON_CMD" -m pip install --user --upgrade "$TMP/blitz-unlock"
}

WHEEL=""
step "Downloading the latest release"
if download "$RELEASE_BASE/blitz-unlock-wheel.zip" "$TMP/release.zip"; then
    if download "$RELEASE_BASE/SHA256SUMS.txt" "$TMP/SHA256SUMS.txt"; then
        verify_release_zip "$TMP/release.zip" "$TMP/SHA256SUMS.txt" || \
            fail "The downloaded release failed SHA-256 verification. Nothing was installed."
        mkdir -p "$TMP/release"
        extract_zip "$TMP/release.zip" "$TMP/release" || \
            fail "Could not unpack the release bundle."
        shopt -s nullglob
        wheels=("$TMP/release"/*.whl)
        shopt -u nullglob
        [[ ${#wheels[@]} -gt 0 ]] || fail "The release bundle did not contain a wheel."
        WHEEL="${wheels[0]}"
        ok "SHA-256 verified for blitz-unlock-wheel.zip"
    else
        warn "Release checksums are unavailable; installing from source."
    fi
else
    warn "Release bundle is unavailable; installing from source."
fi

if [[ -n "$WHEEL" ]]; then
    "$PYTHON_CMD" -m pip install --user --upgrade "$WHEEL"
else
    install_from_source
fi

# Ensure the user scripts directory is on PATH for the blitz command.
USER_BIN="$HOME/.local/bin"
case ":$PATH:" in
    *":$USER_BIN:"*) ;;
    *) export PATH="$USER_BIN:$PATH" ;;
esac
for scripts_dir in "$HOME"/Library/Python/*/bin; do
    [[ -d "$scripts_dir" ]] || continue
    case ":$PATH:" in
        *":$scripts_dir:"*) ;;
        *) export PATH="$scripts_dir:$PATH" ;;
    esac
done

ok "blitz-unlock installed"

# ── Run ───────────────────────────────────────────────────────────────────────
step "Updating Blitz"
if ! "$PYTHON_CMD" -m blitz_cli; then
    fail "The Blitz update did not complete. Run '$PYTHON_CMD -m blitz_cli doctor' for diagnostics."
fi

echo ""
echo "  blitz              Re-download, install, and patch Blitz"
echo "  blitz patch        Patch an existing Blitz installation"
echo "  blitz patch <file> Patch using a local Blitz installer"
echo "  blitz status       Show installation and version status"
echo "  blitz rollback     Roll back to the last backup snapshot"
echo ""
