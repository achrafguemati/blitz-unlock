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
            /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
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
        brew install node
    elif command -v apt-get &>/dev/null; then
        sudo apt-get update -qq && sudo apt-get install -y nodejs npm
    elif command -v dnf &>/dev/null; then
        sudo dnf install -y nodejs npm
    else
        fail "Could not install Node.js automatically. Install from https://nodejs.org."
    fi
fi

# ── Clone or update the repository ────────────────────────────────────────────
step "Fetching blitz-unlock source"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

git clone --depth 1 "$REPO" "$TMP/blitz-unlock" 2>/dev/null || {
    fail "Failed to clone $REPO. Check the repository URL and your network."
}

# ── Install blitz-unlock as a Python package ─────────────────────────────────────
step "Installing blitz-unlock Python package"
"$PYTHON_CMD" -m pip install --upgrade pip >/dev/null 2>&1 || true
"$PYTHON_CMD" -m pip install --user "$TMP/blitz-unlock"

# Ensure user scripts dir is on PATH for the blitz console script.
USER_BIN="$HOME/.local/bin"
case ":$PATH:" in
    *":$USER_BIN:"*) ;;
    *) export PATH="$USER_BIN:$PATH" ;;
esac

ok "blitz-unlock installed"

# ── Run ───────────────────────────────────────────────────────────────────────
step "Patching Blitz"
blitz

echo ""
echo "  blitz              Re-download, install, and patch Blitz"
echo "  blitz patch        Patch an existing Blitz installation"
echo "  blitz patch <file> Patch using a local Blitz installer"
echo "  blitz status       Show installation and version status"
echo "  blitz rollback     Roll back to the last backup snapshot"
echo ""
