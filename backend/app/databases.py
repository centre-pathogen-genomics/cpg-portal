"""Install reference databases into immutable, shared version artifacts.

A database is a definition; a version is the bytes one build produced. The
version is shared by every tool that attaches the database, so a database is
downloaded once. Installs run in a staging directory and are published with a
rename, so a failed or cancelled install never leaves a half-valid artifact in
place.
"""

import asyncio
import hashlib
import json
import os
import shutil
import signal
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import desc
from sqlmodel import Session, select

from app import sandbox
from app.core.config import settings
from app.models import (
    Database,
    DatabaseStatus,
    DatabaseVersion,
    InstallVar,
    Run,
    Tool,
    ToolDatabase,
)

MANIFEST_NAME = "manifest.json"
STAGING_DIR = ".staging"
TRASH_DIR = ".trash"
SECRETS_DIR = ".secrets"
SECRETS_MAX_AGE_SECONDS = 60 * 60


class DataInstallError(Exception):
    """The install command did not produce a usable version."""


class DataNotInstalled(Exception):
    """A required database has no installed version; the run must not start."""


def artifacts_root() -> Path:
    return Path(settings.DATA_ARTIFACTS_PATH)


def version_path(version_id: uuid.UUID) -> Path:
    return artifacts_root() / str(version_id)


def secrets_dir() -> Path:
    return artifacts_root() / SECRETS_DIR


def cleanup_install_secrets(max_age_seconds: int = SECRETS_MAX_AGE_SECONDS) -> None:
    """Remove install-secret files a task never picked up."""
    directory = secrets_dir()
    if not directory.is_dir():
        return
    cutoff = time.time() - max_age_seconds
    for path in directory.iterdir():
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            continue


def write_install_secrets(values: Mapping[str, str]) -> Path | None:
    """Write supplied install values to an owner-only file.

    The path, not the values, travels through the task broker. The worker
    deletes the file as soon as it reads it.
    """
    if not values:
        return None
    cleanup_install_secrets()
    directory = secrets_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{uuid.uuid4().hex}.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(dict(values), handle)
        handle.flush()
        os.fsync(handle.fileno())
    return path


def read_install_secrets(path: str | Path) -> dict[str, str]:
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise DataInstallError("Install secrets file is not an object")
    return {str(key): str(value) for key, value in payload.items()}


def definition_hash(
    version: DatabaseVersion | Mapping[str, Any],
) -> str:
    """Stable identity for a version's build definition.

    A changed definition cannot be mistaken for the same bytes. A secret
    default is excluded, so rotating a credential does not change the hash.
    """
    if isinstance(version, DatabaseVersion):
        payload: dict[str, Any] = {
            "version": version.version,
            "install_command": version.install_command,
            "size_bytes": version.size_bytes,
            "install_vars": [
                {
                    "name": var.name,
                    "description": var.description,
                    "secret": var.secret,
                    "required": var.required,
                    "default": None if var.secret else var.default,
                }
                for var in (
                    InstallVar.model_validate(raw)
                    for raw in (version.install_vars or [])
                )
            ],
        }
    else:
        payload = dict(version)
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def public_install_vars(
    raw_vars: Iterable[InstallVar | Mapping[str, Any]] | None,
) -> list[InstallVar]:
    """Install variable declarations safe to return from the API.

    Secret defaults stay in the database for the installer, but callers only
    learn that a default exists. ``clear_default`` is input-only.
    """
    result: list[InstallVar] = []
    for raw in raw_vars or []:
        var = InstallVar.model_validate(raw)
        result.append(
            var.model_copy(
                update={
                    "default": None if var.secret else var.default,
                    "default_set": bool(var.default),
                    "clear_default": False,
                }
            )
        )
    return result


class SecretScrubber:
    """Remove known secret values from anything that may be logged."""

    def __init__(self, secrets: Iterable[str]) -> None:
        # Longest first, so a secret that contains another cannot leave a tail.
        self._secrets = sorted(
            {value for value in secrets if value}, key=len, reverse=True
        )

    def scrub(self, text: str) -> str:
        for value in self._secrets:
            text = text.replace(value, "***")
        return text


def resolve_install_env(
    version: DatabaseVersion, supplied: Mapping[str, str] | None = None
) -> tuple[dict[str, str], SecretScrubber]:
    """Values for the install command.

    A value supplied for this install wins; otherwise the worker environment
    supplies it. Secrets never enter the task payload: the admin's values go to
    an owner-only file on the shared volume and the worker deletes it after
    reading it.
    """
    supplied = supplied or {}
    values: dict[str, str] = {}
    secrets: list[str] = []
    for raw in version.install_vars or []:
        var = InstallVar.model_validate(raw)
        value = supplied.get(var.name)
        if not value:
            value = os.environ.get(var.name)
        if not value:
            value = var.default
        if not value:
            if var.required:
                raise DataInstallError(f"Missing required install variable: {var.name}")
            continue
        values[var.name] = value
        if var.secret:
            secrets.append(value)
    return values, SecretScrubber(secrets)


def _size_bytes(path: Path) -> int:
    # lstat: a link the install command left behind must not count, or reveal
    # the size of, a file elsewhere on the worker.
    return sum(
        item.lstat().st_size
        for item in path.rglob("*")
        if not item.is_symlink() and item.is_file()
    )


def _write_manifest(
    version: DatabaseVersion, database: Database, directory: Path
) -> None:
    manifest = {
        "version_id": str(version.id),
        "database_id": str(database.id),
        "database_name": database.name,
        "version": version.version,
        "definition_hash": version.definition_hash,
        "installed_at": datetime.now(UTC).isoformat(),
        "secret_names": [
            InstallVar.model_validate(var).name
            for var in (version.install_vars or [])
            if InstallVar.model_validate(var).secret
        ],
    }
    path = directory / MANIFEST_NAME
    # The install command may have left a link at this name; writing through it
    # would let it overwrite a file of its choosing on the worker.
    path.unlink(missing_ok=True)
    with open(path, "x", encoding="utf-8") as manifest_file:
        manifest_file.write(json.dumps(manifest, indent=2) + "\n")


def _publish(staging: Path, target: Path) -> None:
    """Move a finished staging tree into place, keeping the old one only until
    the rename succeeds."""
    target.parent.mkdir(parents=True, exist_ok=True)
    trash = artifacts_root() / TRASH_DIR / uuid.uuid4().hex
    if target.exists():
        trash.parent.mkdir(parents=True, exist_ok=True)
        os.replace(target, trash)
    try:
        os.replace(staging, target)
    except BaseException:
        # Put the old artifact back if the new one could not be moved.
        if trash.exists() and not target.exists():
            os.replace(trash, target)
        raise
    finally:
        if trash.exists():
            shutil.rmtree(trash, ignore_errors=True)


async def install_version(
    version: DatabaseVersion,
    database: Database,
    log: Callable[[str], None],
    supplied: Mapping[str, str] | None = None,
) -> tuple[Path, int, str | None]:
    """Run the version's command and publish the artifact.

    Returns (path, size, content_sha256). The definition hash and the manifest
    already make the install auditable.
    """
    values, scrubber = resolve_install_env(version, supplied)
    root = artifacts_root()
    staging = root / STAGING_DIR / f"{version.id}-{uuid.uuid4().hex}"
    config = staging.parent / f"{staging.name}-config"
    scratch = staging.parent / f"{staging.name}-tmp"
    staging.mkdir(parents=True)
    config.mkdir(parents=True)
    scratch.mkdir(parents=True)

    # Only the install's own variables, never the worker's environment with
    # its database and API secrets.
    command_env = {
        **values,
        "CPG_DATA_DIR": str(staging),
        "CPG_DATA_CONFIG": str(config),
        "CPG_DATA_NAME": database.name,
        "CPG_DATA_VERSION": version.version,
    }

    published = False
    process = None
    try:
        log(f"Running install for {database.name} {version.version}")
        if settings.SANDBOX_ENABLED:
            sandbox.check_sandbox_image(settings.SANDBOX_IMAGE)
            sandbox.check_sandbox_network(sandbox.INTERNET_NETWORK)
            for directory in (staging, config, scratch):
                sandbox.give_to_sandbox(directory)
            argv = sandbox.sandbox_install_command(
                image=settings.SANDBOX_IMAGE,
                writable=[staging, config],
                tmp_dir=scratch,
                pwd=staging,
                dns=settings.SANDBOX_DNS,
                command=version.install_command,
            )
            env = sandbox.exec_env(command_env)
        else:
            argv = ["/bin/bash", "-c", version.install_command]
            env = {
                "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                "HOME": str(scratch),
                "TMPDIR": str(scratch),
                **command_env,
            }
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=staging,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        assert process.stdout is not None
        pending = b""
        while chunk := await process.stdout.read(64 * 1024):
            *lines, pending = (pending + chunk).split(b"\n")
            if len(pending) > 64 * 1024:
                lines.append(pending)
                pending = b""
            for raw in lines:
                log(scrubber.scrub(raw.decode(errors="replace").rstrip()))
        if pending:
            log(scrubber.scrub(pending.decode(errors="replace").rstrip()))
        returncode = await process.wait()
        if returncode != 0:
            raise DataInstallError(
                f"Install command failed with exit code {returncode}"
            )

        _write_manifest(version, database, staging)
        size = _size_bytes(staging)
        _publish(staging, version_path(version.id))
        published = True
        log(f"Install finished: {size} bytes")
        return version_path(version.id), size, None
    finally:
        if process is not None and process.returncode is None:
            os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
        if not published:
            shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(config, ignore_errors=True)
        shutil.rmtree(scratch, ignore_errors=True)


def import_version(
    version: DatabaseVersion,
    database: Database,
    source: Path,
    log: Callable[[str], None],
) -> tuple[Path, int, str | None]:
    """Publish an existing directory as a version artifact.

    Used to migrate curated data (for example the MLST directory under /DB)
    without running a download. The source is copied, never moved, so the old
    data stays available until the new artifact is verified.
    """
    source = Path(source)
    if not source.is_dir():
        raise DataInstallError(f"Import source is not a directory: {source}")

    staging = artifacts_root() / STAGING_DIR / f"{version.id}-{uuid.uuid4().hex}"
    staging.parent.mkdir(parents=True, exist_ok=True)
    published = False
    try:
        log(f"Copying {source} into {database.name} {version.version}")
        shutil.copytree(source, staging, symlinks=True)
        _write_manifest(version, database, staging)
        size = _size_bytes(staging)
        _publish(staging, version_path(version.id))
        published = True
        log(f"Import finished: {size} bytes")
        return version_path(version.id), size, None
    finally:
        if not published:
            shutil.rmtree(staging, ignore_errors=True)


def remove_version_artifact(version_id: uuid.UUID) -> None:
    """Delete a version's bytes, renaming first so a run never sees a half tree."""
    path = version_path(version_id)
    if not path.exists():
        return
    trash = artifacts_root() / TRASH_DIR / uuid.uuid4().hex
    trash.parent.mkdir(parents=True, exist_ok=True)
    os.replace(path, trash)
    shutil.rmtree(trash, ignore_errors=True)


def is_installed(version: DatabaseVersion | None) -> bool:
    return bool(
        version is not None
        and version.status == DatabaseStatus.installed
        and version.path
        and Path(version.path).is_dir()
    )


def newest_installed_version(
    session: Session, database_id: uuid.UUID
) -> DatabaseVersion | None:
    """The most recently installed version of a database."""
    return session.exec(
        select(DatabaseVersion)
        .where(
            DatabaseVersion.database_id == database_id,
            DatabaseVersion.status == DatabaseStatus.installed,
        )
        .order_by(desc(DatabaseVersion.installed_at))
    ).first()


def resolved_version(
    session: Session, requirement: ToolDatabase
) -> DatabaseVersion | None:
    """The installed version a run uses when none is requested.

    A pinned default wins and is never silently replaced: if it is not
    installed the database is unavailable. Without a pin the newest installed
    version is used, so a rolling database switches over as soon as a new
    snapshot finishes installing.
    """
    if requirement.default_version_id is not None:
        pinned = session.get(DatabaseVersion, requirement.default_version_id)
        if (
            pinned is None
            or pinned.database_id != requirement.database_id
            or not is_installed(pinned)
        ):
            return None
        return pinned
    return newest_installed_version(session, requirement.database_id)


def candidate_version_for_install(
    session: Session, requirement: ToolDatabase
) -> DatabaseVersion | None:
    """The version to build when the attachment has nothing installed.

    A pinned default names the version; otherwise the newest version (by
    creation time) is the one to build. Versions already queued, installing or
    installed are not candidates.
    """
    if requirement.default_version_id is not None:
        version = session.get(DatabaseVersion, requirement.default_version_id)
        if version is None or version.database_id != requirement.database_id:
            return None
        return None if _is_busy_or_installed(version) else version
    version = session.exec(
        select(DatabaseVersion)
        .where(DatabaseVersion.database_id == requirement.database_id)
        .order_by(desc(DatabaseVersion.created_at))
    ).first()
    if version is None or _is_busy_or_installed(version):
        return None
    return version


def _is_busy_or_installed(version: DatabaseVersion) -> bool:
    return version.status in {
        DatabaseStatus.installed,
        DatabaseStatus.install_queued,
        DatabaseStatus.installing,
    }


def versions_to_install(
    session: Session, tool: Tool, *, required_only: bool = False
) -> list[DatabaseVersion]:
    """Versions a tool needs before it can run.

    One version per attachment, never every historical version: the pinned
    default, or the newest version when the attachment follows the database.
    """
    requirements = session.exec(
        select(ToolDatabase).where(ToolDatabase.tool_id == tool.id)
    ).all()
    versions: list[DatabaseVersion] = []
    for requirement in requirements:
        if required_only and not requirement.required:
            continue
        if resolved_version(session, requirement) is not None:
            continue
        candidate = candidate_version_for_install(session, requirement)
        if candidate is not None:
            versions.append(candidate)
    return versions


def resolve_run_data(
    session: Session,
    tool: Tool,
    requested: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """The versions a run mounts, defaulting to each attachment's version.

    A requested version must belong to the attached database. A missing
    required version raises DataNotInstalled; an optional one is skipped.
    """
    requirements = session.exec(
        select(ToolDatabase).where(ToolDatabase.tool_id == tool.id)
    ).all()
    if not requirements:
        return []

    by_name = {requirement.name: requirement for requirement in requirements}
    requested_by_name: dict[str, dict[str, Any]] = {}
    for item in requested or []:
        name = str(item.get("name") or "").strip()
        if not name:
            raise ValueError("Each data selection needs a name")
        if name in requested_by_name:
            raise ValueError(f"Database `{name}` was selected more than once")
        requested_by_name[name] = item

    for name in requested_by_name:
        if name not in by_name:
            raise ValueError(f"Tool does not use a database named `{name}`")

    selections: list[dict[str, Any]] = []
    for name, requirement in by_name.items():
        database = session.get(Database, requirement.database_id)
        if database is None:
            continue
        requested_item = requested_by_name.get(name)
        chosen: DatabaseVersion | None
        if requested_item is not None:
            chosen = _requested_version(session, requirement, requested_item)
            if not is_installed(chosen):
                raise DataNotInstalled(
                    f"Database `{name}` v{chosen.version} is not installed. "
                    "Install it before running."
                )
        else:
            chosen = resolved_version(session, requirement)
            if chosen is None:
                if requirement.required:
                    raise DataNotInstalled(
                        f"Database `{name}` is not installed. "
                        "Install it before running."
                    )
                continue

        selections.append(
            {
                "name": name,
                "version_id": str(chosen.id),
                "version": chosen.version,
                "path": f"/data/{name}",
                "content_sha256": chosen.content_sha256,
            }
        )
    return selections


def _requested_version(
    session: Session,
    requirement: ToolDatabase,
    item: Mapping[str, Any],
) -> DatabaseVersion:
    version_id = item.get("version_id")
    label = item.get("version")
    versions = session.exec(
        select(DatabaseVersion).where(
            DatabaseVersion.database_id == requirement.database_id
        )
    ).all()
    for version in versions:
        if version_id is not None and str(version.id) == str(version_id):
            return version
        if version_id is None and label is not None and version.version == str(label):
            return version
    raise ValueError(
        f"Database `{requirement.name}` version `{label or version_id}` is not "
        "one of this database's versions"
    )


def _selection_value(selection: Any, key: str) -> Any:
    """JSON columns come back as dicts; a freshly built run holds models."""
    if isinstance(selection, Mapping):
        return selection.get(key)
    return getattr(selection, key)


def mounts_for_run(session: Session, run: Run) -> list[tuple[Path, str]]:
    """Host path and container path for each version the run selected."""
    mounts: list[tuple[Path, str]] = []
    for selection in run.data or []:
        version_id = uuid.UUID(str(_selection_value(selection, "version_id")))
        name = _selection_value(selection, "name")
        version_label = _selection_value(selection, "version")
        label = f"{name} v{version_label}" if version_label else str(name)
        version = session.get(DatabaseVersion, version_id)
        if version is None or not version.path:
            raise DataNotInstalled(
                f"Database `{label}` is no longer installed. Install it before running."
            )
        path = Path(version.path)
        if not path.is_dir():
            raise DataNotInstalled(
                f"Database `{label}` is no longer installed. Install it before running."
            )
        mounts.append((path, str(_selection_value(selection, "path"))))
    return mounts
