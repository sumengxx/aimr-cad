#!/usr/bin/env bash
# One-line auto-downloader & cross-agent installer for AIMR Mechanical CAD Plugin (aimr-cad).
#
# Quick start:
#   curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target dsh
#   curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target dsh --pip-index-url https://pypi.tuna.tsinghua.edu.cn/simple
#   curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target codex
#   curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target claude --workspace-dir "$PWD"
#   curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --upgrade

set -euo pipefail

REPO_SLUG="sumengxx/aimr-cad"
REPO_URL="https://github.com/${REPO_SLUG}.git"

TARGET="${AIMR_TARGET:-antigravity}"
PROFILE="${AIMR_PROFILE:-full}"
INSTALL_DIR="${AIMR_INSTALL_DIR:-$HOME/.aimr-cad}"
WORKSPACE_DIR="${AIMR_WORKSPACE_DIR:-}"
DSH_PROFILE="${AIMR_DSH_PROFILE:-auto}"
PIP_INDEX_URL="${AIMR_PIP_INDEX_URL:-}"
REF="${AIMR_REF:-main}"
UPGRADE="${AIMR_UPGRADE:-0}"
SKIP_SMOKE="${AIMR_SKIP_SMOKE:-0}"

usage() {
  cat <<'EOF'
AIMR Mechanical CAD Agent Plugin (aimr-cad) Auto-Installer

Usage:
  install.sh [options]

Options:
  --target <antigravity|dsh|codex|claude|cursor|print>  Target AI client (default: antigravity)
  --profile <full|open|solidworks>                      MCP tool profile (default: full)
  --install-dir <path>                                  Local plugin checkout directory (default: ~/.aimr-cad)
  --workspace-dir <path>                                Optional authorized CAD project workspace directory
  --dsh-profile <auto|global|desktop|web>               DeepSeek Harness profile target (default: auto)
  --pip-index-url <url>                                 Optional custom PyPI mirror URL (e.g. Tsinghua Tuna)
  --ref <branch|tag>                                    Git branch or release tag (default: main)
  --upgrade                                             Upgrade existing checkout & preserve workspace_dir
  --skip-smoke                                          Skip live MCP stdio smoke verification
  -h, --help                                            Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target)        TARGET="$2"; shift 2 ;;
    --profile)       PROFILE="$2"; shift 2 ;;
    --install-dir)   INSTALL_DIR="$2"; shift 2 ;;
    --workspace-dir) WORKSPACE_DIR="$2"; shift 2 ;;
    --dsh-profile)   DSH_PROFILE="$2"; shift 2 ;;
    --pip-index-url) PIP_INDEX_URL="$2"; shift 2 ;;
    --ref)           REF="$2"; shift 2 ;;
    --upgrade)       UPGRADE="1"; shift ;;
    --skip-smoke)    SKIP_SMOKE="1"; shift ;;
    -h|--help)       usage; exit 0 ;;
    *)               echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

case "$TARGET" in
  antigravity|dsh|codex|claude|cursor|print) ;;
  *) echo "Invalid --target: $TARGET (choose antigravity, dsh, codex, claude, cursor, or print)" >&2; exit 1 ;;
esac

case "$PROFILE" in
  full|open|solidworks) ;;
  *) echo "Invalid --profile: $PROFILE (choose full, open, or solidworks)" >&2; exit 1 ;;
esac

case "$DSH_PROFILE" in
  auto|global|desktop|web) ;;
  *) echo "Invalid --dsh-profile: $DSH_PROFILE (choose auto, global, desktop, or web)" >&2; exit 1 ;;
esac

step() {
  printf '\n==> %s\n' "$1"
}

find_python() {
  local cand
  for cand in python3.13 python3.12 python3.11 python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
        command -v "$cand"
        return 0
      fi
    fi
  done
  return 1
}

MODE_LABEL="INSTALL"
if [[ "$UPGRADE" == "1" ]]; then
  MODE_LABEL="UPGRADE"
fi
echo "============================================================"
echo "  AIMR Mechanical CAD Agent Plugin (aimr-cad) Auto-Installer"
echo "  Mode: ${MODE_LABEL} | Target: ${TARGET} | Profile: ${PROFILE} | Ref: ${REF}"
echo "============================================================"

step "1/5 Locating Python 3.11+"
PYTHON_BIN="$(find_python || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  echo "ERROR: Python 3.11+ is required but was not found on PATH." >&2
  echo "Install Python 3.11+ (e.g. 'brew install python@3.13' or 'sudo apt install python3 python3-venv') and re-run." >&2
  exit 1
fi
echo "Found Python: $("$PYTHON_BIN" --version) ($PYTHON_BIN)"

step "2/5 Downloading ${REPO_SLUG} (${REF}) -> ${INSTALL_DIR}"
if command -v git >/dev/null 2>&1; then
  if [[ -d "${INSTALL_DIR}/.git" ]]; then
    echo "Updating existing git clone..."
    if git -C "$INSTALL_DIR" fetch --depth 1 origin "$REF" && \
       git -C "$INSTALL_DIR" checkout -q "$REF" && \
       git -C "$INSTALL_DIR" pull --ff-only origin "$REF"; then
      true
    else
      echo "WARN: git fast-forward skipped (local changes or offline). Continuing with existing checkout." >&2
    fi
  else
    if [[ -e "$INSTALL_DIR" && ! -f "${INSTALL_DIR}/tools/install_agent_plugin.py" ]]; then
      if [[ -n "$(ls -A "$INSTALL_DIR" 2>/dev/null || true)" ]]; then
        echo "ERROR: Install dir '${INSTALL_DIR}' exists and is not an aimr-cad checkout. Pass --install-dir." >&2
        exit 1
      fi
    fi
    if [[ ! -f "${INSTALL_DIR}/tools/install_agent_plugin.py" ]]; then
      mkdir -p "$(dirname "$INSTALL_DIR")"
      git clone --depth 1 --branch "$REF" "$REPO_URL" "$INSTALL_DIR"
    fi
  fi
else
  echo "git not found; downloading GitHub tarball..."
  TAR_URL="https://github.com/${REPO_SLUG}/archive/refs/heads/${REF}.tar.gz"
  if [[ "$REF" == plugin-v* || "$REF" =~ ^v[0-9] ]]; then
    TAR_URL="https://github.com/${REPO_SLUG}/archive/refs/tags/${REF}.tar.gz"
  fi
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT
  curl -fsSL "$TAR_URL" -o "${TMP_DIR}/aimr-cad.tar.gz"
  tar -xzf "${TMP_DIR}/aimr-cad.tar.gz" -C "$TMP_DIR"
  INNER_DIR="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  if [[ -z "$INNER_DIR" ]]; then
    echo "ERROR: Downloaded archive was empty." >&2
    exit 1
  fi
  mkdir -p "$INSTALL_DIR"
  cp -R "${INNER_DIR}/." "$INSTALL_DIR/"
fi

step "3/5 Setting up isolated virtual environment (.venv) & dependencies"
VENV_DIR="${INSTALL_DIR}/.venv"
VENV_PY="${VENV_DIR}/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi
PIP_FLAGS=(--disable-pip-version-check)
if [[ -n "$PIP_INDEX_URL" ]]; then
  echo "Using custom PyPI index: ${PIP_INDEX_URL}"
  PIP_FLAGS+=(-i "$PIP_INDEX_URL")
fi
"$VENV_PY" -m pip install --upgrade pip "${PIP_FLAGS[@]}"
"$VENV_PY" -m pip install -r "${INSTALL_DIR}/requirements-plugin.txt" "${PIP_FLAGS[@]}"

step "4/5 Running environment doctor & registering plugin for '${TARGET}'"
INSTALLER_PY="${INSTALL_DIR}/tools/install_agent_plugin.py"
"$VENV_PY" -B -X utf8 "$INSTALLER_PY" --check

INSTALL_ARGS=(-B -X utf8 "$INSTALLER_PY" --target "$TARGET" --profile "$PROFILE" --python-exe "$VENV_PY")
if [[ "$UPGRADE" == "1" ]]; then
  INSTALL_ARGS+=(--upgrade)
fi
if [[ "$TARGET" == "codex" ]]; then
  INSTALL_ARGS+=(--write-codex-config)
fi
if [[ "$TARGET" == "dsh" ]]; then
  INSTALL_ARGS+=(--write-dsh-config --dsh-profile "$DSH_PROFILE")
fi
if [[ -n "$WORKSPACE_DIR" ]]; then
  INSTALL_ARGS+=(--workspace-dir "$WORKSPACE_DIR")
fi
"$VENV_PY" "${INSTALL_ARGS[@]}"
INSTALLED_VER="$("$VENV_PY" -B -X utf8 "$INSTALLER_PY" --version 2>/dev/null || echo "aimr-cad")"

if [[ "$SKIP_SMOKE" != "1" ]]; then
  step "5/5 Running live zero-COM MCP stdio smoke check"
  "$VENV_PY" -B -X utf8 "${INSTALL_DIR}/tools/mcp_smoke_client.py" --profile open
else
  step "5/5 Skipping MCP smoke check (--skip-smoke)"
fi

echo ""
echo "============================================================"
echo "  [OK] ${INSTALLED_VER} installed and verified (${MODE_LABEL})!"
echo "  Install Dir : ${INSTALL_DIR}"
echo "  Target Host : ${TARGET} (profile: ${PROFILE})"
if [[ "$TARGET" == "dsh" ]]; then
  echo "  Next Step   : Restart DeepSeek Harness (dsh / dsh-desktop) or run 'dsh --dump-config' to verify."
else
  echo "  Next Step   : Reload or restart ${TARGET} to activate aimr-cad."
fi
echo "============================================================"
