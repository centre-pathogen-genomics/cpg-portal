"""Artifacts the local runner app downloads.

Both are public: an app archive contains nothing secret, and a visitor needs
the app before they have any reason to log in.
"""

import json
from pathlib import Path

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from app.api.permission_router import PermissionAPIRouter
from app.core.config import settings
from app.core.urls import public_base_url

router = PermissionAPIRouter(resource="runner")

# Architectures supported by both runtime archive formats.
RUNTIME_ARCHES = {"linux-arm64", "linux-amd64"}

# Host platforms an app is built for and their Linux runtime architectures.
PLATFORM_IMAGE_ARCH = {
    "mac-arm64": "linux-arm64",
    "mac-x64": "linux-amd64",
    "win-x64": "linux-amd64",
    "linux-x64": "linux-amd64",
}
APP_PLATFORMS = tuple(PLATFORM_IMAGE_ARCH)
# Sent with a runtime archive: its sha256, in lowercase hex.
RUNTIME_SHA256_HEADER = "X-Checksum-SHA256"


def _etag(path: Path) -> str:
    """Identity of one build of an archive, for caching and revalidation."""
    stat = path.stat()
    return f'"{stat.st_size:x}-{stat.st_mtime_ns:x}"'


# HEAD is what a client uses to learn the current build without downloading the
# archive: the handler answers it through the same FileResponse.
@router.api_route("/app/{platform}", methods=["GET", "HEAD"], public=True)
def read_app(platform: str, request: Request) -> Response:
    """Download the desktop app for one platform.

    The same archive serves every tool: a tool is a small pack this app
    imports, so a machine downloads the application once no matter how many
    tools it runs. The archive never changes for a given URL, so it is served
    with a long, immutable cache lifetime.
    """
    if platform not in PLATFORM_IMAGE_ARCH:
        raise HTTPException(status_code=404, detail=f"App not available for {platform}")
    path = Path(settings.RUNNER_ARTIFACTS_PATH) / "apps" / f"{platform}.zip"
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"App not available for {platform}")

    # The URL is stable while the archive behind it is not: a rebuild has to
    # reach the visitor. `no-cache` means "revalidate", not "do not store", so
    # an unchanged build still costs only a 304.
    etag = _etag(path)
    headers = {"ETag": etag, "Cache-Control": "public, no-cache"}
    if request.query_params.get("v") == etag.strip('"'):
        # A URL pinned to this build can be cached forever.
        headers["Cache-Control"] = "public, max-age=31536000, immutable"
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return FileResponse(
        path,
        media_type="application/zip",
        filename=f"cpg-runner-{platform}.zip",
        headers=headers,
    )


def _app_version(manifest: Path) -> str:
    """The version a released archive claims, or "" when it claims nothing."""
    try:
        version = json.loads(manifest.read_text()).get("version")
    except OSError, ValueError, AttributeError:
        return ""
    return version if isinstance(version, str) else ""


@router.get("/app/{platform}/latest", public=True)
def read_app_latest(platform: str, request: Request) -> JSONResponse:
    """The build of the desktop app a platform would download, and its version.

    An installed app compares `version` with its own to learn whether a newer
    build exists; `build` pins `url` to the archive it describes, so the
    download can be cached forever once a build is known.
    """
    if platform not in PLATFORM_IMAGE_ARCH:
        raise HTTPException(status_code=404, detail=f"App not available for {platform}")
    apps = Path(settings.RUNNER_ARTIFACTS_PATH) / "apps"
    path = apps / f"{platform}.zip"
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"App not available for {platform}")

    build = _etag(path).strip('"')
    base = f"{public_base_url(request)}{settings.API_V1_STR}/runner/app/{platform}"
    previous: dict[str, str] | None = None
    if (apps / "previous" / f"{platform}.zip").is_file():
        previous = {
            "version": _app_version(apps / "previous" / f"{platform}.json"),
            "url": f"{base}/previous",
        }
    return JSONResponse(
        {
            "version": _app_version(apps / f"{platform}.json"),
            "build": build,
            "url": f"{base}?v={build}",
            "previous": previous,
        },
        headers={"Cache-Control": "public, no-cache"},
    )


@router.get("/app/{platform}/previous", public=True)
def read_previous_app(platform: str) -> FileResponse:
    """The build this platform's current archive replaced, for a rollback."""
    detail = f"No previous build for {platform}"
    if platform not in PLATFORM_IMAGE_ARCH:
        raise HTTPException(status_code=404, detail=detail)
    path = (
        Path(settings.RUNNER_ARTIFACTS_PATH) / "apps" / "previous" / f"{platform}.zip"
    )
    if not path.is_file():
        raise HTTPException(status_code=404, detail=detail)
    return FileResponse(
        path,
        media_type="application/zip",
        filename=f"cpg-runner-{platform}-previous.zip",
    )


@router.get("/runtime-rootfs/{arch}", public=True)
def read_runtime_rootfs(arch: str) -> FileResponse:
    """Download the Linux root filesystem used by the desktop runner."""
    detail = f"Runtime rootfs not available for {arch}"
    if arch not in RUNTIME_ARCHES:
        raise HTTPException(status_code=404, detail=detail)
    path = Path(settings.RUNNER_ARTIFACTS_PATH) / "runtime" / f"{arch}.rootfs.tar.gz"
    if not path.is_file():
        raise HTTPException(status_code=404, detail=detail)
    headers: dict[str, str] = {}
    checksum = path.with_name(f"{arch}.rootfs.tar.gz.sha256")
    if checksum.is_file():
        headers[RUNTIME_SHA256_HEADER] = checksum.read_text().strip().lower()
    return FileResponse(
        path,
        media_type="application/gzip",
        filename=f"cpg-runner-rootfs-{arch}.tar.gz",
        headers=headers,
    )


@router.get("/runtime-image/{docker_arch}", public=True)
def read_runtime_image(docker_arch: str) -> FileResponse:
    """Download the image the app loads before it can run a tool.

    The archive's checksum rides along in `X-Checksum-SHA256`: a pack pins the
    checksum of the image served when it was downloaded, so an app verifies a
    runtime rebuilt since against what is served now.
    """
    detail = f"Runtime image not available for {docker_arch}"
    if docker_arch not in RUNTIME_ARCHES:
        raise HTTPException(status_code=404, detail=detail)
    path = Path(settings.RUNNER_ARTIFACTS_PATH) / "runtime" / f"{docker_arch}.tar"
    if not path.is_file():
        raise HTTPException(status_code=404, detail=detail)
    headers: dict[str, str] = {}
    checksum = path.with_name(f"{docker_arch}.tar.sha256")
    if checksum.is_file():
        headers[RUNTIME_SHA256_HEADER] = checksum.read_text().strip().lower()
    return FileResponse(
        path,
        media_type="application/x-tar",
        filename=f"cpg-runner-runtime-{docker_arch}.tar",
        headers=headers,
    )
