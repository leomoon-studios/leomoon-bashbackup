#!/bin/bash
# Offline installer: copy checksum-verified bundled tools, never download them.
set -euo pipefail
[[ $# -le 1 && ${1:-/bashbackup} == /* ]] || { echo 'Usage: install-tools.sh [/bashbackup]' >&2; exit 2; }
source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
destination=${1:-/bashbackup}
case $(uname -m) in
    x86_64) architecture=amd64 ;;
    aarch64|arm64) architecture=arm64 ;;
    *) echo 'Unsupported architecture.' >&2; exit 2 ;;
esac
[[ -f $source_root/ARCHITECTURE && ! -L $source_root/ARCHITECTURE && $(< "$source_root/ARCHITECTURE") == "$architecture" ]] || {
    echo 'Bundle architecture does not match this host.' >&2; exit 2;
}
[[ -f $source_root/SHA256SUMS && ! -L $source_root/SHA256SUMS ]] || { echo 'Missing bundle checksums.' >&2; exit 2; }
for tool in yq jq 7zz rclone xz; do
    [[ -f $source_root/bin/$tool && ! -L $source_root/bin/$tool ]] || { echo 'Missing or symlinked bundled tool.' >&2; exit 2; }
done
(cd -- "$source_root" && sha256sum --check --status SHA256SUMS) || { echo 'Bundle checksum verification failed.' >&2; exit 2; }
# Validate everything before modifying an installation; do not execute downloads.
mkdir -p "$destination/bin"
for tool in yq jq 7zz rclone xz; do
    install -m 0755 "$source_root/bin/$tool" "$destination/bin/$tool"
done
printf 'Installed bundled %s tools in %s/bin; no downloads performed.\n' "$architecture" "$destination"
