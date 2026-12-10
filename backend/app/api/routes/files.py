import uuid
from collections.abc import Collection, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import jwt
from fastapi import HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from jwt.exceptions import InvalidTokenError
from sqlalchemy import and_, desc, or_
from sqlalchemy.orm import selectinload
from sqlmodel import col, func, select

from app.api.deps import CurrentUser, FileDep, SessionDep
from app.api.permission_router import PermissionAPIRouter
from app.core import security
from app.core.config import settings
from app.core.file_types import FileTypeEnum, FileTypeMetadata, file_types
from app.core.rbac import has_permission
from app.core.security import create_access_token
from app.crud import (
    UploadLimitError,
    get_file_stats,
)
from app.crud import (
    rename_file as rename_file_crud,
)
from app.crud import (
    save_file as save_file_to_filesystem,
)
from app.models import (
    File,
    FileDetailPublic,
    FilePublic,
    FileSourceRunPublic,
    FilesPublic,
    FilesStatistics,
    Message,
    Run,
)
from app.run_spec import sanitise_shell_input

router = PermissionAPIRouter(resource="files")

BULK_DOWNLOAD_TOKEN_PREFIX = "files-download-all:"
BULK_DOWNLOAD_NAME_PREFIX = "|name:"
# Bytes read from a source file per archive write; also bounds how much
# compressed data is held before it is sent.
BULK_DOWNLOAD_CHUNK_SIZE = 1024 * 1024

FILE_SORT_COLUMNS = {
    "created_at": File.created_at,
    "updated_at": File.updated_at,
    "file_type": File.file_type,
    "name": File.name,
    "size": File.size,
}


def check_file_access(
    session: SessionDep, current_user: CurrentUser, file_metadata: File
) -> bool:
    """
    Check if the current user has access to the file.
    Returns True if:
    1. User owns the file, OR
    2. File belongs to a shared run
    """
    if file_metadata.owner_id == current_user.id:
        return True
    # Check if file belongs to a shared run
    if file_metadata.run_id:
        run = session.get(Run, file_metadata.run_id)
        if run and run.shared:
            return True
    return False


def _read_source_runs(
    session: SessionDep, current_user: CurrentUser, run_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, FileSourceRunPublic]:
    if not run_ids or not has_permission(session, current_user, "runs:read"):
        return {}
    # Owning a file does not grant access to a private run that produced it.
    rows = session.exec(
        select(Run.id, Run.name).where(
            col(Run.id).in_(run_ids),
            or_(col(Run.owner_id) == current_user.id, col(Run.shared)),
        )
    )
    return {run_id: FileSourceRunPublic(id=run_id, name=name) for run_id, name in rows}


@router.get("/", response_model=FilesPublic)
def read_files(
    session: SessionDep,
    current_user: CurrentUser,
    skip: int = 0,
    limit: int = 100,
    order_by: str = Query("-updated_at", pattern=r"^-?[a-zA-Z_]+$"),
    name: str | None = Query(None, min_length=1, max_length=255),
    types: list[FileTypeEnum] = Query(None),
) -> FilesPublic:
    """
    Retrieve saved files.
    """
    if not types:
        types = []

    base_where_owner = File.owner_id == current_user.id
    base_where_saved = base_where_owner & (File.saved)
    # start with all the top level files (not in a group or pair)
    base_where_not_group = base_where_saved & (File.parent_id.is_(None))
    base_where = base_where_not_group

    # filter by file types if requested
    if types:
        base_where = and_(base_where, File.file_type.in_(t.value for t in types))

    if name:
        base_where = and_(base_where, File.name.icontains(name, autoescape=True))

    # Counting for pagination
    count_query = select(func.count()).select_from(File).where(base_where)
    count = session.exec(count_query).one()

    # Parse the order_by string to determine the column and direction
    descending = order_by.startswith("-")
    column_name = order_by[1:] if descending else order_by

    # Validate and obtain the actual column object from the File model
    column = FILE_SORT_COLUMNS.get(column_name)
    if column is None:
        raise HTTPException(
            status_code=400, detail=f"Invalid column name: {column_name}"
        )
    order_expression = desc(column) if descending else column

    # Build the query based on user role
    query_base = select(File).where(base_where)

    # Apply ordering, pagination and execute. Children (pairs/groups) are
    # eager-loaded in a single extra query: serialising FilePublic would
    # otherwise lazy-load them once per file (N+1).
    files_query = (
        query_base.order_by(order_expression)
        .offset(skip)
        .limit(limit)
        # SQLModel types relationship attributes as their Python value
        # (list[File]), which SQLAlchemy's loader options do not accept.
        .options(selectinload(File.children))  # type: ignore[arg-type]
    )
    files = session.exec(files_query).all()

    source_runs = _read_source_runs(
        session,
        current_user,
        {file.run_id for file in files if file.run_id is not None},
    )
    return FilesPublic(
        data=[
            FileDetailPublic.model_validate(
                file,
                update={
                    "source_run": source_runs.get(file.run_id)
                    if file.run_id is not None
                    else None,
                },
            )
            for file in files
        ],
        count=count,
    )


@router.get("/types", response_model=dict[str, FileTypeMetadata])
def get_files_allowed_types() -> Any:
    """
    Get allowed file types.
    """
    return file_types.allowed


@router.get("/types/current", response_model=dict[str, FileTypeMetadata])
def get_current_file_types(session: SessionDep, current_user: CurrentUser) -> Any:
    """
    Get file types present in the current user's saved top-level files.
    """
    statement = (
        select(File.file_type)
        .where(File.owner_id == current_user.id)
        .where(File.saved)
        .where(File.parent_id.is_(None))
        .distinct()
        .order_by(File.file_type)
    )
    current_types = session.exec(statement).all()
    return {
        file_type: file_types.allowed[file_type]
        for file_type in current_types
        if file_type in file_types.allowed
    }


@router.get("/stats", response_model=FilesStatistics)
def get_files_stats(session: SessionDep, current_user: CurrentUser) -> Any:
    """
    Get saved files statistics.
    """
    return get_file_stats(session, current_user)


@router.post("/", response_model=FilePublic)
def upload_file(
    *, session: SessionDep, current_user: CurrentUser, file: UploadFile
) -> Any:
    """
    Upload a new file.
    """
    # The declared Content-Length may be missing (chunked) or deliberately
    # smaller than the real body, so these checks are a fast pre-filter only:
    # the authoritative enforcement happens on counted bytes in save_file.
    if file.size is not None:
        if file.size > settings.MAX_FILE_UPLOAD_SIZE:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File size is too large. Max allowed size is {settings.MAX_FILE_UPLOAD_SIZE} bytes",
            )
    storage_stats = get_file_stats(session, current_user)
    if (
        file.size is not None
        and storage_stats.total_size + file.size > current_user.max_storage
    ):
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Not enough storage space. Max allowed storage size is {current_user.max_storage} bytes",
        )
    if storage_stats.count + 1 > current_user.max_storage_files:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Not enough storage space. Max allowed number of files is {current_user.max_storage_files}",
        )
    # TODO: potentially convert to async func and use aiofiles (https://stackoverflow.com/questions/63580229/how-to-save-uploadfile-in-fastapi)
    # Create a temporary directory

    file_type = file_types.get_type(file.filename)

    print(f"File type: {file_type}")
    try:
        file_metadata = save_file_to_filesystem(
            session=session,
            name=file.filename,
            file=file.file,
            file_type=file_type,
            owner_id=current_user.id,
            saved=True,
            max_upload_size=settings.MAX_FILE_UPLOAD_SIZE,
            existing_storage_used=storage_stats.total_size,
            max_storage=current_user.max_storage,
        )
    except UploadLimitError as exc:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=exc.detail
        ) from exc

    return file_metadata


@router.post("/pairs", response_model=FilePublic)
def create_pair(
    session: SessionDep,
    current_user: CurrentUser,
    name: str,
    forward: uuid.UUID,
    reverse: uuid.UUID,
) -> Any:
    """
    Create a pair of paired-end reads.
    """
    # Check if all files belong to the user
    forward_file = session.get(File, forward)
    reverse_file = session.get(File, reverse)
    if not forward_file or not reverse_file:
        raise HTTPException(status_code=404, detail="File not found")
    if (
        forward_file.owner_id != current_user.id
        or reverse_file.owner_id != current_user.id
    ):
        raise HTTPException(status_code=400, detail="Not enough permissions")

    # Check that both files have the same type
    if forward_file.file_type != reverse_file.file_type:
        raise HTTPException(
            status_code=400, detail="Both files in a pair must have the same file type"
        )

    sum_size = forward_file.size + reverse_file.size
    children = [forward_file, reverse_file]
    # Create a pair with PAIR file type - pairs are NOT groups
    pair_metadata = File(
        name=sanitise_shell_input(name),
        owner_id=current_user.id,
        file_type=FileTypeEnum.PAIR.value,
        children=children,
        size=sum_size,
        saved=True,
        is_group=False,  # Pairs are NOT groups
    )
    session.add(pair_metadata)
    session.commit()
    session.refresh(pair_metadata)
    # set the created_at time for the children to the same as the parent
    forward_file.created_at = pair_metadata.created_at
    # add so reverse file is after forward file in the list R1 then R2
    reverse_file.created_at = pair_metadata.created_at + timedelta(seconds=1)
    session.add(forward_file)
    session.add(reverse_file)
    session.commit()
    print(f"Pair created: {pair_metadata}")
    return pair_metadata


# New endpoint to create a group of any size
@router.post("/groups", response_model=FilePublic)
def create_group(
    session: SessionDep, current_user: CurrentUser, name: str, file_ids: list[uuid.UUID]
) -> Any:
    """
    Create a group of files of any size.
    """
    unique_file_ids = set(file_ids)  # Remove duplicates
    file_ids = list(unique_file_ids)
    if not file_ids or len(file_ids) < 1:
        raise HTTPException(
            status_code=400, detail="At least one file must be provided"
        )
    if len(file_ids) > settings.MAX_FILES_IN_GROUP:
        raise HTTPException(
            status_code=400,
            detail=f"A maximum of {settings.MAX_FILES_IN_GROUP} files can be grouped together",
        )

    files = []
    file_ids_in_group = set()
    groups_to_delete = []
    sum_size = 0
    file_types_in_group = set()

    for file_id in file_ids:
        file = session.get(File, file_id)
        if not file:
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")
        if file.owner_id != current_user.id:
            raise HTTPException(status_code=400, detail="Not enough permissions")
        if file.is_group:
            if not file.children:
                raise HTTPException(status_code=400, detail="Group has no children")
            groups_to_delete.append(file)
            children = list(file.children)
        else:
            children = [file]

        for child in children:
            if child.id in file_ids_in_group:
                continue
            if child.is_group:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot include a group within another group",
                )
            files.append(child)
            file_ids_in_group.add(child.id)
            sum_size += child.size
            if child.file_type:
                file_types_in_group.add(child.file_type)

    if len(files) > settings.MAX_FILES_IN_GROUP:
        raise HTTPException(
            status_code=400,
            detail=f"A maximum of {settings.MAX_FILES_IN_GROUP} files can be grouped together",
        )

    # Ensure all files have the same type
    if len(file_types_in_group) > 1:
        raise HTTPException(
            status_code=400, detail="All files in a group must have the same file type"
        )

    # Determine the file type for the group (use the type of the children, or 'unknown' if no type)
    group_file_type = (
        next(iter(file_types_in_group)) if file_types_in_group else "unknown"
    )

    # Create the group
    group_metadata = File(
        name=sanitise_shell_input(name),
        owner_id=current_user.id,
        file_type=group_file_type,
        children=files,
        size=sum_size,
        saved=True,
        is_group=True,
    )
    session.add(group_metadata)
    for group in groups_to_delete:
        session.delete(group)
    session.commit()
    session.refresh(group_metadata)
    session.commit()
    print(f"Group created: {group_metadata}")
    return group_metadata


@router.post("/{id}/ungroup", action="update", response_model=Message)
def ungroup_file(session: SessionDep, current_user: CurrentUser, id: uuid.UUID) -> Any:
    """
    Ungroup a file group, making all child files individual files again.
    """
    group_file = session.get(File, id)
    if not group_file:
        raise HTTPException(status_code=404, detail="File not found")
    if group_file.owner_id != current_user.id:
        raise HTTPException(status_code=400, detail="Not enough permissions")

    # Check if it's actually a group
    if not group_file.is_group:
        raise HTTPException(status_code=400, detail="File is not a group")

    if not group_file.children:
        raise HTTPException(status_code=400, detail="Group has no children to ungroup")

    # Make all children independent
    children = list(
        group_file.children
    )  # Create a copy to avoid modifying while iterating
    for child in children:
        child.parent_id = None
        session.add(child)

    # Delete the group file
    session.delete(group_file)
    session.commit()

    return Message(message=f"Successfully ungrouped {len(children)} files")


@router.get("/{id}", response_model=FileDetailPublic)
def read_file(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID
) -> FileDetailPublic:
    """
    Retrieve file metadata.
    """
    file_metadata = session.get(File, id)
    if not file_metadata:
        raise HTTPException(status_code=404, detail="File not found")
    if not check_file_access(session, current_user, file_metadata):
        raise HTTPException(status_code=400, detail="Not enough permissions")
    run_id = file_metadata.run_id
    source_run = (
        _read_source_runs(session, current_user, (run_id,)).get(run_id)
        if run_id is not None
        else None
    )
    return FileDetailPublic.model_validate(
        file_metadata, update={"source_run": source_run}
    )


@router.post("{id}/save", action="update", response_model=FilePublic)
def save_file(session: SessionDep, current_user: CurrentUser, id: uuid.UUID) -> Any:
    """
    Save file to My Files.
    """
    file_metadata = session.get(File, id)
    if not file_metadata:
        raise HTTPException(status_code=404, detail="File not found")
    if file_metadata.owner_id != current_user.id:
        raise HTTPException(status_code=400, detail="Not enough permissions")
    file_metadata.saved = True
    session.add(file_metadata)
    session.commit()
    session.refresh(file_metadata)
    return file_metadata


# Support both path styles to be resilient to client generation quirks
@router.post("/{id}/copy", action="create", response_model=FilePublic)
def copy_file(session: SessionDep, current_user: CurrentUser, id: uuid.UUID) -> Any:
    """
    Copy a file (or pair) the user has access to into their own saved files.
    - If the user already owns the file, simply mark it saved and return it.
    - If the file is accessible via a shared run, duplicate the file(s) and
      create new metadata owned by the current user with saved=True.
    """
    source = session.get(File, id)
    if not source:
        raise HTTPException(status_code=404, detail="File not found")

    # Otherwise, ensure the user has access (e.g., via a shared run)
    if not check_file_access(session, current_user, source):
        raise HTTPException(status_code=400, detail="Not enough permissions")

    # Calculate storage impact
    files_to_copy = []
    total_size_to_add = 0
    files_count_to_add = 0

    if source.is_group or source.file_type == FileTypeEnum.PAIR.value:
        if not source.children:
            raise HTTPException(status_code=400, detail="Invalid group or pair file")
        for child in source.children:
            if not child.location:
                raise HTTPException(status_code=404, detail="File not found")
            path = Path(child.location)
            if not path.exists():
                raise HTTPException(status_code=404, detail="File not found")
            files_to_copy.append(child)
            total_size_to_add += child.size or path.stat().st_size
            files_count_to_add += 1
    else:
        if not source.location:
            raise HTTPException(status_code=404, detail="File not found")
        path = Path(source.location)
        if not path.exists():
            raise HTTPException(status_code=404, detail="File not found")
        files_to_copy.append(source)
        total_size_to_add += source.size or path.stat().st_size
        files_count_to_add += 1

    # Enforce storage limits similar to upload
    storage_stats = get_file_stats(session, current_user)
    if storage_stats.total_size + total_size_to_add > current_user.max_storage:
        raise HTTPException(
            status_code=413,
            detail=f"Not enough storage space. Max allowed storage size is {current_user.max_storage} bytes",
        )
    if storage_stats.count + files_count_to_add > current_user.max_storage_files:
        raise HTTPException(
            status_code=413,
            detail=f"Not enough storage space. Max allowed number of files is {current_user.max_storage_files}",
        )

    # Perform the copy
    new_children: list[File] = []
    for original in files_to_copy:
        # Open original content and save as a new file owned by current user
        file_path = Path(original.location) if original.location else None
        if not file_path or not file_path.exists():
            raise HTTPException(status_code=404, detail="File not found")
        with open(file_path, "rb") as fsrc:
            copied = save_file_to_filesystem(
                session=session,
                name=original.name,
                file=fsrc,
                file_type=original.file_type,
                owner_id=current_user.id,
                saved=True,
            )
        # Preserve tags if present
        if hasattr(original, "tags") and original.tags:
            copied.tags = list(original.tags)
            session.add(copied)
            session.commit()
            session.refresh(copied)
        new_children.append(copied)

    # If original was a group or pair, create a new parent for the user
    if source.is_group or source.file_type == FileTypeEnum.PAIR.value:
        sum_size = sum(c.size for c in new_children)
        parent_metadata = File(
            name=source.name,
            owner_id=current_user.id,
            file_type=source.file_type,  # Use the same file type as the original (pair or group file type)
            children=new_children,
            size=sum_size,
            saved=True,
            is_group=source.is_group,  # Preserve whether it's a group or not
        )
        session.add(parent_metadata)
        session.commit()
        session.refresh(parent_metadata)
        return parent_metadata

    # Single file copy
    return new_children[0]


def _remove_from_my_files(session: SessionDep, file_metadata: File) -> None:
    if file_metadata.run_id is not None:
        file_metadata.saved = False
        return
    if file_metadata.location:
        Path(file_metadata.location).unlink(missing_ok=True)
    session.delete(file_metadata)


@router.delete("/{id}")
def delete_file(session: SessionDep, current_user: CurrentUser, id: uuid.UUID) -> Any:
    """
    Delete file.
    """
    file_metadata = session.get(File, id)
    if not file_metadata:
        raise HTTPException(status_code=404, detail="File not found")
    if file_metadata.owner_id != current_user.id:
        raise HTTPException(status_code=400, detail="Not enough permissions")
    try:
        if file_metadata.run_id is None:
            for child in file_metadata.children:
                _remove_from_my_files(session, child)
        _remove_from_my_files(session, file_metadata)
        session.commit()
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to delete file")
    return Message(message="File deleted successfully")


@router.delete("/")
def delete_files(
    session: SessionDep,
    current_user: CurrentUser,
    name: str | None = Query(None, min_length=1, max_length=255),
    types: list[FileTypeEnum] = Query(None),
    top_level_only: bool = False,
    ids: list[uuid.UUID] | None = Query(None),
) -> Any:
    """
    Delete saved files, optionally filtered by name, type, and file IDs.
    """
    if not types:
        types = []

    base_where = (File.owner_id == current_user.id) & (File.saved)
    if ids:
        base_where = and_(base_where, File.id.in_(ids))
    if name:
        base_where = and_(base_where, File.name.icontains(name, autoescape=True))
    if types:
        base_where = and_(base_where, File.file_type.in_(t.value for t in types))
    if top_level_only:
        base_where = and_(base_where, File.parent_id.is_(None))

    files = session.exec(select(File).where(base_where)).all()
    try:
        for file_metadata in files:
            _remove_from_my_files(session, file_metadata)
        session.commit()
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to delete files")
    return Message(message="All files deleted successfully")


@router.get("/{id}/download")
def download_file(session: SessionDep, current_user: CurrentUser, id: uuid.UUID) -> Any:
    """
    Download file.
    """
    file_metadata = session.get(File, id)
    if not file_metadata:
        raise HTTPException(status_code=404, detail="File not found")
    if not check_file_access(session, current_user, file_metadata):
        raise HTTPException(status_code=400, detail="Not enough permissions")
    if file_metadata.is_group or file_metadata.file_type == FileTypeEnum.PAIR.value:
        # TODO: Download zipped files?
        file_type_desc = (
            "Paired files"
            if file_metadata.file_type == FileTypeEnum.PAIR.value
            else "Grouped files"
        )
        raise HTTPException(
            status_code=400,
            detail=f"{file_type_desc} cannot be downloaded directly. Please download the files separately.",
        )
    if not file_metadata.location:
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(file_metadata.location, filename=file_metadata.name)


@router.get("/{id}/token", response_model=str)
def get_download_token(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID, minutes: int = 1
) -> Any:
    """
    Get signed file download token.
    """
    file_metadata = session.get(File, id)
    if not file_metadata:
        raise HTTPException(status_code=404, detail="File not found")
    if not check_file_access(session, current_user, file_metadata):
        raise HTTPException(status_code=400, detail="Not enough permissions")
    access_token_expires = timedelta(
        minutes=minutes if minutes > 0 and minutes <= 60 * 24 else 1
    )
    return create_access_token(
        str(file_metadata.id), expires_delta=access_token_expires
    )


def _check_bulk_download_count(ids: list[uuid.UUID]) -> None:
    if len(ids) > settings.BULK_DOWNLOAD_MAX_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"Too many files: at most {settings.BULK_DOWNLOAD_MAX_FILES} "
            "files can be downloaded at once",
        )


def _check_bulk_download_size(total_size: int) -> None:
    if total_size > settings.BULK_DOWNLOAD_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"The selected files total {total_size} bytes; at most "
            f"{settings.BULK_DOWNLOAD_MAX_BYTES} bytes can be downloaded at once",
        )


@router.get("/downloads/all/token", response_model=str)
def get_bulk_download_token(
    session: SessionDep,
    current_user: CurrentUser,
    ids: list[uuid.UUID] = Query(..., min_length=1),
    filename: str | None = Query(None, min_length=1, max_length=255),
    minutes: int = 1,
) -> Any:
    """
    Get signed bulk-download token for multiple files.
    """
    ids = list(dict.fromkeys(ids))
    _check_bulk_download_count(ids)
    total_size = 0
    for file_id in ids:
        file_metadata = session.get(File, file_id)
        if not file_metadata:
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")
        if not check_file_access(session, current_user, file_metadata):
            raise HTTPException(status_code=400, detail="Not enough permissions")
        if file_metadata.is_group or file_metadata.file_type == FileTypeEnum.PAIR.value:
            raise HTTPException(
                status_code=400,
                detail=f"File {file_metadata.name} cannot be downloaded directly",
            )
        if not file_metadata.location:
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")
        file_path = Path(file_metadata.location)
        if not file_path.exists():
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")
        total_size += file_path.stat().st_size
    _check_bulk_download_size(total_size)

    ids_csv = ",".join(str(file_id) for file_id in ids)
    safe_filename = _sanitize_bulk_zip_filename(filename)
    token_subject = f"{BULK_DOWNLOAD_TOKEN_PREFIX}{ids_csv}"
    if safe_filename:
        token_subject = f"{token_subject}{BULK_DOWNLOAD_NAME_PREFIX}{safe_filename}"

    access_token_expires = timedelta(minutes=minutes if 0 < minutes <= 60 * 24 else 1)
    return create_access_token(
        token_subject,
        expires_delta=access_token_expires,
    )


def _sanitize_bulk_zip_filename(filename: str | None) -> str | None:
    if not filename:
        return None

    safe_name = sanitise_shell_input(filename).strip("._")
    if not safe_name:
        return None

    max_total_length = 124
    extension = ".zip"
    max_base_length = max_total_length - len(extension)

    if safe_name.lower().endswith(extension):
        safe_name = safe_name[: -len(extension)]

    safe_name = safe_name[:max_base_length].strip("._")
    if not safe_name:
        return None

    return f"{safe_name}{extension}"


def _decode_bulk_download_token(token: str) -> tuple[list[uuid.UUID], str | None]:
    try:
        payload = jwt.decode(
            token, settings.SECRET_KEY, algorithms=[security.ALGORITHM]
        )
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=403, detail="Could not validate credentials"
        ) from exc

    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject.startswith(
        BULK_DOWNLOAD_TOKEN_PREFIX
    ):
        raise HTTPException(status_code=403, detail="Could not validate credentials")

    subject_payload = subject.removeprefix(BULK_DOWNLOAD_TOKEN_PREFIX)
    ids_payload = subject_payload
    filename: str | None = None

    if BULK_DOWNLOAD_NAME_PREFIX in subject_payload:
        ids_payload, raw_filename = subject_payload.split(BULK_DOWNLOAD_NAME_PREFIX, 1)
        filename = _sanitize_bulk_zip_filename(raw_filename)

    raw_ids = [value for value in ids_payload.split(",") if value]
    if not raw_ids:
        raise HTTPException(status_code=403, detail="Could not validate credentials")

    try:
        ids = list(dict.fromkeys(uuid.UUID(value) for value in raw_ids))
    except ValueError as exc:
        raise HTTPException(
            status_code=403, detail="Could not validate credentials"
        ) from exc
    return ids, filename


class _ZipChunks:
    """Write-only sink for ZipFile that hands the written bytes back in pieces.

    Without tell()/seek() ZipFile writes a streamable archive (data
    descriptors after each member), so nothing has to be buffered whole.
    """

    def __init__(self) -> None:
        self._chunks: list[bytes] = []

    def write(self, data: bytes) -> int:
        self._chunks.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    def drain(self) -> bytes:
        data = b"".join(self._chunks)
        self._chunks.clear()
        return data


def _stream_zip(members: list[tuple[Path, str]]) -> Iterator[bytes]:
    sink = _ZipChunks()
    with ZipFile(sink, "w", compression=ZIP_DEFLATED) as zip_file:
        for source_path, archive_name in members:
            # from_file records the size, so members over 2 GiB get ZIP64
            # headers up front.
            info = ZipInfo.from_file(source_path, arcname=archive_name)
            info.compress_type = ZIP_DEFLATED
            with source_path.open("rb") as source, zip_file.open(info, "w") as dest:
                while chunk := source.read(BULK_DOWNLOAD_CHUNK_SIZE):
                    dest.write(chunk)
                    if data := sink.drain():
                        yield data
            if data := sink.drain():
                yield data
    if data := sink.drain():
        yield data


@router.get("/downloads/all/{token}", public=True)
def download_all_files_with_token(session: SessionDep, token: str) -> Any:
    """
    Download multiple files as a single ZIP archive by token.
    """
    ids, filename_from_token = _decode_bulk_download_token(token)
    _check_bulk_download_count(ids)
    members: list[tuple[Path, str]] = []
    used_names: dict[str, int] = {}
    total_size = 0
    for file_id in ids:
        file_metadata = session.get(File, file_id)
        if not file_metadata:
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")
        if file_metadata.is_group or file_metadata.file_type == FileTypeEnum.PAIR.value:
            raise HTTPException(
                status_code=400,
                detail=f"File {file_metadata.name} cannot be downloaded directly",
            )
        if not file_metadata.location:
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")
        file_path = Path(file_metadata.location)
        if not file_path.exists():
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")
        total_size += file_path.stat().st_size
        base_name = file_metadata.name
        duplicate_count = used_names.get(base_name, 0)
        used_names[base_name] = duplicate_count + 1
        if duplicate_count:
            stem = Path(base_name).stem
            suffix = Path(base_name).suffix
            archive_name = f"{stem} ({duplicate_count + 1}){suffix}"
        else:
            archive_name = base_name
        members.append((file_path, archive_name))
    # The files may have grown, or the cap shrunk, since the token was issued.
    _check_bulk_download_size(total_size)

    zip_filename = filename_from_token or "files.zip"
    # Same header FileResponse would build for this name.
    quoted_filename = quote(zip_filename)
    content_disposition = (
        f"attachment; filename*=utf-8''{quoted_filename}"
        if quoted_filename != zip_filename
        else f'attachment; filename="{zip_filename}"'
    )
    return StreamingResponse(
        _stream_zip(members),
        media_type="application/zip",
        headers={"Content-Disposition": content_disposition},
    )


@router.patch("/{id}/rename", action="update", response_model=FilePublic)
def rename_file(
    session: SessionDep,
    current_user: CurrentUser,
    id: uuid.UUID,
    name: str = Query(..., description="New name for the file"),
) -> Any:
    """
    Rename a file.
    """
    file = session.get(File, id)
    if not file:
        raise HTTPException(status_code=404, detail="File not found")

    # Like the other write paths, only the owner may change a file: a shared
    # run lets others read and copy its files, not rename them.
    if file.owner_id != current_user.id:
        raise HTTPException(status_code=400, detail="Not enough permissions")

    if not name.strip():
        raise HTTPException(status_code=400, detail="File name cannot be empty")

    file_metadata = rename_file_crud(session=session, file=file, new_name=name.strip())
    if not file_metadata:
        raise HTTPException(status_code=500, detail="Failed to rename file")
    return file_metadata


@router.get("/download/{token}", public=True)
def download_file_with_token(file_metadata: FileDep) -> Any:
    """
    Download file by token.
    """
    if not file_metadata.location:
        raise HTTPException(status_code=404, detail="File not found")
    file_path = Path(file_metadata.location)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(file_path, filename=file_metadata.name)
