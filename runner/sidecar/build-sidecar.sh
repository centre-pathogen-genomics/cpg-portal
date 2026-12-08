#!/usr/bin/env bash
#
# Assemble the sidecar: a relocatable CPython tree with the runner installed,
# started by the app as `python -I -m cpg_runner`.
#
# Usage:
#   bash runner/sidecar/build-sidecar.sh [options]
#
# Options:
#   --target <platform>   mac-arm64 | mac-x64 | win-x64 | linux-x64
#                         (default: this host)
#   --print-target        Print this host's target and exit.
#   --force               Re-extract and reinstall even when up to date.
#   --smoke               Check the assembled tree imports (host targets only).
#   -h, --help            Show this help.
#
# Output:
#   runner/sidecar/build/cpg-runner-<platform>/python/...   the interpreter
#   .../python/{bin,Lib}/.../site-packages/{cpg_runner,app,...}   code and deps
#
# The interpreter comes from python-build-standalone, pinned in `python.lock`;
# the dependencies come from `uv.lock` (via `uv export`) and are installed for
# the *target* platform with `uv pip install --python-platform`, so any host
# can assemble any platform's tree. The tree is relocatable: nothing in it
# refers to the machine that built it.
set -euo pipefail

SIDECAR_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "${SIDECAR_DIR}/../.." && pwd)"
LOCK="${SIDECAR_DIR}/python.lock"
CACHE="${CPG_SIDECAR_CACHE:-${SIDECAR_DIR}/.cache/pbs}"
BUILD_ROOT="${SIDECAR_DIR}/build"

log() { printf '\n==> %s\n' "$*"; }
die() {
  printf '%s\n' "$*" >&2
  exit 1
}

usage() {
  sed -n '3,26p' "${BASH_SOURCE[0]}" | sed -e 's/^# \{0,1\}//'
}

host_target() {
  local os arch
  case "$(uname -s)" in
    Darwin) os=mac ;;
    MINGW* | MSYS* | CYGWIN*) os=win ;;
    Linux) os=linux ;;
    *) die "Unsupported host: $(uname -s)" ;;
  esac
  case "$(uname -m)" in
    arm64 | aarch64) arch=arm64 ;;
    x86_64 | amd64) arch=x64 ;;
    *) die "Unsupported host architecture: $(uname -m)" ;;
  esac
  printf '%s-%s\n' "${os}" "${arch}"
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  elif command -v openssl >/dev/null 2>&1; then
    openssl dgst -sha256 -r "$1" | awk '{print $1}'
  else
    die "Need sha256sum, shasum or openssl to verify the interpreter download"
  fi
}

lock_value() {
  awk -F= -v key="$1" '$1 == key { print $2; exit }' "${LOCK}"
}

lock_row() {
  awk -v target="$1" '$1 == target { print $2, $3; exit }' "${LOCK}"
}

target=""
smoke=0
force=0
print_only=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --target)
      [ "$#" -ge 2 ] || die "--target needs a platform"
      target="$2"
      shift 2
      ;;
    --print-target)
      print_only=1
      shift
      ;;
    --force)
      force=1
      shift
      ;;
    --smoke)
      smoke=1
      shift
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *) die "Unknown option: $1" ;;
  esac
done

if [ "${print_only}" -eq 1 ]; then
  host_target
  exit 0
fi

command -v uv >/dev/null 2>&1 || die "uv is required to assemble the sidecar"
command -v curl >/dev/null 2>&1 || die "curl is required to download the interpreter"

TARGET="${target:-$(host_target)}"
PBS_RELEASE="$(lock_value pbs_release)"
PYTHON_VERSION="$(lock_value python)"
read -r TRIPLE SHA256 <<<"$(lock_row "${TARGET}")"
[ -n "${TRIPLE:-}" ] || die "Unknown target: ${TARGET} (see ${LOCK})"

PYTHON_SHORT="${PYTHON_VERSION%.*}"
ASSET="cpython-${PYTHON_VERSION}+${PBS_RELEASE}-${TRIPLE}-install_only_stripped.tar.gz"
URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_RELEASE}/${ASSET}"
TREE="${BUILD_ROOT}/cpg-runner-${TARGET}"
MARKER="${TREE}/.sidecar.json"

# Dependency set, exactly as locked. `--no-emit-project` leaves the sidecar's
# own code out: `sync_source` copies it, so a source edit never reinstalls deps.
requirements="$(mktemp -t cpg-sidecar-requirements.XXXXXXXXXX)"
trap 'rm -f "${requirements}"' EXIT
(
  cd "${SIDECAR_DIR}"
  uv export --frozen --no-dev --no-hashes --no-emit-project \
    --format requirements-txt
) >"${requirements}"
DEPS_HASH="$(sha256_of "${requirements}")"
STAMP="pbs=${PBS_RELEASE} python=${PYTHON_VERSION} target=${TARGET} asset=${ASSET} deps=${DEPS_HASH}"

site_packages() {
  local tree="$1" candidate
  for candidate in "${tree}"/python/lib/python3.*/site-packages; do
    if [ -d "${candidate}" ]; then
      printf '%s\n' "${candidate}"
      return 0
    fi
  done
  if [ -d "${tree}/python/Lib/site-packages" ]; then
    printf '%s\n' "${tree}/python/Lib/site-packages"
    return 0
  fi
  return 1
}

python_bin() {
  if [ -x "$1/python/bin/python3" ]; then
    printf '%s\n' "$1/python/bin/python3"
  else
    printf '%s\n' "$1/python/python.exe"
  fi
}

# -- the interpreter and the dependency layer -----------------------------

if [ "${force}" -eq 0 ] && [ -d "${TREE}" ] && [ -f "${MARKER}" ] &&
  [ "$(cat "${MARKER}")" = "${STAMP}" ] && site_packages "${TREE}" >/dev/null; then
  log "Sidecar ${TARGET} is up to date"
else
  mkdir -p "${CACHE}"
  archive="${CACHE}/${ASSET}"
  if [ ! -f "${archive}" ]; then
    log "Downloading ${ASSET}"
    curl -fL --retry 3 --retry-delay 2 -o "${archive}.part" "${URL}"
    mv -f "${archive}.part" "${archive}"
  fi
  actual="$(sha256_of "${archive}")"
  if [ "${actual}" != "${SHA256}" ]; then
    rm -f "${archive}"
    die "Checksum mismatch for ${ASSET}:
  expected ${SHA256}
  got      ${actual}
The archive was removed; check python.lock against the release's SHA256SUMS."
  fi

  log "Extracting CPython ${PYTHON_VERSION} for ${TARGET}"
  rm -rf "${TREE}"
  mkdir -p "${TREE}"
  tar -xzf "${archive}" -C "${TREE}"

  site="$(site_packages "${TREE}")" ||
    die "The interpreter archive did not unpack a site-packages directory"

  # What a headless API server never loads: the tkinter/tcl/tk GUI, the
  # interactive-only stdlib, the bundled pip, and the headers for building C
  # extensions. It is tens of MB and, on macOS, a dozen fewer Mach-O files to
  # sign and notarize. `--smoke` imports everything the sidecar does.
  log "Pruning ${TARGET}'s interpreter"
  stdlib="$(dirname "${site}")"
  rm -rf "${stdlib}/idlelib" "${stdlib}/turtledemo" "${stdlib}/ensurepip" \
    "${stdlib}/lib2to3" "${stdlib}/tkinter" "${stdlib}/test" \
    "${stdlib}/site-packages/pip" "${stdlib}/site-packages/pip-"* \
    "${TREE}/python/include" "${TREE}/python/share" \
    "${TREE}/python/lib/pkgconfig" "${TREE}/python/lib/python${PYTHON_SHORT}/config-"* \
    "${TREE}/python/lib/tcl"* "${TREE}/python/lib/tk"* "${TREE}/python/lib/itcl"* \
    "${TREE}/python/lib/libtcl"* "${TREE}/python/lib/libtk"*

  log "Installing the sidecar's dependencies for ${TRIPLE}"
  uv pip install -q --target "${site}" \
    --python-platform "${TRIPLE}" \
    --python-version "${PYTHON_SHORT}" \
    --only-binary :all: \
    -r "${requirements}"

  printf '%s\n' "${STAMP}" >"${MARKER}"
fi

site="$(site_packages "${TREE}")" ||
  die "Missing site-packages in ${TREE}"
[ -x "$(python_bin "${TREE}")" ] || die "Missing interpreter in ${TREE}"

# -- the sidecar's own code ----------------------------------------------

# The sidecar imports three modules from the portal's backend: the file-type
# registry, the parameter/command semantics and the conda activation snippet.
# They are shared by import in the repo, so they are copied from `backend/`
# here rather than duplicated.
log "Syncing the sidecar's code into ${TARGET}"
rm -rf "${site}/cpg_runner" "${site}/app"
cp -R "${SIDECAR_DIR}/cpg_runner" "${site}/cpg_runner"
mkdir -p "${site}/app/core"
: >"${site}/app/__init__.py"
: >"${site}/app/core/__init__.py"
cp "${REPO_DIR}/backend/app/core/file_types.py" "${site}/app/core/file_types.py"
cp "${REPO_DIR}/backend/app/run_spec.py" "${site}/app/run_spec.py"
cp "${REPO_DIR}/backend/app/sandbox.py" "${site}/app/sandbox.py"
find "${site}/cpg_runner" "${site}/app" -name __pycache__ -type d -prune \
  -exec rm -rf {} +

# -- checks ---------------------------------------------------------------

if [ "${smoke}" -eq 1 ]; then
  if [ "${TARGET}" != "$(host_target)" ]; then
    log "Smoke check skipped: ${TARGET} cannot run on $(host_target)"
  else
    log "Checking that ${TARGET}'s code and dependencies import"
    # A throwaway bytecode cache: the tree ships without __pycache__, so the
    # app's own run is the only thing that ever compiles it.
    "$(python_bin "${TREE}")" -I -X "pycache_prefix=$(mktemp -d)" -c '
import fastapi, httpx, jinja2, uvicorn, yaml
import app.core.file_types, app.run_spec, app.sandbox
import cpg_runner.__main__
'
  fi
fi

# Nothing in the tree should ever be bytecode: the app runs with its cache in
# the user's data directory, and a stray __pycache__ would ship stale code.
find "${site}" -name __pycache__ -type d -prune -exec rm -rf {} +

log "Sidecar ${TARGET} assembled at ${TREE}"
printf '  %s\n' "$(du -sh "${TREE}" | awk '{print $1}')"
