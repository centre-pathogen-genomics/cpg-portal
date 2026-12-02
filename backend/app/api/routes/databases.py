"""Reference databases and their installed versions."""

import re
import uuid
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import HTTPException
from sqlmodel import Session, col, select

from app import databases as database_service
from app.api.deps import SessionDep
from app.api.permission_router import PermissionAPIRouter
from app.models import (
    Database,
    DatabaseCreate,
    DatabasePublic,
    DatabaseStatus,
    DatabaseTool,
    DatabaseUpdate,
    DatabaseVersion,
    DatabaseVersionCreate,
    DatabaseVersionPublic,
    DataInstallRequest,
    InstallVar,
    Message,
    Tool,
    ToolDatabase,
    Versioning,
)
from app.tasks import install_database_version as install_task

router = PermissionAPIRouter(resource="databases")

NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def clean_name(value: str, *, what: str = "Name") -> str:
    name = value.strip()
    if not name:
        raise HTTPException(status_code=400, detail=f"{what} is required")
    if not NAME_PATTERN.match(name):
        raise HTTPException(
            status_code=400,
            detail=(
                f"{what} may only contain letters, digits, dots, dashes and underscores"
            ),
        )
    return name


def clean_mount_name(value: str) -> str:
    """The name a tool mounts a database under (/data/<name>)."""
    return clean_name(value, what="Mount name")


def _clean_version_label(value: str) -> str:
    label = value.strip()
    if not label:
        raise HTTPException(status_code=400, detail="Version is required")
    if any(character.isspace() for character in label):
        raise HTTPException(status_code=400, detail="Version cannot contain whitespace")
    return label


def _next_version(session: Session, database_id: uuid.UUID) -> str:
    """A UTC timestamp version, incremented if two updates share a second."""
    base = datetime.now(UTC).strftime("%Y%m%d.%H%M%S")
    version = base
    suffix = 2
    while session.exec(
        select(DatabaseVersion).where(
            DatabaseVersion.database_id == database_id,
            DatabaseVersion.version == version,
        )
    ).first():
        version = f"{base}-{suffix}"
        suffix += 1
    return version


def _stored_install_vars(
    variables: list[InstallVar],
    existing: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """Normalize declarations for storage.

    A secret with no new default keeps the stored one, so the API can redact
    the value and the editor can still save without losing it. Setting
    ``clear_default`` removes it.
    """
    existing_defaults: dict[str, str] = {}
    for raw in existing or []:
        var = InstallVar.model_validate(raw)
        if var.secret and var.default:
            existing_defaults[var.name.strip()] = var.default

    names = [var.name.strip() for var in variables]
    if any(not name for name in names):
        raise HTTPException(
            status_code=400, detail="Install variable names cannot be empty"
        )
    if len(set(names)) != len(names):
        raise HTTPException(
            status_code=400, detail="Install variable names must be unique"
        )

    stored: list[dict[str, Any]] = []
    for var in variables:
        name = var.name.strip()
        new_default = (var.default or "").strip()
        if var.secret:
            if var.clear_default:
                default = None
            elif new_default:
                default = new_default
            else:
                default = existing_defaults.get(name)
        else:
            default = new_default or None
        stored.append(
            var.model_copy(
                update={
                    "name": name,
                    "default": default,
                    "default_set": False,
                    "clear_default": False,
                }
            ).model_dump(mode="json", exclude={"default_set", "clear_default"})
        )
    return cast(list[InstallVar], stored)


def _supplied_vars(
    version: DatabaseVersion, values: dict[str, str] | None
) -> dict[str, str]:
    """Trim supplied install values and reject undeclared names."""
    supplied = {
        key: value.strip() for key, value in (values or {}).items() if value.strip()
    }
    declared = {
        var.name
        for var in (
            InstallVar.model_validate(raw) for raw in (version.install_vars or [])
        )
    }
    unknown = sorted(set(supplied) - declared)
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown install variables: {', '.join(unknown)}",
        )
    return supplied


def version_public(version: DatabaseVersion) -> DatabaseVersionPublic:
    return DatabaseVersionPublic(
        id=version.id,
        database_id=version.database_id,
        version=version.version,
        install_command=version.install_command,
        size_bytes=version.size_bytes,
        install_vars=database_service.public_install_vars(version.install_vars),
        definition_hash=version.definition_hash,
        status=version.status,
        installation_log=version.installation_log,
        installed_at=version.installed_at,
        installed_size_bytes=version.installed_size_bytes,
        content_sha256=version.content_sha256,
        created_at=version.created_at,
    )


def _versions(session: Session, database_id: uuid.UUID) -> list[DatabaseVersion]:
    return list(
        session.exec(
            select(DatabaseVersion)
            .where(DatabaseVersion.database_id == database_id)
            .order_by(DatabaseVersion.created_at.desc())
        ).all()
    )


def _attached_tools(session: Session, database_id: uuid.UUID) -> list[DatabaseTool]:
    """The tool versions that mount this database, across every mount name."""
    rows = session.exec(
        select(ToolDatabase, Tool)
        .join(Tool, col(Tool.id) == col(ToolDatabase.tool_id))
        .where(ToolDatabase.database_id == database_id)
        .order_by(Tool.name, Tool.version, ToolDatabase.name)
    ).all()
    return [
        DatabaseTool(
            tool_id=tool.id,
            tool_name=tool.name,
            tool_version=tool.version,
            mount_name=attachment.name,
            required=attachment.required,
            default_version_id=attachment.default_version_id,
        )
        for attachment, tool in rows
    ]


def _is_stale(database: Database, versions: list[DatabaseVersion]) -> bool:
    if not database.update_interval_days:
        return False
    installed = [
        version.installed_at
        for version in versions
        if version.status == DatabaseStatus.installed and version.installed_at
    ]
    if not installed:
        return True
    newest = max(installed)
    age = datetime.now(UTC).replace(tzinfo=None) - newest
    return age.days >= database.update_interval_days


def _public(session: Session, database: Database) -> DatabasePublic:
    versions = _versions(session, database.id)
    return DatabasePublic(
        id=database.id,
        name=database.name,
        description=database.description,
        install_command=database.install_command,
        size_bytes=database.size_bytes,
        install_vars=database_service.public_install_vars(database.install_vars),
        versioning=database.versioning,
        update_interval_days=database.update_interval_days,
        created_at=database.created_at,
        versions=[version_public(version) for version in versions],
        tools=_attached_tools(session, database.id),
        is_stale=_is_stale(database, versions),
    )


def find_or_create_database(session: Session, definition: DatabaseCreate) -> Database:
    """The database a tool ref names, created when it does not exist yet.

    A database's definition is editable, so importing a tool that carries an
    existing database's definition reuses it instead of failing or overwriting
    the template.
    """
    name = clean_name(definition.name)
    existing = session.exec(select(Database).where(Database.name == name)).first()
    if existing is not None:
        return existing
    return _add_database(
        session,
        definition,
        name=name,
        install_vars=_stored_install_vars(
            [InstallVar.model_validate(var) for var in (definition.install_vars or [])]
        ),
    )


def find_or_create_version(
    session: Session,
    database: Database,
    label: str,
    *,
    install_command: str | None = None,
    install_vars: list[InstallVar] | None = None,
) -> DatabaseVersion:
    """The named version, created uninstalled when it does not exist.

    Used by a portable tool config: it declares the version it was built
    against, and importing it recreates that version's definition without
    running a download.
    """
    version_label = _clean_version_label(label)
    existing = session.exec(
        select(DatabaseVersion).where(
            DatabaseVersion.database_id == database.id,
            DatabaseVersion.version == version_label,
        )
    ).first()
    if existing is not None:
        return existing
    variables = (
        install_vars
        if install_vars is not None
        else [InstallVar.model_validate(var) for var in (database.install_vars or [])]
    )
    return _add_version(
        session,
        database,
        version=version_label,
        install_command=(install_command or database.install_command).strip(),
        size_bytes=database.size_bytes,
        install_vars=_stored_install_vars(variables, database.install_vars),
    )


def _add_database(
    session: Session,
    database_in: DatabaseCreate,
    *,
    name: str,
    install_vars: list[dict[str, Any]],
) -> Database:
    database = Database(
        **database_in.model_dump(
            exclude={"name", "install_vars"},
        ),
        name=name,
        install_vars=install_vars,
    )
    session.add(database)
    session.flush()
    return database


def _add_version(
    session: Session,
    database: Database,
    *,
    version: str,
    install_command: str,
    size_bytes: int | None,
    install_vars: list[dict[str, Any]],
) -> DatabaseVersion:
    version_row = DatabaseVersion(
        database_id=database.id,
        version=version,
        install_command=install_command,
        size_bytes=size_bytes,
        install_vars=install_vars,
        definition_hash="",
        status=DatabaseStatus.uninstalled,
    )
    version_row.definition_hash = database_service.definition_hash(version_row)
    session.add(version_row)
    session.flush()
    return version_row


@router.get("/", response_model=list[DatabasePublic])
def read_databases(session: SessionDep) -> Any:
    databases = session.exec(select(Database).order_by(Database.name)).all()
    return [_public(session, database) for database in databases]


@router.get("/{database_id}", response_model=DatabasePublic)
def read_database(database_id: uuid.UUID, session: SessionDep) -> Any:
    database = session.get(Database, database_id)
    if database is None:
        raise HTTPException(status_code=404, detail="Database not found")
    return _public(session, database)


@router.post("/", response_model=DatabasePublic)
def create_database(*, session: SessionDep, database_in: DatabaseCreate) -> Any:
    name = clean_name(database_in.name)
    command = (database_in.install_command or "").strip()
    if not command:
        raise HTTPException(status_code=400, detail="Install command cannot be empty")
    if session.exec(select(Database).where(Database.name == name)).first():
        raise HTTPException(status_code=409, detail=f"Database `{name}` already exists")
    database = _add_database(
        session,
        database_in,
        name=name,
        install_vars=_stored_install_vars(
            [InstallVar.model_validate(var) for var in (database_in.install_vars or [])]
        ),
    )
    session.commit()
    session.refresh(database)
    return _public(session, database)


@router.patch("/{database_id}", action="update", response_model=DatabasePublic)
def update_database(
    database_id: uuid.UUID,
    session: SessionDep,
    database_in: DatabaseUpdate,
) -> Any:
    """Edit the build template; existing versions keep their own snapshot."""
    database = session.get(Database, database_id)
    if database is None:
        raise HTTPException(status_code=404, detail="Database not found")

    data = database_in.model_dump(exclude_unset=True)
    if "install_command" in data:
        command = (data["install_command"] or "").strip()
        if not command:
            raise HTTPException(
                status_code=400, detail="Install command cannot be empty"
            )
        database.install_command = command
    if "description" in data:
        database.description = data["description"]
    if "size_bytes" in data:
        database.size_bytes = data["size_bytes"]
    if "versioning" in data and data["versioning"] is not None:
        database.versioning = Versioning(data["versioning"])
    if "update_interval_days" in data:
        database.update_interval_days = data["update_interval_days"]
    if "install_vars" in data:
        variables = [
            InstallVar.model_validate(var) for var in (data["install_vars"] or [])
        ]
        database.install_vars = _stored_install_vars(variables, database.install_vars)

    session.add(database)
    session.commit()
    session.refresh(database)
    return _public(session, database)


@router.post(
    "/{database_id}/versions",
    action="create",
    response_model=DatabaseVersionPublic,
)
async def create_database_version(
    database_id: uuid.UUID,
    session: SessionDep,
    version_in: DatabaseVersionCreate,
) -> Any:
    """Add a version, snapshotting the database template unless overridden.

    A rolling database gets a timestamp label when none is given. A pinned
    database needs the upstream label; the install command may be overridden
    for this version (the new tarball URL, for instance).
    """
    database = session.get(Database, database_id)
    if database is None:
        raise HTTPException(status_code=404, detail="Database not found")

    label = (version_in.version or "").strip()
    if label:
        label = _clean_version_label(label)
    elif database.versioning == Versioning.pinned:
        raise HTTPException(
            status_code=400,
            detail=(
                "This database pins upstream versions; give the version "
                "printed by the source"
            ),
        )
    else:
        label = _next_version(session, database.id)

    if session.exec(
        select(DatabaseVersion).where(
            DatabaseVersion.database_id == database.id,
            DatabaseVersion.version == label,
        )
    ).first():
        raise HTTPException(
            status_code=409,
            detail=f"Database `{database.name}` version `{label}` already exists",
        )

    command = (version_in.install_command or database.install_command).strip()
    if not command:
        raise HTTPException(status_code=400, detail="Install command cannot be empty")
    variables = (
        [InstallVar.model_validate(var) for var in version_in.install_vars]
        if version_in.install_vars is not None
        else [InstallVar.model_validate(var) for var in (database.install_vars or [])]
    )
    version = _add_version(
        session,
        database,
        version=label,
        install_command=command,
        size_bytes=(
            version_in.size_bytes
            if version_in.size_bytes is not None
            else database.size_bytes
        ),
        install_vars=_stored_install_vars(variables, database.install_vars),
    )
    session.commit()
    session.refresh(version)

    if version_in.install:
        await queue_install(session, version, _supplied_vars(version, version_in.vars))
        session.refresh(version)
    return version_public(version)


async def queue_install(
    session: Session,
    version: DatabaseVersion,
    supplied: dict[str, str],
) -> Message:
    """Write install secrets, mark the version queued and hand it to a worker."""
    if version.status == DatabaseStatus.installed:
        return Message(message="Database version is already installed")
    if version.status in {
        DatabaseStatus.install_queued,
        DatabaseStatus.installing,
    }:
        raise HTTPException(
            status_code=400, detail="Database version is already being installed"
        )

    secrets_path = database_service.write_install_secrets(supplied)
    version.status = DatabaseStatus.install_queued
    version.installation_log = "Install queued."
    session.add(version)
    session.commit()

    try:
        task = await install_task.kiq(
            version_id=version.id,
            secrets_path=str(secrets_path) if secrets_path else None,
        )
    except Exception as exc:  # noqa: BLE001 - surfaced to the caller
        if secrets_path is not None:
            secrets_path.unlink(missing_ok=True)
        version.status = DatabaseStatus.failed
        version.installation_log = f"Could not enqueue install: {exc}"
        session.add(version)
        session.commit()
        raise HTTPException(
            status_code=503, detail="Could not enqueue the database install"
        ) from exc
    return Message(message=f"Database install task {task.task_id} started")


@router.post(
    "/{database_id}/versions/{version_id}/install",
    action="update",
    response_model=Message,
)
async def install_database_version(
    database_id: uuid.UUID,
    version_id: uuid.UUID,
    session: SessionDep,
    payload: DataInstallRequest | None = None,
) -> Any:
    version = _version_or_404(session, database_id, version_id)
    supplied = _supplied_vars(version, payload.vars if payload else None)
    return await queue_install(session, version, supplied)


@router.post(
    "/{database_id}/versions/{version_id}/uninstall",
    action="update",
    response_model=Message,
)
def uninstall_database_version(
    database_id: uuid.UUID, version_id: uuid.UUID, session: SessionDep
) -> Any:
    """Remove a version's bytes; a rolling version is deleted entirely.

    A pinned version keeps its definition after uninstall, so the exact
    upstream snapshot can be installed again. A rolling version is a dated
    snapshot of whatever the command fetched: reinstalling it would fetch
    different bytes under the old label, so the row is removed. The next
    update creates a new snapshot.
    """
    database = session.get(Database, database_id)
    if database is None:
        raise HTTPException(status_code=404, detail="Database not found")
    version = _version_or_404(session, database_id, version_id)
    if version.status in {
        DatabaseStatus.install_queued,
        DatabaseStatus.installing,
    }:
        raise HTTPException(
            status_code=400, detail="Database version is being installed"
        )

    database_service.remove_version_artifact(version_id)
    if database.versioning == Versioning.rolling:
        session.delete(version)
        session.commit()
        return Message(
            message=(
                f"Database `{database.name}` v{version.version} "
                "uninstalled and deleted"
            )
        )

    if version.status == DatabaseStatus.uninstalled:
        return Message(message="Database version is not installed")

    version.status = DatabaseStatus.uninstalled
    version.path = None
    version.installed_at = None
    version.installed_size_bytes = None
    version.content_sha256 = None
    version.installation_log = "Uninstalled by an administrator."
    session.add(version)
    session.commit()
    return Message(message=f"Database `{database.name}` v{version.version} uninstalled")


@router.delete(
    "/{database_id}/versions/{version_id}",
    action="delete",
    response_model=Message,
)
def delete_database_version(
    database_id: uuid.UUID, version_id: uuid.UUID, session: SessionDep
) -> Any:
    """Delete a version that is not installed and not a tool's default."""
    version = _version_or_404(session, database_id, version_id)
    if version.status in {
        DatabaseStatus.install_queued,
        DatabaseStatus.installing,
    }:
        raise HTTPException(
            status_code=400, detail="Database version is being installed"
        )
    if version.status == DatabaseStatus.installed:
        raise HTTPException(
            status_code=409,
            detail="Uninstall the database version before deleting it",
        )
    pinned = session.exec(
        select(ToolDatabase).where(ToolDatabase.default_version_id == version.id)
    ).first()
    if pinned is not None:
        raise HTTPException(
            status_code=409,
            detail=(
                "A tool pins this version as its default; choose another "
                "default or delete the attachment first"
            ),
        )

    database_service.remove_version_artifact(version.id)
    session.delete(version)
    session.commit()
    return Message(message=f"Database version v{version.version} deleted")


@router.delete("/{database_id}", response_model=Message)
def delete_database(database_id: uuid.UUID, session: SessionDep) -> Any:
    """Delete a database no tool mounts and with no installed version."""
    database = session.get(Database, database_id)
    if database is None:
        raise HTTPException(status_code=404, detail="Database not found")
    versions = _versions(session, database.id)
    if any(
        version.status
        in {
            DatabaseStatus.installed,
            DatabaseStatus.install_queued,
            DatabaseStatus.installing,
        }
        for version in versions
    ):
        raise HTTPException(
            status_code=409,
            detail="Uninstall the database's versions before deleting it",
        )
    attachments = session.exec(
        select(ToolDatabase).where(ToolDatabase.database_id == database_id)
    ).all()
    if attachments:
        raise HTTPException(
            status_code=409,
            detail=f"Detach the database from {len(attachments)} tool(s) first",
        )

    # The version rows cascade with the database; only their bytes need
    # removing first.
    for version in versions:
        database_service.remove_version_artifact(version.id)
    session.delete(database)
    session.commit()
    return Message(message=f"Database `{database.name}` deleted")


def _version_or_404(
    session: Session, database_id: uuid.UUID, version_id: uuid.UUID
) -> DatabaseVersion:
    version = session.get(DatabaseVersion, version_id)
    if version is None or version.database_id != database_id:
        raise HTTPException(status_code=404, detail="Database version not found")
    return version
