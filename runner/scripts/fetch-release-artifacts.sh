#!/usr/bin/env bash
#
# Install a published release's runner artifacts where the portal serves them.
#
# Usage:
#   runner/scripts/fetch-release-artifacts.sh [options]
#
# Options:
#   --tag TAG      Runner release to install (runner-<version>, or
#                  runner-unsigned-<version> for an unsigned build); default:
#                  the latest runner release (portal releases have no runner
#                  assets).
#   --repo SPEC    Repository to read; default: this checkout's origin.
#   --dir DIR      Artifact root (default: RUNNER_ARTIFACTS_DIR, else
#                  runner/artifacts). Compose mounts this at
#                  RUNNER_ARTIFACTS_PATH inside the backend.
#   -h, --help     Show this help.
#
# The release carries <platform>.zip and <platform>.json per app platform
# (mac-arm64, mac-x64, win-x64, linux-x64) and, per runtime architecture
# (linux-arm64, linux-amd64), linux-<arch>.rootfs.tar.gz{,.sha256} (the Linux
# runtime) and linux-<arch>.tar{,.sha256} (its Docker archive, for 1.0.x apps).
# This script downloads them,
# verifies the runtime checksums, keeps the app build it replaces under
# apps/previous (GET /runner/app/<platform>/previous), and installs the rest in
# place. The portal reads the directory per request, so no restart is needed.
#
# The platform and architecture lists mirror APP_PLATFORMS and RUNTIME_ARCHES in
# backend/app/api/routes/runner.py.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RUNNER_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
REPO_DIR="$(cd -- "${RUNNER_DIR}/.." && pwd)"

APP_PLATFORMS=(mac-arm64 mac-x64 win-x64 linux-x64)
RUNTIME_ARCHES=(linux-arm64 linux-amd64)
# Per architecture, each next to its <file>.sha256 (runner/runtime/build.sh).
RUNTIME_SUFFIXES=(.rootfs.tar.gz .tar)

log() { printf '\n==> %s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die() { printf '%s\n' "$*" >&2; exit 1; }

usage() {
  sed -n '3,24p' "${BASH_SOURCE[0]}" | sed -e 's/^# \{0,1\}//'
}

tag=""
repo=""
artifacts_dir="${RUNNER_ARTIFACTS_DIR:-${RUNNER_DIR}/artifacts}"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --tag) tag="${2:?--tag needs a release tag}"; shift 2 ;;
    --repo) repo="${2:?--repo needs OWNER/NAME}"; shift 2 ;;
    --dir) artifacts_dir="${2:?--dir needs a path}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown argument: $1 (see --help)" ;;
  esac
done

command -v gh >/dev/null 2>&1 || die "gh (GitHub CLI) is required to download a release"

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}

if [ -z "${repo}" ]; then
  remote="$(git -C "${REPO_DIR}" remote get-url origin)" ||
    die "Cannot read origin; pass --repo OWNER/NAME"
  remote="${remote%.git}"
  remote="${remote%/}"
  case "${remote}" in
    *://*) remote="${remote#*://}"; remote="${remote#*/}" ;;
    *:*) remote="${remote#*:}" ;;
  esac
  repo="$(printf '%s\n' "${remote}" | awk -F/ '{print $(NF-1) "/" $NF}')"
  [ -n "${repo}" ] || die "Cannot read origin; pass --repo OWNER/NAME"
fi
if [ -z "${tag}" ]; then
  # Latest does not mean the newest release: portal releases share the
  # repository and carry no runner assets.
  tag="$(gh release list --repo "${repo}" --limit 100 \
    --json tagName --jq '[.[] | select(.tagName | startswith("runner-"))][0].tagName // empty')" ||
    die "Cannot list releases in ${repo}; pass --tag TAG"
fi
[ -n "${tag}" ] || die "No runner release found in ${repo}; pass --tag TAG"
case "${tag}" in
  runner-unsigned-*) ;;
  runner-*) ;;
  *) die "Not a runner release tag: ${tag} (expected runner-<version> or runner-unsigned-<version>)" ;;
esac

tmp="$(mktemp -d)"
trap 'rm -rf "${tmp}"' EXIT

log "Downloading runner artifacts from ${repo} ${tag}"
gh release download "${tag}" --repo "${repo}" --dir "${tmp}" \
  --pattern '*.zip' --pattern '*.json' \
  --pattern '*.tar.gz' --pattern '*.tar' --pattern '*.sha256'

apps="${artifacts_dir}/apps"
runtime="${artifacts_dir}/runtime"

runtime_files=()
for arch in "${RUNTIME_ARCHES[@]}"; do
  for suffix in "${RUNTIME_SUFFIXES[@]}"; do
    runtime_files+=("${arch}${suffix}")
  done
done

# Verify every runtime file before anything on disk is replaced, so a bad
# download leaves the served build untouched.
for file in "${runtime_files[@]}"; do
  [ -f "${tmp}/${file}" ] || die "Release ${tag} has no ${file}"
  [ -f "${tmp}/${file}.sha256" ] || die "Release ${tag} has no ${file}.sha256"
  expected="$(tr -d '[:space:]' <"${tmp}/${file}.sha256")"
  actual="$(sha256_of "${tmp}/${file}")"
  [ "${expected}" = "${actual}" ] ||
    die "Checksum mismatch for ${file}: expected ${expected}, got ${actual}"
done

for platform in "${APP_PLATFORMS[@]}"; do
  zip="${tmp}/${platform}.zip"
  [ -f "${zip}" ] || die "Release ${tag} has no ${platform}.zip"
done

mkdir -p "${apps}/previous" "${runtime}"

# Keep exactly the app build this one replaces, matching build-apps.sh, so an
# installed app can still roll back to what it had.
for platform in "${APP_PLATFORMS[@]}"; do
  if [ -f "${apps}/${platform}.zip" ]; then
    mv -f "${apps}/${platform}.zip" "${apps}/previous/${platform}.zip"
  fi
  if [ -f "${apps}/${platform}.json" ]; then
    mv -f "${apps}/${platform}.json" "${apps}/previous/${platform}.json"
  fi
  mv -f "${tmp}/${platform}.zip" "${apps}/${platform}.zip"
  if [ -f "${tmp}/${platform}.json" ]; then
    mv -f "${tmp}/${platform}.json" "${apps}/${platform}.json"
  else
    # A release built before the manifests were attached: the app still
    # downloads, but /latest reports no version and cannot announce updates.
    warn "Release ${tag} has no ${platform}.json; update checks stay silent"
  fi
done

for file in "${runtime_files[@]}"; do
  mv -f "${tmp}/${file}" "${runtime}/${file}"
  mv -f "${tmp}/${file}.sha256" "${runtime}/${file}.sha256"
done

log "Runner artifacts installed in ${artifacts_dir}"
(cd "${artifacts_dir}" && find apps runtime -maxdepth 2 -type f | sort)
