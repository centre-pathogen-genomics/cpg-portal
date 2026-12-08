#!/usr/bin/env bash
#
# Refuse a release whose tag names a different runner version than the app
# built from runner/package.json would report.
#
# Usage:
#   runner/scripts/check-release-version.sh <tag>
#
# The installed app compares the `version` the portal announces (written from
# runner/package.json) with its own, so a release tagged differently ships an
# app whose update banner names a version the tag does not. Bump
# runner/package.json first, commit, then tag that commit.
#
# A leading "v" is optional in the tag, so v1.0.3 and 1.0.3 both match 1.0.3.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RUNNER_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

die() { printf '%s\n' "$*" >&2; exit 1; }

[ "$#" -eq 1 ] || die "Usage: $0 <release tag> (e.g. runner-1.0.3, runner-unsigned-1.0.3)"
tag="$1"
version="$(bun -e 'console.log(JSON.parse(await Bun.file(process.argv[1]).text()).version)' \
  "${RUNNER_DIR}/package.json" 2>/dev/null)" ||
  die "Cannot read version from ${RUNNER_DIR}/package.json"
[ -n "${version}" ] || die "runner/package.json has no version"

tag_version="${tag#runner-unsigned-}"
tag_version="${tag_version#runner-}"
tag_version="${tag_version#v}"
if [ "${tag_version}" != "${version}" ]; then
  cat >&2 <<EOF
Release tag "${tag}" does not match the runner version "${version}" in
runner/package.json.

A release ships the app whose update banner and \`<platform>.json\` version come
from runner/package.json, so the two must agree. Either:
  * bump runner/package.json to ${tag_version}, commit, and re-tag the release, or
  * create the release with the tag runner-${version} for the app as built.
EOF
  exit 1
fi

printf 'Release tag %s matches runner version %s\n' "${tag}" "${version}"
