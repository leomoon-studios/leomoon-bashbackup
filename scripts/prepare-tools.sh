#!/bin/bash
# Build-time only: download a target architecture's pinned tools and notices.
set -euo pipefail
[[ $# == 2 && $2 == /* ]] || { echo 'Usage: prepare-tools.sh amd64|arm64 /absolute/bundle-directory' >&2; exit 2; }
architecture=$1
root=$2
destination=$root/bin
[[ ! -e $root ]] || { echo 'Bundle output must not already exist.' >&2; exit 2; }
case $architecture in
    amd64)
        yq_arch=amd64; zip_arch=x64
        xz_arch=x86_64
        xz_sha=7d8049d837c82e5268deee457c5d13d433f5d6a61296a92f028fb63f7bb6f385
        yq_sha=6e92be74575f4a03255b0aff9f7fcba37071a26c955387d4f62ca21ed4e190e9
        zip_sha=2b539cf067b2ad48e1baa5093dbaa8818b73542d1222a0ffde9dc5f2922ea62e
        jq_sha=b1c22172dd303f3be49e935aa56aa48a8b7a46e0bc838b4997d3bb451495870f
        rclone_sha=76e009a1d5d9325eeec3f9e0f6140c48f7b06a8cc66cec4d8ce8f1024ffa6c31
        ;;
    arm64)
        yq_arch=arm64; zip_arch=arm64
        xz_arch=arm64
        xz_sha=fa82f646a1ffb163316305d3e302bc05191e01c0ae9bdfc60c48268f0de8011a
        yq_sha=69d0349df0e6b6bcedc7261d4672c09169505fbbbce277e4a20dcec8ee7580e9
        zip_sha=edcc408aacce77da5223728f2eceb5e9f6dc713b8a9df934ad21e2a7f7560627
        jq_sha=8b85c817833814ddca00a144c33705546355afccf0cf39b188f3cdb48b852309
        rclone_sha=3eef4b7ed3f71f9d8c37ab63939caafb35f61441819bb91c53b4ce5c1181c698
        ;;
    *) echo 'Unsupported architecture.' >&2; exit 2 ;;
esac
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
curl --fail --silent --show-error --location --connect-timeout 30 --max-time 180 \
    "https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_$yq_arch" -o "$work/yq"
curl --fail --silent --show-error --location --connect-timeout 30 --max-time 180 \
    "https://github.com/ip7z/7zip/releases/download/26.06/7z2606-linux-$zip_arch.tar.xz" -o "$work/7zip.tar.xz"
curl --fail --silent --show-error --location --connect-timeout 30 --max-time 180 \
    "https://github.com/jqlang/jq/releases/download/jq-1.8.2/jq-linux-$yq_arch" -o "$work/jq"
curl --fail --silent --show-error --location --connect-timeout 30 --max-time 180 \
    "https://github.com/rclone/rclone/releases/download/v1.76.1/rclone-v1.76.1-linux-$yq_arch.zip" -o "$work/rclone.zip"
# Third-party static build, pinned separately from upstream XZ source releases.
# Its gzip container avoids requiring xz to unpack xz itself.
curl --fail --silent --show-error --location --connect-timeout 30 --max-time 180 \
    "https://github.com/therootcompany/xz-static/releases/download/v5.8.4/xz-5.8.4-linux-$xz_arch.tar.gz" -o "$work/xz.tar.gz"
printf '%s  %s\n%s  %s\n%s  %s\n%s  %s\n%s  %s\n' "$yq_sha" "$work/yq" "$zip_sha" "$work/7zip.tar.xz" \
    "$jq_sha" "$work/jq" "$rclone_sha" "$work/rclone.zip" "$xz_sha" "$work/xz.tar.gz" | sha256sum --check --status
mkdir -- "$work/xz"
tar --warning=no-unknown-keyword --extract --gzip --file "$work/xz.tar.gz" --directory "$work/xz" \
    "xz-5.8.4-linux-$xz_arch/xz"
xz_binary=$work/xz/xz-5.8.4-linux-$xz_arch/xz
mkdir -- "$work/7zip"
# Cross-architecture preparation uses build-host extractors, never target tools.
tar --extract --xz --file "$work/7zip.tar.xz" --directory "$work/7zip"
mkdir -- "$work/rclone"
unzip -q "$work/rclone.zip" -d "$work/rclone"
mkdir -p -- "$destination" "$root/licenses/7zip" "$root/licenses/rclone"
install -m 0755 "$work/yq" "$destination/yq"
install -m 0755 "$work/7zip/7zz" "$destination/7zz"
install -m 0755 "$work/jq" "$destination/jq"
install -m 0755 "$work/rclone/rclone-v1.76.1-linux-$yq_arch/rclone" "$destination/rclone"
install -m 0755 "$xz_binary" "$destination/xz"
cp -R "$work/7zip/License.txt" "$work/7zip/readme.txt" "$root/licenses/7zip/"
cp "$work/rclone/rclone-v1.76.1-linux-$yq_arch/README.txt" "$root/licenses/rclone/"
download_notice() {
    local url=$1 checksum=$2 output=$3
    curl --fail --silent --show-error --location --connect-timeout 30 --max-time 180 "$url" -o "$output"
    printf '%s  %s\n' "$checksum" "$output" | sha256sum --check --status
}
download_notice https://raw.githubusercontent.com/jqlang/jq/jq-1.8.2/COPYING \
    ad2b4a266b2268939c1446979759706077421cf906a203aa188c6f396e8cfd74 "$root/licenses/jq-COPYING"
download_notice https://raw.githubusercontent.com/therootcompany/xz-static/v5.8.4/COPYING \
    616a3ad264ce29b8f1cb97e53037b139d406899ca8d1f799651e17bfa09830b8 "$root/licenses/xz-COPYING"
download_notice https://raw.githubusercontent.com/therootcompany/xz-static/v5.8.4/COPYING.0BSD \
    0b01625d853911cd0e2e088dcfb743261034a091bb379246cb25a14cc4c74bf1 "$root/licenses/xz-0BSD"
mkdir -p "$root/licenses/sources"
download_notice https://github.com/ip7z/7zip/releases/download/26.06/7z2606-src.tar.xz \
    a4e374c8f864f51df48c2cfd0e1413ec3b2ea030deae852d6a655402ebb61ac4 "$root/licenses/sources/7z2606-src.tar.xz"
download_notice https://github.com/therootcompany/xz-static/releases/download/v5.8.4/xz-5.8.4-source.tar.xz \
    68dabd2d789a3d9358087002cdda7f1d5edf7afe755d2b9176c4f930e2381329 "$root/licenses/sources/xz-5.8.4-source.tar.xz"
"$(dirname -- "${BASH_SOURCE[0]}")/collect-go-notices.sh" "$destination" "$root/licenses"
printf '%s\n' "$architecture" > "$root/ARCHITECTURE"
cat > "$root/DEPENDENCIES.md" <<'NOTICES'
# Bundled tools

All target binaries are downloaded at release-preparation time and checked against fixed SHA-256 values in scripts/prepare-tools.sh. Installation is offline. The licenses directory includes direct and embedded Go-module redistribution notices, module versions/checksums and build information.

| Tool | Version | Distribution |
| --- | --- | --- |
| yq | 4.55.1 | https://github.com/mikefarah/yq/releases/tag/v4.55.1 |
| jq | 1.8.2 | https://github.com/jqlang/jq/releases/tag/jq-1.8.2 |
| 7-Zip | 26.06 | https://github.com/ip7z/7zip/releases/tag/26.06 |
| rclone | 1.76.1 | https://github.com/rclone/rclone/releases/tag/v1.76.1 |
| xz | 5.8.4 | Third-party static build: https://github.com/therootcompany/xz-static/releases/tag/v5.8.4 |

Matching upstream source archives for 7-Zip and the xz-static distribution are included in licenses/sources. Preserve this document, sources and notices when redistributing the binaries.
NOTICES
(cd "$root" && find bin licenses -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum; sha256sum ARCHITECTURE DEPENDENCIES.md) > "$root/TOOLS.sha256"
printf 'Prepared pinned %s bundle in %s\n' "$architecture" "$root"
