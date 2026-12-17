#!/usr/bin/env bash
#
# Stage the Lima build the macOS app bundles: download the release pinned in
# runner/lima/lima.lock, verify it, and place exactly what the app needs in
# runner/vendor/lima:
#
#   bin/limactl
#   share/lima/lima-guestagent.Linux-<aarch64|x86_64>.gz
#
# Usage:
#   runner/scripts/stage-lima.sh <mac-arm64|mac-x64>
#
# electron-builder copies runner/vendor/lima to Contents/Resources/lima
# (build-apps.sh stages it before packaging each macOS platform); the dev app
# runs runner/vendor/lima/bin/limactl directly. Downloads are cached in
# runner/vendor/downloads and checked against the lock on every use. The
# staged limactl must keep Lima's ad-hoc signature with the
# com.apple.security.virtualization entitlement, without which it cannot start
# a VM.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RUNNER_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
LOCK_FILE="${RUNNER_DIR}/lima/lima.lock"
VENDOR_DIR="${RUNNER_DIR}/vendor"
STAGE_DIR="${VENDOR_DIR}/lima"
CACHE_DIR="${VENDOR_DIR}/downloads"

die() { printf '%s\n' "$*" >&2; exit 1; }

[ "$#" -eq 1 ] || die "Usage: $0 <mac-arm64|mac-x64>"
case "$1" in
  mac-arm64) lima_arch=arm64 guest_arch=aarch64 ;;
  mac-x64) lima_arch=x86_64 guest_arch=x86_64 ;;
  *) die "Unknown macOS platform: $1 (expected mac-arm64 or mac-x64)" ;;
esac
[ "$(uname -s)" = "Darwin" ] || die "Lima is staged on macOS only (codesign checks the bundled limactl)"
command -v curl >/dev/null 2>&1 || die "Required command not found: curl"
command -v codesign >/dev/null 2>&1 || die "Required command not found: codesign"

lock_value() {
  local value
  value="$(awk -F= -v key="$1" '$1 == key { print $2; exit }' "${LOCK_FILE}" | tr -d '[:space:]')"
  [ -n "${value}" ] || die "No ${1} in ${LOCK_FILE}"
  printf '%s\n' "${value}"
}

version="$(lock_value version)"
archive="lima-${version}-Darwin-${lima_arch}.tar.gz"
expected="$(lock_value "${archive}")"
url="https://github.com/lima-vm/lima/releases/download/v${version}/${archive}"
guestagent="share/lima/lima-guestagent.Linux-${guest_arch}.gz"
cached="${CACHE_DIR}/${archive}"

mkdir -p "${CACHE_DIR}"
if [ ! -f "${cached}" ] || [ "$(shasum -a 256 "${cached}" | awk '{print $1}')" != "${expected}" ]; then
  printf 'Downloading %s\n' "${url}"
  curl -fL --retry 3 -o "${cached}.part" "${url}"
  actual="$(shasum -a 256 "${cached}.part" | awk '{print $1}')"
  if [ "${actual}" != "${expected}" ]; then
    rm -f "${cached}.part"
    die "Checksum mismatch for ${archive}: expected ${expected}, got ${actual}"
  fi
  mv -f "${cached}.part" "${cached}"
fi

tmp="$(mktemp -d "${VENDOR_DIR}/.lima.XXXXXX")"
trap 'rm -rf "${tmp}"' EXIT
# The release archives every member under "./".
tar -xzf "${cached}" -C "${tmp}" ./bin/limactl "./${guestagent}"

limactl="${tmp}/bin/limactl"
lipo "${limactl}" -verify_arch "${lima_arch}" ||
  die "${archive}: bin/limactl is not a ${lima_arch} binary"
codesign -d --entitlements - --xml "${limactl}" 2>/dev/null |
  awk '/<key>com.apple.security.virtualization<\/key>/ { getline; if ($0 ~ /<true\/>/) found=1 } END { exit !found }' ||
  die "${archive}: bin/limactl lacks the com.apple.security.virtualization entitlement"

rm -rf "${STAGE_DIR}"
mv "${tmp}" "${STAGE_DIR}"
trap - EXIT
printf 'Staged Lima %s (%s) in %s\n' "${version}" "${lima_arch}" "${STAGE_DIR}"
