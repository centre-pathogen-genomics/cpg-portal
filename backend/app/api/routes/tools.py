import json
import uuid
from enum import StrEnum
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Query, Request, Response
from jinja2 import Environment as JinjaEnvironment
from jinja2 import TemplateSyntaxError, meta
from sqlalchemy import desc, or_, update
from sqlmodel import Session, col, delete, func, select

from app import databases as data_service
from app.api.deps import CurrentUser, CurrentUserOrAnonymous, SessionDep
from app.api.permission_router import PermissionAPIRouter
from app.api.routes.databases import (
    clean_mount_name,
    find_or_create_database,
    find_or_create_version,
    queue_install,
    version_public,
)
from app.api.routes.runner import PLATFORM_IMAGE_ARCH
from app.conda import CondaEnvManger, environment_policy_problems
from app.core.config import settings
from app.core.urls import public_base_url
from app.models import (
    CondaEnv,
    Database,
    DatabaseCreate,
    DatabaseVersion,
    DatabaseVersionPublic,
    Message,
    Tool,
    ToolCreate,
    ToolDatabase,
    ToolDatabaseAttach,
    ToolDatabasePublic,
    ToolDatabaseRef,
    ToolDatabaseUpdate,
    ToolPublic,
    ToolsPublic,
    ToolStatus,
    ToolUpdate,
    UserFavouriteToolsLink,
)
from app.run_spec import sanitise_shell_input
from app.tasks import install_tool as install_tool_task
from app.tasks import uninstall_tool as uninstall_tool_task
from app.tasks import update_tool as update_tool_task

router = PermissionAPIRouter(resource="tools")

# Enabled tools stay visible while their environment is being installed or
# updated: runs for them queue up and start once the tool is ready.
VISIBLE_TOOL_STATUSES = (
    ToolStatus.installed,
    ToolStatus.install_queued,
    ToolStatus.installing,
    ToolStatus.update_queued,
    ToolStatus.updating,
    ToolStatus.uninstalled,
    ToolStatus.failed,
)


class ToolsOrderBy(StrEnum):
    created_at = "created_at"
    run_count = "run_count"


@router.get("/", public=True, response_model=ToolsPublic)
def read_tools(
    session: SessionDep,
    current_user: CurrentUserOrAnonymous,
    skip: int = 0,
    limit: int = 100,
    order_by: ToolsOrderBy = ToolsOrderBy.run_count,
    show_favourites: bool = False,
    search: str = None,
) -> Any:
    """
    Retrieve tools with a favourited status for the current user.

    One row per tool name, so a stack of versions lists once: the version the
    plain name path serves (the default), or else the earliest one this user
    can see. Runs belong to a version, so the run count of a name is the total
    across its versions: a fresh version does not fall off the popular list.
    """
    filters: list[Any] = []
    # Apply enabled filter for non-superusers
    if current_user is None or not current_user.is_superuser:
        filters.extend([Tool.enabled, Tool.status.in_(VISIBLE_TOOL_STATUSES)])

    if show_favourites and current_user is not None:
        filters.append(
            Tool.id.in_(
                select(UserFavouriteToolsLink.tool_id).where(
                    UserFavouriteToolsLink.user_id == current_user.id
                )
            )
        )

    if search:
        search_lower = search.strip().lower()

        # Build your overall query.
        filters.append(
            or_(
                func.lower(Tool.name).contains(search_lower),
                func.lower(Tool.description).contains(search_lower),
                Tool.tags.contains([search]),  # tags must be exact match
            )
        )

    # The row that stands for a name: its default version when that one is
    # visible, else the version created first.
    one_per_name = (
        select(Tool.id)
        .where(*filters)
        .distinct(func.lower(Tool.name))
        .order_by(
            func.lower(Tool.name),
            Tool.is_default.desc(),
            Tool.created_at.asc(),
        )
        .subquery()
    )
    count = session.exec(select(func.count()).select_from(one_per_name)).one()

    # A run is counted against the version that ran, so the total a name is
    # ranked and labelled by sums every version of that name.
    name_run_counts = (
        select(
            func.lower(Tool.name).label("name"),
            func.coalesce(func.sum(Tool.run_count), 0).label("run_count"),
        )
        .group_by(func.lower(Tool.name))
        .subquery()
    )
    order_column = (
        name_run_counts.c.run_count
        if order_by == ToolsOrderBy.run_count
        else Tool.created_at
    )

    result: list[tuple[Tool, int, uuid.UUID | None]]
    if current_user is None:
        # If the user is anonymous, we don't need to join with UserFavouriteToolsLink
        result = [
            (tool, run_count, None)
            for tool, run_count in session.exec(
                select(Tool, name_run_counts.c.run_count)
                .join(
                    name_run_counts,
                    name_run_counts.c.name == func.lower(Tool.name),
                )
                .where(Tool.id.in_(select(one_per_name.c.id)))
                .order_by(order_column.desc(), Tool.name.asc())
                .offset(skip)
                .limit(limit)
            ).all()
        ]
    else:
        rows = session.exec(
            select(
                Tool,
                name_run_counts.c.run_count,
                UserFavouriteToolsLink.tool_id.label("favourited_tool_id"),
            )
            .join(
                name_run_counts,
                name_run_counts.c.name == func.lower(Tool.name),
            )
            .join(
                UserFavouriteToolsLink,
                (UserFavouriteToolsLink.tool_id == Tool.id)
                & (UserFavouriteToolsLink.user_id == current_user.id),
                isouter=True,  # LEFT JOIN to include all tools
            )
            .where(Tool.id.in_(select(one_per_name.c.id)))
            .order_by(order_column.desc(), Tool.name.asc())
            .offset(skip)
            .limit(limit)
        ).all()
        result = [
            (tool, run_count, favourited_tool_id)
            for tool, run_count, favourited_tool_id in rows
        ]

    # Process results
    tools_with_favourite_status = []
    for tool, run_count, favourited_tool_id in result:
        tool_public = ToolPublic.from_orm(tool)
        tool_public.favourited = favourited_tool_id is not None
        tool_public.run_count = run_count
        tools_with_favourite_status.append(tool_public)

    return ToolsPublic(data=tools_with_favourite_status, count=count)


def read_tool_with_favourite(
    session: SessionDep,
    current_user: CurrentUserOrAnonymous,
    *,
    tool_id: uuid.UUID | None = None,
    name: str | None = None,
    version: str | None = None,
) -> select:
    """
    Build the tool query based on the current user and show_favourites flag.

    Looking a tool up by name picks one of its versions: the one asked for, or
    the default of the stack when none is named.
    """
    if (tool_id and name) or (not tool_id and not name):
        raise ValueError("Either tool_id or name must be provided")
    if current_user is None:
        # If the user is anonymous, we don't need to join with UserFavouriteToolsLink
        query = select(Tool).where(Tool.enabled, Tool.status.in_(VISIBLE_TOOL_STATUSES))
        if tool_id:
            query = query.where(Tool.id == tool_id)
        elif name:
            query = query.where(func.lower(Tool.name) == name.lower())
            query = query.where(
                Tool.version == version if version is not None else Tool.is_default
            )
        tool = session.exec(query).first()
        if tool is None:
            # A tool that is disabled, or not one a visitor may see, reads as
            # missing rather than as a server error.
            raise HTTPException(status_code=404, detail="Tool not found")
        return _tool_public(session, tool, include_definition=False)
    query = select(
        Tool, UserFavouriteToolsLink.tool_id.label("favourited_tool_id")
    ).join(
        UserFavouriteToolsLink,
        (UserFavouriteToolsLink.tool_id == Tool.id)
        & (UserFavouriteToolsLink.user_id == current_user.id),
        isouter=True,  # LEFT JOIN to include all tools
    )
    if tool_id:
        query = query.where(Tool.id == tool_id)
    elif name:
        query = query.where(func.lower(Tool.name) == name.lower())
        query = query.where(
            Tool.version == version if version is not None else Tool.is_default
        )
    if not current_user.is_superuser:
        query = query.where(Tool.enabled, Tool.status.in_(VISIBLE_TOOL_STATUSES))
    result = session.exec(query).first()
    if not result:
        raise HTTPException(status_code=404, detail="Tool not found")
    tool, favourited_tool_id = result
    if not current_user.is_superuser and (
        not tool.enabled or tool.status not in VISIBLE_TOOL_STATUSES
    ):
        raise HTTPException(status_code=403, detail="Tool is disabled")
    return _tool_public(
        session,
        tool,
        favourited=favourited_tool_id is not None,
        include_definition=bool(current_user and current_user.is_superuser),
    )


@router.get("/name/{tool_name}", public=True, response_model=ToolPublic)
def read_tool_by_name(
    *,
    session: SessionDep,
    current_user: CurrentUserOrAnonymous,
    tool_name: str,
    version: str | None = Query(
        None, description="Version to load, defaulting to the stack's default"
    ),
) -> Any:
    """
    Retrieve a tool by name, one of its versions.

    Without a version the default of that name is returned, so `/tools/<name>`
    keeps working.
    """
    # Query the tool by name
    tool_public = read_tool_with_favourite(
        session, current_user, name=tool_name, version=version
    )
    return tool_public


@router.get("/name/{tool_name}/versions", public=True, response_model=list[ToolPublic])
def read_tool_versions(
    *,
    session: SessionDep,
    current_user: CurrentUserOrAnonymous,
    tool_name: str,
) -> Any:
    """
    List every version of a tool name, in the stack's order.

    Follows the same visibility rule as the single-tool reads: superusers see
    the whole stack, everyone else only the enabled versions.
    """
    query = select(Tool).where(func.lower(Tool.name) == tool_name.lower())
    if current_user is None or not current_user.is_superuser:
        query = query.where(Tool.enabled, Tool.status.in_(VISIBLE_TOOL_STATUSES))
    # A manual order first, then whatever was created earlier, which suits
    # versions that are git commit hashes.
    query = query.order_by(Tool.version_sort.asc().nulls_last(), Tool.created_at.asc())
    tools = session.exec(query).all()
    if not tools:
        raise HTTPException(status_code=404, detail="Tool not found")
    include_definition = bool(current_user and current_user.is_superuser)
    return [
        _tool_public(session, tool, include_definition=include_definition)
        for tool in tools
    ]


def _tool_databases_public(
    session: Session,
    tool_id: uuid.UUID,
    *,
    include_log: bool = False,
    include_definition: bool = False,
) -> list[ToolDatabasePublic]:
    attachments = session.exec(
        select(ToolDatabase)
        .where(ToolDatabase.tool_id == tool_id)
        .order_by(ToolDatabase.name)
    ).all()
    rows: list[ToolDatabasePublic] = []
    for attachment in attachments:
        database = session.get(Database, attachment.database_id)
        if database is None:
            continue
        versions = session.exec(
            select(DatabaseVersion)
            .where(DatabaseVersion.database_id == database.id)
            .order_by(desc(DatabaseVersion.created_at))
        ).all()
        resolved = data_service.resolved_version(session, attachment)
        pinned = (
            session.get(DatabaseVersion, attachment.default_version_id)
            if attachment.default_version_id is not None
            else None
        )
        public_versions: list[DatabaseVersionPublic] = []
        for version in versions:
            item = version_public(version)
            if not include_log:
                item.installation_log = None
            public_versions.append(item)
        rows.append(
            ToolDatabasePublic(
                name=attachment.name,
                database_id=database.id,
                database_name=database.name,
                description=database.description,
                required=attachment.required,
                default_version_id=attachment.default_version_id,
                resolved_version_id=resolved.id if resolved is not None else None,
                versions=public_versions,
                database=(
                    DatabaseCreate(
                        name=database.name,
                        description=database.description,
                        install_command=database.install_command,
                        size_bytes=database.size_bytes,
                        install_vars=data_service.public_install_vars(
                            database.install_vars
                        ),
                        versioning=database.versioning,
                        update_interval_days=database.update_interval_days,
                    )
                    if include_definition
                    else None
                ),
                default_version=pinned.version if pinned is not None else None,
            )
        )
    return rows


def _tool_public(
    session: Session,
    tool: Tool,
    *,
    favourited: bool = False,
    include_definition: bool = False,
) -> ToolPublic:
    """A tool with its attached databases, for every read and write response.

    ``include_definition`` adds each database's build template, so a maintainer
    can take the response to another portal and recreate the tool there.
    """
    public = ToolPublic.from_orm(tool)
    public.favourited = favourited
    public.data = _tool_databases_public(
        session, tool.id, include_definition=include_definition
    )
    return public


def _attachment(session: Session, tool_id: uuid.UUID, name: str) -> ToolDatabase | None:
    return session.exec(
        select(ToolDatabase).where(
            ToolDatabase.tool_id == tool_id, ToolDatabase.name == name
        )
    ).first()


def _resolve_data_ref(
    session: Session, ref: ToolDatabaseRef
) -> tuple[Database, DatabaseVersion | None]:
    """The database a ref names, and the version it pins when it names one."""
    if (ref.database_id is None) == (ref.database is None):
        raise HTTPException(
            status_code=400,
            detail="Attach a database by `database_id` or by `database`, not both",
        )
    if ref.database_id is not None:
        database = session.get(Database, ref.database_id)
        if database is None:
            raise HTTPException(status_code=404, detail="Database not found")
    else:
        assert ref.database is not None
        database = find_or_create_database(session, ref.database)

    pinned: DatabaseVersion | None = None
    if ref.default_version:
        if ref.database is not None:
            # A carried definition can recreate the version it was built
            # against; it is not installed until an administrator does that.
            pinned = find_or_create_version(
                session,
                database,
                ref.default_version,
                install_command=ref.database.install_command,
                install_vars=ref.database.install_vars,
            )
        else:
            pinned = session.exec(
                select(DatabaseVersion).where(
                    DatabaseVersion.database_id == database.id,
                    DatabaseVersion.version == ref.default_version,
                )
            ).first()
            if pinned is None:
                raise HTTPException(
                    status_code=404, detail="Database version not found"
                )
    return database, pinned


def _apply_tool_data(session: Session, tool: Tool, refs: list[ToolDatabaseRef]) -> None:
    """Attach every ref, creating any database definition that does not exist."""
    for ref in refs:
        name = clean_mount_name(ref.name)
        database, pinned = _resolve_data_ref(session, ref)
        existing = _attachment(session, tool.id, name)
        if existing is None:
            existing = ToolDatabase(
                tool_id=tool.id,
                name=name,
                database_id=database.id,
                required=ref.required,
                default_version_id=pinned.id if pinned is not None else None,
            )
            session.add(existing)
        else:
            if existing.database_id != database.id:
                # A different database under the same mount name starts
                # without a pin: the old version belongs to the old database.
                existing.database_id = database.id
                existing.default_version_id = None
            existing.required = ref.required
            if pinned is not None:
                existing.default_version_id = pinned.id
            session.add(existing)
        session.flush()


@router.get(
    "/{tool_id}/databases",
    public=True,
    response_model=list[ToolDatabasePublic],
)
def read_tool_databases(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
    current_user: CurrentUserOrAnonymous = None,
) -> Any:
    """The databases this tool mounts and whether a version is installed."""
    if session.get(Tool, tool_id) is None:
        raise HTTPException(status_code=404, detail="Tool not found")
    is_superuser = bool(current_user and current_user.is_superuser)
    return _tool_databases_public(
        session,
        tool_id,
        include_log=is_superuser,
        include_definition=is_superuser,
    )


@router.post("/{tool_id}/databases", action="update", response_model=Message)
def attach_tool_database(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
    attachment: ToolDatabaseAttach,
) -> Any:
    """Attach a database under a mount name, optionally pinning a version.

    Attaching the same name again updates it. Without a pinned default, runs
    use the newest installed version, so a new snapshot rolls out as soon as it
    is installed.
    """
    tool = session.get(Tool, tool_id)
    if tool is None:
        raise HTTPException(status_code=404, detail="Tool not found")
    name = clean_mount_name(attachment.name)
    database = session.get(Database, attachment.database_id)
    if database is None:
        raise HTTPException(status_code=404, detail="Database not found")
    pinned = None
    if attachment.default_version_id is not None:
        pinned = session.get(DatabaseVersion, attachment.default_version_id)
        if pinned is None or pinned.database_id != database.id:
            raise HTTPException(
                status_code=400,
                detail="The default version does not belong to this database",
            )

    existing = _attachment(session, tool_id, name)
    if existing is None:
        existing = ToolDatabase(
            tool_id=tool_id,
            name=name,
            database_id=database.id,
            required=attachment.required,
            default_version_id=pinned.id if pinned is not None else None,
        )
        session.add(existing)
    else:
        existing.database_id = database.id
        existing.required = attachment.required
        existing.default_version_id = pinned.id if pinned is not None else None
        session.add(existing)
    session.flush()
    _validate_database_command(tool.command, _database_mount_count(session, tool.id))
    session.commit()
    return Message(message=f"Database `{database.name}` attached as `{name}`")


@router.patch("/{tool_id}/databases/{name}", action="update", response_model=Message)
def update_tool_database(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
    name: str,
    attachment_in: ToolDatabaseUpdate,
) -> Any:
    """Change whether a database is required or which version it pins."""
    existing = _attachment(session, tool_id, name)
    if existing is None:
        raise HTTPException(status_code=404, detail="Tool database not found")
    data = attachment_in.model_dump(exclude_unset=True)
    if "required" in data and data["required"] is not None:
        existing.required = bool(data["required"])
    if "default_version_id" in data:
        version_id = data["default_version_id"]
        if version_id is not None:
            version = session.get(DatabaseVersion, version_id)
            if version is None or version.database_id != existing.database_id:
                raise HTTPException(
                    status_code=400,
                    detail="The default version does not belong to this database",
                )
        existing.default_version_id = version_id
    session.add(existing)
    session.commit()
    return Message(message=f"Database `{name}` updated")


@router.post("/{tool_id}/databases/install", action="update", response_model=Message)
async def install_tool_databases(*, session: SessionDep, tool_id: uuid.UUID) -> Any:
    """Install the version each attachment would use, when none is installed.

    One button for the common case: a tool that is installed but whose database
    was uninstalled, failed, or never built. A database with no version at all
    is skipped; an administrator adds its first version in Admin > Databases.
    """
    tool = session.get(Tool, tool_id)
    if tool is None:
        raise HTTPException(status_code=404, detail="Tool not found")

    queued = 0
    for version in data_service.versions_to_install(session, tool):
        try:
            await queue_install(session, version, {})
            queued += 1
        except HTTPException:
            # The version keeps the failure in its status and log; the other
            # databases still get their install.
            continue

    if queued == 0:
        return Message(message="No databases to install")
    noun = "database" if queued == 1 else "databases"
    return Message(message=f"Queued {queued} {noun} for install")


@router.delete("/{tool_id}/databases/{name}", action="delete", response_model=Message)
def detach_tool_database(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
    name: str,
) -> Any:
    existing = _attachment(session, tool_id, name)
    if existing is None:
        raise HTTPException(status_code=404, detail="Tool database not found")
    session.delete(existing)
    session.commit()
    return Message(message=f"Database `{name}` detached from the tool")


# The router that serves the app owns the platform-to-runtime architecture map.
PACK_PLATFORMS = tuple(PLATFORM_IMAGE_ARCH)

# A tool pack is one JSON document holding the files the app keeps for a tool.
# It is small because the app itself is downloaded once, per platform, and
# shared by every tool.
PACK_MEDIA_TYPE = "application/json"

PACK_README_TEMPLATE = """CPG Runner pack for {name} {version}
Open this file with CPG Runner, or drop it on the window, to add the tool.
The first run downloads the Linux runtime and builds the tool's environment,
which can take a few minutes. Input files stay on this computer; outputs go to
the folder chosen in Run settings.
Tools that read the portal reference database (/DB) are not supported.
"""


def _pack_tool_config(tool: ToolPublic) -> dict[str, Any]:
    """What the app needs to know about the tool, as `tool.json`."""
    return {
        "schema_version": 1,
        "tool": {
            "id": str(tool.id),
            "name": tool.name,
            "version": tool.version,
            "description": tool.description,
            "explanation_of_results_markdown": tool.explanation_of_results_markdown,
            "command": tool.command,
            "params": [param.model_dump(mode="json") for param in tool.params or []],
            "targets": [
                target.model_dump(mode="json") for target in tool.targets or []
            ],
            "timeline": [step.model_dump(mode="json") for step in tool.timeline or []],
            "setup_files": [
                setup_file.model_dump(mode="json")
                for setup_file in tool.setup_files or []
            ],
            "post_install": tool.post_install,
            # What the desktop app shows about the tool: its picture, links and
            # badges, the same as the portal's own header.
            "image": tool.image,
            "url": tool.url,
            "docs_url": tool.docs_url,
            "paper_doi": tool.paper_doi,
            "license": tool.license,
            "github_repo": tool.github_repo,
            "tags": tool.tags or [],
            "badges": [badge.model_dump(mode="json") for badge in tool.badges or []],
            "min_cpus": tool.min_cpus,
            "max_cpus": tool.max_cpus,
            "default_cpus": tool.default_cpus,
        },
    }


def _pack_data(session: Session, tool: ToolPublic) -> list[dict[str, Any]]:
    """The reference databases the tool mounts, as definitions.

    A pack carries what to install, never the bytes: the app resolves and
    installs the database itself, exactly like the portal would.
    """
    entries: list[dict[str, Any]] = []
    for row in _tool_databases_public(session, tool.id, include_definition=True):
        if row.database is None:
            continue
        # A rolling database's versions are portal artifacts, not definitions:
        # the runner fetches current data and dates it locally, so sending the
        # portal's snapshot labels would only offer bytes it cannot use.
        rolling = str(row.database.versioning) == "rolling"
        versions = (
            []
            if rolling
            else [
                {
                    "version": version.version,
                    "install_command": version.install_command,
                    "install_vars": [
                        var.model_dump(mode="json")
                        for var in version.install_vars or []
                    ],
                    "size_bytes": version.size_bytes,
                }
                for version in row.versions
            ]
        )
        default_version = None if rolling else row.default_version
        if (
            not rolling
            and default_version is None
            and row.resolved_version_id is not None
        ):
            default_version = next(
                (
                    version.version
                    for version in row.versions
                    if version.id == row.resolved_version_id
                ),
                None,
            )
        if not rolling and default_version is None and row.versions:
            default_version = row.versions[0].version
        entries.append(
            {
                "mount_name": row.name,
                "required": row.required,
                "default_version": default_version,
                "database": {
                    "name": row.database.name,
                    "description": row.database.description,
                    "versioning": str(row.database.versioning),
                    "install_command": row.database.install_command,
                    "size_bytes": row.database.size_bytes,
                    "install_vars": [
                        var.model_dump(mode="json")
                        for var in row.database.install_vars or []
                    ],
                },
                "versions": versions,
            }
        )
    return entries


def _pack_environment(tool: ToolPublic) -> str | None:
    """The conda environment of the tool, as `environment.yml`."""
    if tool.conda_env is None:
        return None
    # The manager is the portal's own renderer, so the app installs exactly the
    # environment the portal would. It only formats YAML, nothing else.
    manager = CondaEnvManger(
        path=Path("/conda") / str(tool.id),
        env_dict=tool.conda_env.model_dump(),
        version=tool.version,
    )
    return manager.env_yaml_str


@router.get("/name/{tool_name}/runner-pack", public=True)
def download_runner_pack(
    *,
    request: Request,
    session: SessionDep,
    current_user: CurrentUserOrAnonymous,
    tool_name: str,
    platform: str = Query(description=f"One of {', '.join(PACK_PLATFORMS)}"),
    version: str | None = Query(
        None, description="Version to pack, defaulting to the stack's default"
    ),
) -> Response:
    """Download one tool as a small pack the desktop app imports.

    Public: the app that opens a pack has no portal session, and a pack is the
    tool's configuration, which the tool pages show anyway. The portal still
    hides the feature unless the account holds `runner:download`. The app
    itself is `GET /runner/app/<platform>`, downloaded once and shared by every
    tool, so a pack holds configuration only - a few kilobytes instead of a
    170 MB application per tool.
    """
    if platform not in PLATFORM_IMAGE_ARCH:
        raise HTTPException(status_code=400, detail=f"Unknown platform: {platform}")

    tool = read_tool_with_favourite(
        session, current_user, name=tool_name, version=version
    )
    # Anonymous lookups hand back the row, signed-in ones a validated model.
    if not isinstance(tool, ToolPublic):
        tool = ToolPublic.model_validate(tool)
    docker_arch = PLATFORM_IMAGE_ARCH[platform]
    runtime_dir = Path(settings.RUNNER_ARTIFACTS_PATH) / "runtime"
    rootfs_sha = runtime_dir / f"{docker_arch}.rootfs.tar.gz.sha256"
    if not rootfs_sha.is_file():
        raise HTTPException(
            status_code=503, detail="Runner artifacts are not configured"
        )

    base_url = public_base_url(request)
    runner = {
        "schema_version": 2,
        "platform": platform,
        "docker_arch": docker_arch,
        "runtime": {
            "arch": docker_arch,
            "tag": settings.RUNNER_ROOTFS_TAG,
            "url": f"{base_url}/api/v1/runner/runtime-rootfs/{docker_arch}",
            "sha256": rootfs_sha.read_text().strip().lower(),
        },
        "tool_name": tool.name,
        "network": str(tool.network),
    }
    image_sha = runtime_dir / f"{docker_arch}.tar.sha256"
    if image_sha.is_file():
        runner["runtime_image"] = {
            "tag": settings.RUNNER_RUNTIME_TAG,
            "url": f"{base_url}/api/v1/runner/runtime-image/{docker_arch}",
            "sha256": image_sha.read_text().strip().lower(),
        }

    pack = {
        "schema_version": 1,
        "tool": _pack_tool_config(tool),
        "runner": runner,
        "environment_yml": _pack_environment(tool),
        "data": _pack_data(session, tool),
        "readme": PACK_README_TEMPLATE.format(
            name=tool.name, version=tool.version or ""
        ),
    }

    file_name = (
        f"{sanitise_shell_input(tool.name)}-"
        f"{sanitise_shell_input(tool.version or 'latest')}.cpgpack"
    )
    return Response(
        content=json.dumps(pack, indent=2),
        media_type=PACK_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )


@router.get("/{tool_id}", public=True, response_model=ToolPublic)
def read_tool(
    *, session: SessionDep, current_user: CurrentUserOrAnonymous, tool_id: uuid.UUID
) -> Any:
    """
    Retrieve tool by ID with favourited status.
    """
    # Query to retrieve the tool along with the favourited status
    tool_public = read_tool_with_favourite(session, current_user, tool_id=tool_id)
    return tool_public


@router.post("/{tool_id}/favourite", action="favourite", response_model=Message)
def favourite_tool(
    tool_id: uuid.UUID, session: SessionDep, current_user: CurrentUser
) -> Any:
    """
    Add a tool to the current user's favourites.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    # Check if already favorited
    exists = session.exec(
        select(UserFavouriteToolsLink.tool_id)
        .where(UserFavouriteToolsLink.user_id == current_user.id)
        .where(UserFavouriteToolsLink.tool_id == tool_id)
    ).first()
    if exists:
        raise HTTPException(status_code=400, detail="Tool already favorited")
    # Add to favourites
    tool.favourited_by.append(current_user)
    tool.favourited_count += 1
    session.add(tool)
    session.commit()
    return Message(message="Tool favourited successfully")


@router.delete("/{tool_id}/favourite", action="favourite", response_model=Message)
def unfavourite_tool(
    tool_id: uuid.UUID, session: SessionDep, current_user: CurrentUser
) -> Any:
    """
    Remove a tool from the current user's favourites.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    # Check if already favorited
    exists = session.exec(
        select(UserFavouriteToolsLink.tool_id)
        .where(UserFavouriteToolsLink.user_id == current_user.id)
        .where(UserFavouriteToolsLink.tool_id == tool_id)
    ).first()
    if not exists:
        raise HTTPException(status_code=400, detail="Tool not favorited")
    # Remove from favourites
    tool.favourited_by.remove(current_user)
    tool.favourited_count -= 1
    session.add(tool)
    session.commit()
    return Message(message="Tool removed from favourites successfully")


def conda_env_problems(conda_env: CondaEnv | dict | None) -> list[str]:
    """What in a tool's conda environment the install policy refuses."""
    if conda_env is None:
        return []
    if isinstance(conda_env, CondaEnv):
        conda_env = conda_env.model_dump()
    return environment_policy_problems(
        conda_env,
        allowed_channels=settings.CONDA_ALLOWED_CHANNELS,
        allowed_git_sources=settings.PIP_ALLOWED_GIT_SOURCES,
    )


def _validate_conda_env(conda_env: CondaEnv | dict | None) -> None:
    if problems := conda_env_problems(conda_env):
        raise HTTPException(status_code=422, detail="; ".join(problems))


def _validate_cpus(
    min_cpus: int, max_cpus: int | None, default_cpus: int | None
) -> None:
    """Runs pick min_cpus..max_cpus CPUs: a missing maximum means the user's
    own limit, a missing default means the tool's minimum."""
    if min_cpus < 1:
        raise HTTPException(
            status_code=422,
            detail="CPUs must satisfy 1 <= min_cpus",
        )
    if max_cpus is not None and max_cpus < min_cpus:
        raise HTTPException(
            status_code=422,
            detail="CPUs must satisfy min_cpus <= max_cpus",
        )
    if default_cpus is not None and default_cpus < min_cpus:
        raise HTTPException(
            status_code=422,
            detail="CPUs must satisfy min_cpus <= default_cpus",
        )
    if max_cpus is not None and default_cpus is not None and default_cpus > max_cpus:
        raise HTTPException(
            status_code=422,
            detail="CPUs must satisfy default_cpus <= max_cpus",
        )


# Command templates get these from the run's selected data, not from a
# parameter; a parameter with the same name would be silently overridden.
RESERVED_PARAM_NAMES = {"database", "databases"}


def _validate_param_names(params) -> None:
    for param in params or []:
        name = (
            param.name
            if hasattr(param, "name")
            else param.get("name")
            if isinstance(param, dict)
            else None
        )
        if name in RESERVED_PARAM_NAMES:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Parameter name `{name}` is reserved for the run's "
                    "selected database"
                ),
            )


def _database_mount_count(session: Session, tool_id: uuid.UUID) -> int:
    return len(
        session.exec(select(ToolDatabase).where(ToolDatabase.tool_id == tool_id)).all()
    )


def _validate_database_command(command: str | None, count: int) -> None:
    """Reject a command that `database` cannot satisfy.

    With two or more mounted databases ``database`` is undefined at run time;
    the command must address them by name with ``databases['name']``. That is
    a tool-configuration mistake, so it is reported when the tool is saved,
    not when a user tries to run it.
    """
    if count < 2 or not command:
        return
    try:
        variables = meta.find_undeclared_variables(JinjaEnvironment().parse(command))
    except TemplateSyntaxError:
        # The command's syntax is surfaced when it is rendered; a broken
        # template is not this check's concern.
        return
    if "database" in variables:
        raise HTTPException(
            status_code=400,
            detail=(
                "The command uses `database`, but this tool mounts "
                f"{count} databases; use `databases['name']`"
            ),
        )


def _tool_name_taken(
    session: Session, name: str, version: str, exclude_id: uuid.UUID | None = None
) -> bool:
    """Whether another tool already has this name and version."""
    query = select(Tool).where(Tool.name == name, Tool.version == version)
    if exclude_id is not None:
        query = query.where(Tool.id != exclude_id)
    return session.exec(query).first() is not None


def _set_tool_default(session: Session, tool: Tool, is_default: bool) -> None:
    """
    Keep exactly one default version per name.

    Asking for the default clears it on the others; asking to clear it leaves
    whatever the stack has, and the first version of a fresh name becomes the
    default so `/tools/<name>` always finds one.
    """
    if is_default:
        session.exec(
            update(Tool)
            .where(Tool.name == tool.name, col(Tool.id) != tool.id)
            .values(is_default=False)
        )
        tool.is_default = True
        return
    others = session.exec(
        select(Tool).where(Tool.name == tool.name, col(Tool.id) != tool.id)
    ).first()
    if others is None:
        # The only version of this name stays the default, or `/tools/<name>`
        # would find nothing.
        tool.is_default = True


@router.post("/", response_model=ToolPublic)
def create_tool(
    *,
    session: SessionDep,
    tool_in: ToolCreate,
) -> Any:
    """
    Create new tool along with its params.
    """
    _validate_cpus(tool_in.min_cpus, tool_in.max_cpus, tool_in.default_cpus)
    _validate_param_names(tool_in.params)
    _validate_conda_env(tool_in.conda_env)
    if _tool_name_taken(session, tool_in.name, tool_in.version or ""):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Tool `{tool_in.name}` already has a version `{tool_in.version or ''}`"
            ),
        )
    # The JSON columns keep plain dicts, so the validated models are dumped
    # instead of passed on: a `Param` model is not JSON serialisable for the
    # database. Attachments are their own table, applied below.
    tool_data = tool_in.model_dump(exclude={"data"})
    tool_data["version"] = tool_in.version or ""
    tool = Tool(**tool_data)
    session.add(tool)
    if tool_in.data:
        _apply_tool_data(session, tool, tool_in.data)
    _validate_database_command(tool_in.command, _database_mount_count(session, tool.id))
    _set_tool_default(session, tool, tool_in.is_default or False)
    session.commit()
    session.refresh(tool)

    return _tool_public(session, tool, include_definition=True)


@router.post("/{tool_id}/versions", action="create", response_model=ToolPublic)
def create_tool_version(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
    version: str = Query(..., description="Version to add to the stack"),
) -> Any:
    """
    Add a version of a tool.

    A copy of the tool under the same name with the new version, disabled and
    not installed, ready to be edited.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    new_version = version.strip()
    if not new_version:
        raise HTTPException(status_code=400, detail="A version is required")
    if _tool_name_taken(session, tool.name, new_version):
        raise HTTPException(
            status_code=400,
            detail=f"Tool `{tool.name}` already has a version `{new_version}`",
        )
    # Everything that describes the tool is copied; what belongs to this
    # particular row (ids, counts, install state, the default flag) is not.
    copy_data = tool.model_dump(
        exclude={
            "id",
            "created_at",
            "status",
            "installation_log",
            "conda_env_pinned",
            "is_default",
            "version",
            "version_sort",
            "enabled",
            "favourited_count",
            "run_count",
        }
    )
    new_tool = Tool(
        **copy_data,
        version=new_version,
        version_sort=None,
        is_default=False,
        enabled=False,
        status=ToolStatus.uninstalled,
    )
    session.add(new_tool)
    session.commit()
    session.refresh(new_tool)

    attachments = session.exec(
        select(ToolDatabase).where(ToolDatabase.tool_id == tool.id)
    ).all()
    for attachment in attachments:
        session.add(
            ToolDatabase(
                tool_id=new_tool.id,
                name=attachment.name,
                database_id=attachment.database_id,
                required=attachment.required,
                default_version_id=attachment.default_version_id,
            )
        )
    if attachments:
        session.commit()
    return _tool_public(session, new_tool, include_definition=True)


@router.post("/{tool_id}/enable", action="update", response_model=Message)
def enable_tool(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
) -> Any:
    """
    Enable a tool by ID.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    tool.enabled = True
    session.add(tool)
    session.commit()
    return Message(message="Tool enabled successfully")


@router.post("/{tool_id}/disable", action="update", response_model=Message)
def disable_tool(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
) -> Any:
    """
    Disable a tool by ID.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    tool.enabled = False
    session.add(tool)
    session.commit()
    return Message(message="Tool disabled successfully")


@router.post("/{tool_id}/enable_llm_summary", action="update", response_model=Message)
def enable_llm_summary(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
) -> Any:
    """
    Enable a tool by ID.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    tool.llm_summary_enabled = True
    session.add(tool)
    session.commit()
    return Message(message="LLM summary enabled successfully")


@router.post("/{tool_id}/disable_llm_summary", action="update", response_model=Message)
def disable_llm_summary(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
) -> Any:
    """
    Disable a tool by ID.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    tool.llm_summary_enabled = False
    session.add(tool)
    session.commit()
    return Message(message="LLM summary disabled successfully")


@router.post("/{tool_id}/update", action="update", response_model=Message)
async def update_tool_post_install(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
) -> Any:
    """
    Update a tool by ID: its post-install command runs again against the
    environment it already has, which is how a tool refresh the data it
    downloaded without a reinstall.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    if tool.status in {
        ToolStatus.install_queued,
        ToolStatus.installing,
        ToolStatus.update_queued,
        ToolStatus.updating,
    }:
        raise HTTPException(
            status_code=400, detail="Tool is already being installed or updated"
        )
    if tool.status != ToolStatus.installed:
        raise HTTPException(
            status_code=400, detail="Install the tool before updating it"
        )
    if not tool.post_install:
        raise HTTPException(
            status_code=400, detail="Tool has no post-install command to run"
        )

    tool.status = ToolStatus.update_queued
    tool.installation_log = "Update queued."
    session.add(tool)
    session.commit()

    taskiq_task = await update_tool_task.kiq(tool_id=tool.id)

    return Message(message=f"Tool update task {taskiq_task.task_id} started")


@router.post("/{tool_id}/install", action="update", response_model=Message)
async def install_tool(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
) -> Any:
    """
    Install a tool by ID.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    if tool.status in {ToolStatus.install_queued, ToolStatus.installing}:
        raise HTTPException(status_code=400, detail="Tool is already being installed")

    # Installing a tool also builds the required databases it cannot mount yet:
    # without them every run is refused, so one click buys a usable tool.
    for version in data_service.versions_to_install(session, tool, required_only=True):
        try:
            await queue_install(session, version, {})
        except HTTPException:
            # The version keeps the failure in its status and log, and the tool
            # install goes ahead so its environment is ready meanwhile.
            continue

    if tool.conda_env is None:
        tool.status = ToolStatus.installed
        session.add(tool)
        session.commit()
        return Message(message="Tool installed successfully")

    tool.status = ToolStatus.install_queued
    tool.installation_log = ""
    session.add(tool)
    session.commit()

    taskiq_task = await install_tool_task.kiq(tool_id=tool.id)

    return Message(message=f"Tool installation task {taskiq_task.task_id} started")


@router.delete("/{tool_id}/uninstall", action="update", response_model=Message)
async def uninstall_tool(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
) -> Any:
    """
    Uninstall a tool by ID.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    if tool.status in {ToolStatus.install_queued, ToolStatus.installing}:
        raise HTTPException(status_code=400, detail="Tool is being installed")

    if tool.conda_env is None:
        tool.status = ToolStatus.uninstalled
        tool.conda_env_pinned = None
        tool.installation_log = "No Conda environment configured; tool uninstalled."
        session.add(tool)
        session.commit()
        return Message(message="Tool uninstalled successfully")

    taskiq_task = await uninstall_tool_task.kiq(tool_id=tool.id)

    return Message(message=f"Tool uninstallation task {taskiq_task.task_id} started")


@router.patch("/{tool_id}", response_model=ToolPublic)
def update_tool(
    *,
    session: SessionDep,
    tool_id: uuid.UUID,
    tool_in: ToolUpdate,
) -> Any:
    """
    Update tool by ID.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    tool_data = tool_in.dict(exclude_unset=True)
    # Attachments live in their own table; an explicit list replaces the set,
    # while omitting it leaves whatever the tool already has.
    data_refs = tool_in.data if "data" in tool_in.model_fields_set else None
    tool_data.pop("data", None)
    _validate_cpus(
        tool_data.get("min_cpus", tool.min_cpus),
        tool_data.get("max_cpus", tool.max_cpus),
        tool_data.get("default_cpus", tool.default_cpus),
    )
    if "params" in tool_data:
        _validate_param_names(tool_data["params"])
    if "conda_env" in tool_data:
        _validate_conda_env(tool_data["conda_env"])
    new_name = tool_data.get("name", tool.name)
    new_version = tool_data.get("version") or ""
    if _tool_name_taken(session, new_name, new_version, exclude_id=tool.id):
        raise HTTPException(
            status_code=400,
            detail=f"Tool `{new_name}` already has a version `{new_version}`",
        )
    requested_default = tool_data.pop("is_default", None)
    for key, value in tool_data.items():
        setattr(tool, key, value)
    if "version" in tool_data or "name" in tool_data:
        tool.version = new_version
    session.add(tool)
    if data_refs is not None:
        session.exec(delete(ToolDatabase).where(ToolDatabase.tool_id == tool.id))
        session.flush()
        _apply_tool_data(session, tool, data_refs)
    _validate_database_command(tool.command, _database_mount_count(session, tool.id))
    if requested_default is not None:
        _set_tool_default(session, tool, bool(requested_default))
    session.commit()
    session.refresh(tool)
    return _tool_public(session, tool, include_definition=True)


@router.delete("/{tool_id}", response_model=Message)
def delete_tool(*, session: SessionDep, tool_id: uuid.UUID) -> Any:
    """
    Delete tool by ID.
    """
    tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    # TODO: Delete all params, targets and runs associated with this tool
    # add cascade delete to the relationships
    if tool.status in {ToolStatus.install_queued, ToolStatus.installing}:
        raise HTTPException(status_code=400, detail="Tool is being installed")
    if tool.status == ToolStatus.uninstalling:
        raise HTTPException(status_code=400, detail="Tool is being uninstalled")
    if tool.status == ToolStatus.installed:
        raise HTTPException(status_code=400, detail="Tool is installed")
    print(f"Deleting tool {tool_id}")
    session.delete(tool)
    session.commit()
    return Message(message="Tool deleted successfully")
