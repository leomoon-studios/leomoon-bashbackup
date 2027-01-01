#!/bin/bash
# Build-time only: collect notices for the exact modules embedded in Go binaries.
set -euo pipefail
[[ $# == 2 ]] || { echo 'Usage: collect-go-notices.sh BIN_DIRECTORY LICENSE_DIRECTORY' >&2; exit 2; }
binaries=$1
output=$2
mkdir -p "$output/go-modules"
work=$(mktemp -d)
cleanup() {
    local status=$?
    trap - EXIT
    # Go makes downloaded module directories read-only. Only repair our own
    # workspace; a caller-supplied GOMODCACHE outside it must remain untouched.
    if ! find -P "$work" -type d -exec chmod u+rwx -- {} + || ! rm -rf -- "$work"; then
        echo 'Cannot remove private notices workspace.' >&2
        exit 1
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
export GOMODCACHE=${GOMODCACHE:-$work/modules}
for binary in yq rclone; do
    go version -m "$binaries/$binary" > "$output/$binary-build-info.txt"
    if grep -q '=>' "$output/$binary-build-info.txt"; then
        echo 'Module replacements require an updated notices collector.' >&2; exit 2
    fi
    awk '$1 == "mod" || $1 == "dep" {print $2 "\t" $3 "\t" $4}' "$output/$binary-build-info.txt"
done | LC_ALL=C sort -u > "$work/modules.tsv"
# Sequential downloads keep failures explicit and preserve embedded module sums.
while IFS=$'\t' read -r module version checksum; do
    [[ $version == v* ]] || { echo 'Unversioned bundled module.' >&2; exit 2; }
    go mod download -json "$module@$version" > "$work/module.json"
    directory=$(jq -er '.Dir' "$work/module.json")
    if [[ -n $checksum ]]; then [[ $(jq -r '.Sum' "$work/module.json") == "$checksum" ]]; fi
    destination=$output/go-modules/$module@$version
    mkdir -p "$destination"
    # Preserve complete upstream license/notice files, including nested packages.
    find "$directory" -type f \( -iname '*license*' -o -iname '*copying*' -o -iname '*notice*' -o -iname '*patents*' -o -iname '*authors*' \) -print0 > "$work/files"
    [[ -s $work/files ]] || { printf 'No redistribution notices found for %s\n' "$module" >&2; exit 2; }
    while IFS= read -r -d '' file; do
        relative=${file#"$directory"/}
        mkdir -p "$destination/$(dirname "$relative")"
        cp "$file" "$destination/$relative"
    done < "$work/files"
done < "$work/modules.tsv"
cp "$work/modules.tsv" "$output/GO-MODULES.tsv"
# Go's standard-library/runtime license accompanies both Go executables.
cp "$(go env GOROOT)/LICENSE" "$output/Go-LICENSE"
# Strip the absolute artifact location; remaining lines are embedded build data.
sed -i '1d' "$output/yq-build-info.txt" "$output/rclone-build-info.txt"
