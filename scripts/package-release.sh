#!/bin/bash
set -euo pipefail
umask 022
repository=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
version=$(sed -n 's/^VERR="\([0-9][0-9.]*\)"$/\1/p' "$repository/src/bb")
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo 'Invalid script version.' >&2; exit 2; }
tag=${1:-$version}
[[ ${tag#v} == "$version" ]] || { echo 'Release tag must match the script version.' >&2; exit 2; }
output=${2:-$repository/dist}
architecture=${3:-${BASHBACKUP_ARCH:-amd64}}
bundle=${4:-${BASHBACKUP_BUNDLE:-}}
[[ $architecture == amd64 || $architecture == arm64 ]] || { echo 'Unsupported bundle architecture.' >&2; exit 2; }
[[ -n $bundle && -d $bundle && $(< "$bundle/ARCHITECTURE") == "$architecture" ]] || {
    echo 'Supply the prepared bundle for this architecture.' >&2; exit 2;
}
(cd -- "$bundle" && sha256sum --check --status TOOLS.sha256) || { echo 'Prepared tools failed verification.' >&2; exit 2; }
for tool in yq jq 7zz rclone xz; do
    [[ -f $bundle/bin/$tool && ! -L $bundle/bin/$tool ]] || { echo 'Invalid prepared executable.' >&2; exit 2; }
done
[[ -z $(find "$bundle/licenses" -type l -print -quit) ]] || { echo 'Symlinked notices are not accepted.' >&2; exit 2; }
mkdir -p -- "$output"
output=$(cd -- "$output" && pwd)
work=$(mktemp -d -- "$output/.package.XXXXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
package=bashbackup-$version-linux-$architecture
mkdir -p -- "$work/$package/schema" "$work/$package/examples" "$work/$package/scripts" "$work/$package/bin"
chmod 0700 "$work/$package/examples"
# Only reviewed source files and the prepared, verified tools/notices are copied.
files=(README.md LICENSE CHANGELOG.md install.sh schema/job.schema.json
       examples/files.yaml examples/database.yaml examples/rclone.yaml examples/dropbox.yaml examples/ftp.yaml scripts/install-tools.sh)
for file in src/bb "${files[@]}"; do
    [[ -f $repository/$file && ! -L $repository/$file ]] || { echo 'Required package input is missing or a symlink.' >&2; exit 2; }
done
install -m 0755 "$repository/src/bb" "$work/$package/bb"
for file in "${files[@]}"; do
    mode=0644
    [[ $file != examples/* ]] || mode=0600
    [[ $file != scripts/* && $file != install.sh ]] || mode=0755
    install -m "$mode" "$repository/$file" "$work/$package/$file"
done
for tool in yq jq 7zz rclone xz; do install -m 0755 "$bundle/bin/$tool" "$work/$package/bin/$tool"; done
cp -R "$bundle/licenses" "$work/$package/licenses"
install -m 0644 "$bundle/ARCHITECTURE" "$bundle/DEPENDENCIES.md" "$work/$package/"
bash -n "$work/$package/bb"
[[ $("$work/$package/bb" --version) == "BashBackup $version" ]] || { echo 'Packaged version check failed.' >&2; exit 2; }
(cd -- "$work/$package" && find . -type f ! -name SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS)
epoch=${SOURCE_DATE_EPOCH:-0}
[[ $epoch =~ ^[0-9]+$ ]] || { echo 'SOURCE_DATE_EPOCH must be a nonnegative integer.' >&2; exit 2; }
tar --sort=name --mtime="@$epoch" --owner=0 --group=0 --numeric-owner \
    --create --file - --directory "$work" "$package" | gzip -n -1 > "$work/$package.tar.gz"
(cd -- "$work" && sha256sum "$package.tar.gz" > "$package.tar.gz.sha256")
install -m 0644 "$work/$package.tar.gz" "$work/$package.tar.gz.sha256" "$output/"
printf 'Prepared offline %s and checksum in %s\n' "$package" "$output"
