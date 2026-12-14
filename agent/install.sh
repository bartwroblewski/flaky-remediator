#!/usr/bin/env bash
set -euo pipefail

# Standalone installer for the agent.
# Installs OS dependencies, ensures Node.js 22+ is available, installs npm
# dependencies, and builds the TypeScript source. Works with or without Docker.

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

as_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    echo "Need root privileges to run: $*" >&2
    return 1
  fi
}

install_os_deps() {
  if command -v apt-get >/dev/null 2>&1; then
    as_root env DEBIAN_FRONTEND=noninteractive apt-get update
    as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      bash \
      git \
      curl \
      ca-certificates \
      tar \
      xz-utils
    if [ "$(id -u)" -eq 0 ]; then
      rm -rf /var/lib/apt/lists/*
    fi
  elif command -v apk >/dev/null 2>&1; then
    as_root apk add --no-cache bash git curl ca-certificates tar xz
  else
    echo "Warning: no supported package manager found; assuming OS dependencies are already installed." >&2
  fi
}

require_command() {
  local cmd="$1"
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "Missing required command: $cmd" >&2
    exit 1
  fi
}

install_node_if_needed() {
  if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
    local major
    major="$(node -p "process.versions.node.split('.')[0]" 2>/dev/null || echo 0)"
    if [ "$major" -ge 22 ]; then
      echo "Using existing Node.js $(node --version)"
      return
    fi
  fi

  require_command curl
  require_command tar

  local arch node_arch tmp base checksums file expected actual
  arch="$(uname -m)"
  case "$arch" in
    x86_64) node_arch="x64" ;;
    aarch64|arm64) node_arch="arm64" ;;
    *)
      echo "Unsupported architecture for automatic Node.js install: $arch" >&2
      exit 1
      ;;
  esac

  tmp="$(mktemp -d)"
  trap "rm -rf '${tmp}'" RETURN
  base="https://nodejs.org/dist/latest-v22.x"

  echo "Installing Node.js 22 for linux-$node_arch..."
  checksums="$tmp/SHASUMS256.txt"
  curl -fsSL "$base/SHASUMS256.txt" -o "$checksums"
  file="$(awk -v suffix="-linux-$node_arch.tar.xz" '$2 ~ suffix"$" {print $2; exit}' "$checksums")"
  if [ -z "$file" ]; then
    echo "Could not determine Node.js 22 tarball name" >&2
    exit 1
  fi

  curl -fsSL "$base/$file" -o "$tmp/$file"
  expected="$(awk -v f="$file" '$2 == f {print $1}' "$checksums")"
  actual="$(sha256sum "$tmp/$file" | awk '{print $1}')"
  if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then
    echo "Node.js tarball checksum verification failed" >&2
    exit 1
  fi

  as_root tar -xJf "$tmp/$file" -C /usr/local --strip-components=1
  hash -r
  echo "Installed Node.js $(node --version)"
}

install_os_deps

require_command bash
require_command git
require_command curl

install_node_if_needed
require_command node
require_command npm

npm ci
npm run build

echo "Agent dependencies installed and build completed."
