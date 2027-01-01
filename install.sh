#!/bin/bash
set -euo pipefail
umask 077
[[ $# -le 1 && ${1:-/bashbackup} == /* ]] || { echo 'Usage: install.sh [/bashbackup]' >&2; exit 2; }
source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
destination=${1:-/bashbackup}
[[ -f $source_root/bb && ! -L $source_root/bb ]] || { echo 'Missing bundled backup executable.' >&2; exit 2; }
[[ $(cd -- "$destination" 2>/dev/null && pwd -P || true) != "$source_root" ]] || {
    echo 'Extract the release outside the installation directory first.' >&2; exit 2;
}
"$source_root/scripts/install-tools.sh" "$destination"
mkdir -p "$destination/jobs" "$destination/backups" "$destination/licenses"
chmod 0700 "$destination" "$destination/jobs" "$destination/backups"
install -m 0755 "$source_root/bb" "$destination/bb"
cp -R "$source_root/licenses/." "$destination/licenses/"
install -m 0644 "$source_root/DEPENDENCIES.md" "$destination/DEPENDENCIES.md"
printf 'Installed BashBackup in %s. Existing jobs and backups were preserved.\n' "$destination"
