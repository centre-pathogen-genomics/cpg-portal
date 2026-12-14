import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Query, status
from sqlalchemy import and_, desc
from sqlmodel import Session, col, func, select

from app import databases as data_service
from app.api.deps import CurrentUser, SessionDep
from app.api.permission_router import PermissionAPIRouter
from app.core.file_types import FileTypeEnum
from app.models import (
    File,
    Message,
    Param,
    ParamType,
    Run,
    RunNotesUpdate,
    RunPublic,
    RunsPublicMinimal,
    RunStatus,
    Tool,
    ToolStatus,
)
from app.run_records import record_run
from app.run_spec import (
    input_file_name,
    is_missing_param_value,
    render_command,
    validate_param_value,
    visible_params,
)
from app.scheduling import dispatch_pending_runs
from app.wsmanager import manager

router = PermissionAPIRouter(resource="runs")


def _run_output_files(files: Sequence[File]) -> tuple[list[File], list[File]]:
    """Split a run's output files into those to preserve and those to delete.

    A run's rows are the top-level outputs. A group is bound to its children by
    `parent_id`, not `run_id`, so the children never come back with the run's
    own query. Saving an output saves the group, and its children are preserved
    with it; deleting an unsaved output deletes them with it too. A child saved
    on its own is detached from its group and kept.
    """
    preserve: list[File] = []
    delete: list[File] = []
    for file in files:
        if file.saved:
            preserve.append(file)
            continue
        delete.append(file)
        for child in file.children:
            # Break the parent link so the deletes have no order to get wrong.
            child.parent_id = None
            if child.saved:
                child.run_id = None
                preserve.append(child)
            else:
                delete.append(child)
    return preserve, delete


RUN_SORT_COLUMNS = {
    "created_at": Run.created_at,
    "finished_at": Run.finished_at,
    "name": Run.name,
    "runtime": func.coalesce(
        func.extract(
            "epoch", func.coalesce(Run.finished_at, func.now()) - Run.started_at
        ),
        0,
    ),
    "started_at": Run.started_at,
    "status": Run.status,
}


@router.get("/", response_model=RunsPublicMinimal)
def read_runs(
    session: SessionDep,
    current_user: CurrentUser,
    skip: int = 0,
    limit: int = 100,
    order_by: str = Query("-created_at", pattern=r"^-?[a-zA-Z_]+$"),
    name: str | None = Query(None, min_length=1, max_length=255),
    tool_name: str | None = Query(None, min_length=1, max_length=255),
    statuses: list[RunStatus] = Query(None),
) -> Any:
    """
    Retrieve runs with optional ordering.
    """

    # Parse the order_by string to determine the column and direction
    descending = order_by.startswith("-")
    column_name = order_by[1:] if descending else order_by

    # Validate and obtain the actual column object from the Run model
    column = RUN_SORT_COLUMNS.get(column_name)
    if column is None:
        raise HTTPException(
            status_code=400, detail=f"Invalid column name: {column_name}"
        )
    order_expression = desc(column) if descending else column

    # Build the query based on user role
    base_where = Run.owner_id == current_user.id
    if name:
        base_where = and_(base_where, Run.name.icontains(name, autoescape=True))
    if tool_name:
        base_where = and_(base_where, Run.tool.has(Tool.name == tool_name))
    if statuses:
        base_where = and_(base_where, Run.status.in_(statuses))
    query_base = select(Run).where(base_where)

    # Apply ordering, pagination and execute
    runs_query = query_base.order_by(order_expression).offset(skip).limit(limit)
    runs = session.exec(runs_query).all()

    # Counting for pagination
    count_query = select(func.count()).select_from(Run).where(base_where)
    count = session.exec(count_query).one()

    return RunsPublicMinimal(data=runs, count=count)


@router.get("/tools", response_model=list[str])
def read_run_tool_names(session: SessionDep, current_user: CurrentUser) -> Any:
    """
    Retrieve distinct tool names used by the current user's runs.
    """
    statement = (
        select(Tool.name)
        .join(Run, Run.tool_id == Tool.id)
        .where(Run.owner_id == current_user.id)
        .distinct()
        .order_by(Tool.name)
    )
    return session.exec(statement).all()


def _scaled_file_count(session: Session, file_id: uuid.UUID) -> int:
    """How many files one chosen file stands for.

    A group is worth its children, but a pair is a single unit of work even
    though it carries two files, so only groups multiply.
    """
    file = session.get(File, file_id)
    if not file or not file.is_group:
        return 1
    return sum(_scaled_file_count(session, child.id) for child in file.children)


def default_run_name(session: Session, tool: Tool) -> str:
    """Name for a run that was left unnamed, e.g. ``Sleep-20261023-001``."""
    now = datetime.now(UTC)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    runs_today = session.exec(
        select(func.count())
        .select_from(Run)
        .where(Run.tool_id == tool.id)
        .where(Run.created_at >= midnight)
    ).one()
    return f"{tool.name}-{now:%Y%m%d}-{runs_today + 1:03d}"


@router.post("/", response_model=RunPublic)
async def create_run(
    *,
    session: SessionDep,
    current_user: CurrentUser,
    tool_id: uuid.UUID,
    params: dict,
    data: list[dict] | None = None,
    tags: list[str] = None,
    email_on_completion: bool = False,
    name: str = None,
    cpus: int | None = None,
) -> Any:
    """
    Create and run a run of a specific tool, validating against predefined tool parameters.
    Accepts both files and regular parameters dynamically.
    """
    print(f"Creating run for tool {tool_id} with params {params}")
    # Fetch tool and parameters
    if tags is None:
        tags = []
    tool: Tool = session.get(Tool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    if not current_user.is_superuser and not tool.enabled:
        raise HTTPException(status_code=403, detail="Tool is disabled")
    if tool.status == ToolStatus.uninstalled:
        raise HTTPException(status_code=409, detail="Tool is not installed")

    try:
        data_selections = data_service.resolve_run_data(session, tool, data)
    except data_service.DataNotInstalled as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Threads: between the tool's minimum and maximum, where a missing maximum
    # means the user's own limit is the maximum, and everyone but
    # administrators is capped by their own max_cpus. A missing default means
    # the tool's minimum. A tool that fixes its count - its minimum and maximum
    # are the same - runs with that many whatever the user's own limit is: it
    # cannot run with fewer, so the limit would only make the tool unusable.
    min_cpus = tool.min_cpus
    fixed_cpus = tool.max_cpus is not None and tool.max_cpus == min_cpus
    max_cpus = tool.max_cpus
    if max_cpus is None:
        max_cpus = current_user.max_cpus
    elif not current_user.is_superuser and not fixed_cpus:
        max_cpus = min(tool.max_cpus, current_user.max_cpus)
    if max_cpus < min_cpus:
        raise HTTPException(
            status_code=400,
            detail=(
                f"This tool needs at least {min_cpus} CPUs and your limit is {max_cpus}"
            ),
        )
    if cpus is None:
        default_cpus = tool.default_cpus
        if default_cpus is None:
            # Only the file parameters the tool named a cpus_per_file for add to
            # the default: one without a count does not scale at all. A group of
            # files counts as the files it holds.
            file_count = 0
            for param in tool.params or []:
                if (
                    not param.get("multiple")
                    or param.get("param_type") != ParamType.file
                ):
                    continue
                chosen = params.get(param.get("name"))
                if not isinstance(chosen, list):
                    continue
                configured = param.get("cpus_per_file")
                cpus_per_file = 0 if configured is None else configured
                if cpus_per_file <= 0:
                    continue
                files_in_param = 0
                for file_id in chosen:
                    try:
                        chosen_id = uuid.UUID(str(file_id))
                    except ValueError:
                        # The parameter validation below reports this properly.
                        continue
                    files_in_param += _scaled_file_count(session, chosen_id)
                file_count += files_in_param * cpus_per_file
            default_cpus = file_count or min_cpus
        cpus = min(max(default_cpus, min_cpus), max_cpus)
    if not min_cpus <= cpus <= max_cpus:
        raise HTTPException(
            status_code=400,
            detail=(f"CPUs must be between {min_cpus} and {max_cpus} for this tool"),
        )

    # check the user que limit
    count_statement = (
        select(func.count())
        .select_from(Run)
        .where(Run.owner_id == current_user.id)
        .where(Run.status.in_(["pending", "running"]))
    )
    count = session.exec(count_statement).one()
    print(f"User {current_user.id} has {count} active runs")
    if count >= current_user.max_runs:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="You have reached the maximum number of active Runs. Please wait for some to finish!",
        )

    files = []
    # The file ids each parameter was given, in the same shape as the values, so
    # a run can be repeated later.
    param_file_ids: dict[str, list] = {}
    tool_params = [Param(**param) for param in (tool.params or [])]

    # A tool sees each input file under its own name, so two different files
    # cannot share one: the work directory would hold a single file for both.
    # The same file handed to two parameters is one file, and is allowed.
    seen_input_files: dict[str, tuple[uuid.UUID, str]] = {}

    def register_input_file(file: File, param_name: str) -> str:
        """Record the name the tool will see, refusing a clashing file."""
        name = input_file_name(file.name)
        previous = seen_input_files.get(name)
        if previous is not None and previous[0] != file.id:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Files with the same name cannot be used in one run: "
                    f"`{name}` is used by parameters `{previous[1]}` and "
                    f"`{param_name}`. Rename one of the files and try again."
                ),
            )
        seen_input_files[name] = (file.id, param_name)
        return name

    # Reject path traversal in free-form user supplied values, including params
    # the tool doesn't declare. A "/" passes: the command template gets it
    # masked to "_". enum values (checked against the tool's options, and which
    # may legitimately contain "/") and file params (checked as file ids) are
    # validated separately below.
    validated_elsewhere = {
        p.name for p in tool_params if p.param_type in ("enum", "file")
    }
    for param_name, param_value in params.items():
        if param_name in validated_elsewhere:
            continue
        try:
            validate_param_value(param_value)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid value for parameter `{param_name}`: backslashes, NUL bytes and '..' are not allowed",
            )

    param_dicts = [
        param if isinstance(param, dict) else param.model_dump()
        for param in tool_params
    ]
    try:
        params_visible = visible_params(param_dicts, params)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    # Only the parameters the tool declares reach its command and setup files.
    declared = {param.name for param in tool_params}
    normalized_params = {
        name: value for name, value in params.items() if name in declared
    }
    for param in tool_params:
        if not params_visible.get(param.name, True):
            normalized_params.pop(param.name, None)
            continue

        if param.name not in normalized_params or is_missing_param_value(
            normalized_params[param.name]
        ):
            if param.required:
                raise HTTPException(
                    status_code=400, detail=f"Missing required parameter: {param.name}"
                )
            normalized_params[param.name] = param.default
            continue
        if param.param_type == "file":
            file_ids = normalized_params[param.name]
            if not isinstance(file_ids, list):
                raise HTTPException(
                    status_code=400,
                    detail=f"For parameter `{param.name}`, expected list of file ids, got {file_ids}",
                )
            if not param.multiple and len(file_ids) != 1:
                raise HTTPException(
                    status_code=400,
                    detail=f"For parameter `{param.name}`, expected list with a single file, got {len(file_ids)}",
                )
            file_names = []
            for file_id in file_ids:
                try:
                    file_id = uuid.UUID(file_id)
                except ValueError:
                    raise HTTPException(
                        status_code=400, detail=f"Invalid file ID: {file_id}"
                    )
                file = session.get(File, file_id)
                if not file:
                    raise HTTPException(
                        status_code=404, detail=f"File not found: {file_id}"
                    )
                if file.owner_id != current_user.id and not current_user.is_superuser:
                    raise HTTPException(
                        status_code=403,
                        detail="Not enough permissions to use this file",
                    )
                if (
                    param.allowed_file_types
                    and file.file_type not in param.allowed_file_types
                ):
                    raise HTTPException(
                        status_code=400,
                        detail=f"File type not allowed: {file.file_type}",
                    )
                if not param.multiple and file.is_group:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Parameter `{param.name}` does not allow multiple files, but a group was provided",
                    )
                if file.children:
                    # if the file has children, add them all (don't add the parent)
                    child_names = []
                    for child in file.children:
                        files.append(child)
                        child_names.append(register_input_file(child, param.name))

                    if (
                        file.file_type == FileTypeEnum.PAIR.value
                        and param.allowed_file_types
                        and FileTypeEnum.PAIR.value in param.allowed_file_types
                    ):
                        # if the parameter allows pairs, add the pair as [pair1, pair2]
                        file_names.append(child_names)
                    else:
                        # otherwise, add the children as separate files
                        file_names.extend(child_names)
                else:
                    file_names.append(register_input_file(file, param.name))
                    files.append(file)
            if param.multiple:
                normalized_params[param.name] = file_names
            else:
                normalized_params[param.name] = file_names[0]
            # What the user picked, group and all, so a rerun can offer the very
            # same files again. The loop above rewrote its own copy of each id,
            # so these are the ids as they came in.
            param_file_ids[param.name] = list(file_ids)
        elif param.param_type == "bool":
            if not isinstance(normalized_params[param.name], bool):
                raise HTTPException(
                    status_code=400,
                    detail=f"For parameter `{param.name}`, expected bool, got {normalized_params[param.name]}",
                )
        elif param.param_type == "int":
            try:
                normalized_params[param.name] = int(normalized_params[param.name])
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail=f"For parameter `{param.name}`, expected int, got {normalized_params[param.name]}",
                )
        elif param.param_type == "float":
            try:
                normalized_params[param.name] = float(normalized_params[param.name])
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail=f"For parameter `{param.name}`, expected float, got {normalized_params[param.name]}",
                )
        elif param.param_type == "str":
            if not isinstance(normalized_params[param.name], str):
                raise HTTPException(
                    status_code=400,
                    detail=f"For parameter `{param.name}`, expected str, got {normalized_params[param.name]}",
                )
        elif param.param_type == "enum":
            if normalized_params[param.name] not in param.options:
                raise HTTPException(
                    status_code=400,
                    detail=f"For parameter `{param.name}`, expected one of {', '.join(param.options)}, got {normalized_params[param.name]}",
                )
        else:
            raise HTTPException(
                status_code=500, detail=f"Unknown parameter type: {param.param_type}"
            )

    # create command
    try:
        cmd = render_command(tool.command, normalized_params, cpus, data_selections)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # create a run
    run = Run(
        tool_id=tool_id,
        tool_version=tool.version,
        name=(name or "").strip() or default_run_name(session, tool),
        owner_id=current_user.id,
        status="pending",
        cpus=cpus,
        params=normalized_params,
        data=data_selections,
        # A file given to two parameters is listed twice; the worker links it once.
        input_file_ids=list(dict.fromkeys(str(file.id) for file in files)),
        param_files=param_file_ids,
        command=cmd,
        tags=tags,
        email_on_completion=email_on_completion,
    )
    session.add(run)
    session.commit()
    session.refresh(run)

    # Starts this run, or leaves it pending until the CPUs it asked for are free
    # (see app/scheduling.py).
    await dispatch_pending_runs(session)
    session.refresh(run)

    tool.run_count += 1
    session.add(tool)
    session.commit()

    await manager.broadcast(
        json.dumps({"toolname": tool.name, "param_count": len(params)}), "stream"
    )

    return run


@router.patch("/cancel", action="cancel", response_model=Message)
def cancel_runs(session: SessionDep, current_user: CurrentUser) -> Any:
    """
    Cancel all active runs with status pending or running.
    """
    # Select runs based on user permissions and status
    statement = (
        select(Run)
        .where(Run.owner_id == current_user.id)
        .where(Run.status.in_(["pending", "running"]))
    )

    runs: list[Run] = session.exec(statement).all()

    # Update run status
    for run in runs:
        print(f"Cancelling run {run.id}")
        run.status = "cancelled"
        session.add(run)
    session.commit()
    return Message(message=f"Cancelled {len(runs)} runs")


@router.delete("/", response_model=Message)
def delete_runs(
    session: SessionDep,
    current_user: CurrentUser,
    name: str | None = Query(None, min_length=1, max_length=255),
    tool_name: str | None = Query(None, min_length=1, max_length=255),
    ids: list[uuid.UUID] | None = Query(None),
) -> Any:
    """
    Delete inactive runs, optionally filtered by name, tool, and run IDs.
    """
    # Select runs based on user permissions and status
    base_where = Run.owner_id == current_user.id
    base_where = and_(base_where, Run.status.notin_(["pending", "running"]))
    if ids:
        base_where = and_(base_where, Run.id.in_(ids))
    if name:
        base_where = and_(base_where, Run.name.icontains(name, autoescape=True))
    if tool_name:
        base_where = and_(base_where, Run.tool.has(Tool.name == tool_name))

    statement = select(Run).where(base_where)
    runs: list[Run] = session.exec(statement).all()

    if not runs:
        return Message(message="No inactive runs to delete.", status_code=204)

    # Collect IDs of runs to delete
    run_ids = [run.id for run in runs]

    # Query associated files
    run_files = col(File.run_id).in_(run_ids)
    files_to_preserve, files_to_delete = _run_output_files(
        session.exec(select(File).where(run_files)).all()
    )

    # Detach preserved files
    for file in files_to_preserve:
        file.run_id = None

    # Delete unsaved files
    for file in files_to_delete:
        session.delete(file)

    # Delete the runs
    session.query(Run).filter(Run.id.in_(run_ids)).delete(synchronize_session="fetch")

    session.commit()

    # Remove files from the filesystem
    deleted_files_count = 0
    for file in files_to_delete:
        # A group has no location of its own; its children were deleted above.
        if not file.location:
            continue
        file_path = Path(file.location)
        if file_path.exists():
            file_path.unlink()
            deleted_files_count += 1

    return Message(message=f"Deleted {len(runs)} runs and {deleted_files_count} files.")


@router.get("/active", response_model=RunsPublicMinimal)
def read_active_runs(
    session: SessionDep, current_user: CurrentUser, skip: int = 0, limit: int = 100
) -> Any:
    """
    Retrieve active runs with status pending or running.
    """
    count_statement = (
        select(func.count())
        .select_from(Run)
        .where(Run.owner_id == current_user.id)
        .where(Run.status.in_(["pending", "running"]))
    )
    count = session.exec(count_statement).one()
    statement = (
        select(Run)
        .where(Run.owner_id == current_user.id)
        .where(Run.status.in_(["pending", "running"]))
        .offset(skip)
        .limit(limit)
    )
    runs = session.exec(statement).all()

    return RunsPublicMinimal(data=runs, count=count)


@router.get("/{id}", response_model=RunPublic)
def read_run(session: SessionDep, current_user: CurrentUser, id: uuid.UUID) -> Any:
    """
    Retrieve run metadata.
    """
    run: Run = session.get(Run, id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.owner_id != current_user.id and not run.shared:
        raise HTTPException(status_code=400, detail="Not enough permissions")

    # Convert to RunPublic and add owner name if shared
    run_data = RunPublic.model_validate(run)
    if run.shared and run.owner_id != current_user.id:
        run_data.owner_name = run.owner.full_name

    return run_data


@router.patch("/{id}/cancel", action="cancel", response_model=RunPublic)
def cancel_run(session: SessionDep, current_user: CurrentUser, id: uuid.UUID) -> Any:
    """
    Cancel run.
    """
    run = session.get(Run, id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.owner_id != current_user.id:
        raise HTTPException(status_code=400, detail="Not enough permissions")
    if run.status == "completed":
        raise HTTPException(status_code=400, detail="Run already finished")
    run.status = "cancelled"
    # Cancelling finishes the run, so it gets its stats record too.
    record_run(session, run)
    session.add(run)
    session.commit()
    return run


@router.patch("/{id}/rename", response_model=RunPublic)
def rename_run(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID, name: str
) -> Any:
    """
    Rename a specific run by ID.
    """
    # Fetch the run
    run = session.get(Run, id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    # Check permissions
    if run.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not enough permissions")

    # Update the name
    run.name = name
    session.add(run)
    session.commit()
    session.refresh(run)

    return run


@router.patch("/{id}/notes", response_model=RunPublic)
def update_run_notes(
    session: SessionDep,
    current_user: CurrentUser,
    id: uuid.UUID,
    notes: RunNotesUpdate,
) -> Any:
    """
    Set the notes on a specific run by ID.
    """
    run = session.get(Run, id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    # Notes are the owner's annotations, like the name.
    if run.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not enough permissions")

    text = notes.notes.strip()
    if text != (run.notes or ""):
        # An emptied field clears the note.
        run.notes = text or None
        session.add(run)
        session.commit()
        session.refresh(run)

    return run


@router.delete("/{id}", response_model=Message)
def delete_run(session: SessionDep, current_user: CurrentUser, id: uuid.UUID) -> Any:
    """
    Delete a specific run by ID.
    """
    # Fetch the run
    run = session.get(Run, id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    # Check permissions
    if run.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not enough permissions")

    # Check if the run is active
    if run.status in ["running", "pending"]:
        raise HTTPException(
            status_code=400, detail="Run is active and cannot be deleted"
        )
    # Separate files into those to preserve and those to delete
    files_to_preserve, files_to_delete = _run_output_files(list(run.files))

    # Detach preserved files
    for file in files_to_preserve:
        file.run_id = None

    # Delete the run and unsaved files
    session.delete(run)
    for file in files_to_delete:
        session.delete(file)

    session.commit()

    # Delete unsaved files from the filesystem
    deleted_files_count = 0
    for file in files_to_delete:
        # A group has no location of its own; its children were deleted above.
        if not file.location:
            continue
        file_path = Path(file.location)
        if file_path.exists():
            file_path.unlink()
            deleted_files_count += 1

    return Message(message=f"Deleted run {id} and {deleted_files_count} files")


@router.patch("/{id}/share", action="share", response_model=RunPublic)
def toggle_run_sharing(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID, shared: bool
) -> Any:
    """
    Toggle sharing status of a specific run by ID.
    """
    # Fetch the run
    run = session.get(Run, id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    # Check permissions
    if run.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not enough permissions")

    # Update the sharing status
    run.shared = shared
    session.add(run)
    session.commit()
    session.refresh(run)

    return run
