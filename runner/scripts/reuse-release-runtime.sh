#!/usr/bin/env bash
#
# Reuse the previous runner release's runtime (rootfs tarballs and Docker
# archives) when runner/runtime has not changed since it, instead of
# rebuilding it.
#
# Usage:
#   runner/scripts/reuse-release-runtime.sh <release tag>
#
# The image build is not reproducible: every rebuild yields new bytes and new
# checksums. An installed pack pins the checksums of the runtime served when it
# was downloaded, so a rebuild for an app release that did not touch the
# runtime would leave every such pack unable to download it again. Reusing the
# previous release's files keeps the checksums stable until runner/runtime
# changes. Both outputs of a build are reused together or not at all, so they
# always hold the same image.
#
# On reuse, the files and their checksums are verified and placed in
# runner/artifacts/runtime/, where runner/runtime/build.sh would have written
# them, and "reused=true" is appended to $GITHUB_OUTPUT when it is set.
# Otherwise nothing is written and the caller builds. Needs gh (GH_TOKEN,
# GH_REPO) and the git history of both tags.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RUNNER_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
REPO_DIR="$(cd -- "${RUNNER_DIR}/.." && pwd)"
ARTIFACTS_DIR="${RUNNER_DIR}/artifacts/runtime"

# Mirrors RUNTIME_ARCHES in backend/app/api/routes/runner.py.
RUNTIME_ARCHES=(linux-arm64 linux-amd64)
# What runner/runtime/build.sh writes per architecture, each next to its
# <file>.sha256: the rootfs tarball, and the Docker archive 1.0.x apps load.
RUNTIME_SUFFIXES=(.rootfs.tar.gz .tar)

die() { printf '%s\n' "$*" >&2; exit 1; }
build() { printf 'Building the runtime: %s\n' "$*"; exit 0; }

[ "$#" -eq 1 ] || die "Usage: $0 <release tag>"
tag="$1"

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}

# Newest published runner release other than this one (the API lists newest
# first). Portal releases share the repository and carry no runtime.
previous="$(TAG="${tag}" gh api "repos/{owner}/{repo}/releases?per_page=100" \
  --jq '[.[] | select(.draft | not) | .tag_name | select(startswith("runner-") and . != env.TAG)][0] // empty')"
[ -n "${previous}" ] || build "no earlier runner release"

git -C "${REPO_DIR}" rev-parse --verify --quiet "${previous}^{commit}" >/dev/null ||
  build "${previous} is not in this checkout"
if ! git -C "${REPO_DIR}" diff --quiet "${previous}" HEAD -- runner/runtime; then
  build "runner/runtime changed since ${previous}"
fi

tmp="$(mktemp -d)"
trap 'rm -rf "${tmp}"' EXIT
files=()
for arch in "${RUNTIME_ARCHES[@]}"; do
  for suffix in "${RUNTIME_SUFFIXES[@]}"; do
    files+=("${arch}${suffix}")
  done
done
patterns=()
for file in "${files[@]}"; do
  patterns+=(--pattern "${file}" --pattern "${file}.sha256")
done
gh release download "${previous}" --dir "${tmp}" "${patterns[@]}" ||
  build "could not download the runtime of ${previous}"

# A release from before the rootfs tarballs existed lacks them: rebuild both.
for file in "${files[@]}"; do
  [ -f "${tmp}/${file}" ] && [ -f "${tmp}/${file}.sha256" ] ||
    build "${previous} has no ${file}"
  expected="$(tr -d '[:space:]' <"${tmp}/${file}.sha256")"
  [ "${expected}" = "$(sha256_of "${tmp}/${file}")" ] ||
    die "Checksum mismatch for ${file} of ${previous}"
done

mkdir -p "${ARTIFACTS_DIR}"
for file in "${files[@]}"; do
  mv -f "${tmp}/${file}" "${tmp}/${file}.sha256" "${ARTIFACTS_DIR}/"
done
printf 'Reusing the runtime of %s: runner/runtime is unchanged\n' "${previous}"
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  echo "reused=true" >>"${GITHUB_OUTPUT}"
fi
