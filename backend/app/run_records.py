"""Keeping a copy of finished runs, so the statistics outlive them.

The admin stats are generated from the runs, and the runs belong to their
owners - a user may delete them. Without a copy the numbers would drop with the
rows, so every run that reaches a terminal status is recorded here and the stats
are read from the records instead.
"""

import uuid
from collections.abc import Iterable
from typing import Any

from sqlmodel import Session, col, select

from app.models import File, Run, RunRecord, RunStatus

TERMINAL_STATUSES = frozenset(
    {RunStatus.completed, RunStatus.failed, RunStatus.cancelled}
)

# The projection this module writes. Bump when the fact columns change, so a
# backfill can find rows written by an older projection.
FACTS_VERSION = 2


def is_terminal(status: RunStatus | str) -> bool:
    """Whether a run in this status is finished, rather than still going."""
    if isinstance(status, RunStatus):
        return status in TERMINAL_STATUSES
    return status in {status.value for status in TERMINAL_STATUSES}


def _uuid_list(values: Iterable[object]) -> list[uuid.UUID]:
    seen: set[uuid.UUID] = set()
    ids: list[uuid.UUID] = []
    for item in values:
        try:
            file_id = item if isinstance(item, uuid.UUID) else uuid.UUID(str(item))
        except (TypeError, ValueError):
            continue
        if file_id not in seen:
            seen.add(file_id)
            ids.append(file_id)
    return ids


def _param_file_ids(run: Run) -> list[uuid.UUID]:
    """Every id a file parameter was given, in parameter order."""
    values: list[object] = []
    for value in (run.param_files or {}).values():
        if isinstance(value, list | tuple):
            values.extend(value)
        elif value is not None:
            values.append(value)
    return _uuid_list(values)


def _leaf_ids(run: Run) -> list[uuid.UUID]:
    """The files the worker actually mounted.

    `input_file_ids` expands groups to their children; older runs may only have
    `param_files`, whose ids can include a group parent.
    """
    return _uuid_list(run.input_file_ids or []) or _param_file_ids(run)


def _input_facts(
    session: Session, ids: Iterable[uuid.UUID]
) -> tuple[int, int | None, list[str], list[dict[str, Any]]]:
    """Count, total bytes, file types and per-file metadata of the inputs."""
    file_ids = list(ids)
    if not file_ids:
        return 0, None, [], []

    files = session.exec(select(File).where(col(File.id).in_(file_ids))).all()
    by_id = {file.id: file for file in files}
    metadata = []
    for file_id in file_ids:
        file = by_id.get(file_id)
        metadata.append(
            {
                "id": str(file_id),
                "size": file.size if file else None,
                "file_type": file.file_type if file else None,
            }
        )

    sizes = [entry["size"] for entry in metadata if isinstance(entry["size"], int)]
    types = sorted(
        {str(entry["file_type"]) for entry in metadata if entry["file_type"]}
    )
    return len(file_ids), sum(sizes) if sizes else None, types, metadata


def record_run(session: Session, run: Run) -> RunRecord:
    """
    Copy, or refresh, the stats record of a finished run.

    Called wherever a run reaches a terminal status. Keyed by the run's id, so
    calling it twice is harmless, and it does not commit: the caller's commit
    writes the record with the run itself.
    """
    record = session.get(RunRecord, run.id)
    if record is None:
        record = RunRecord(id=run.id, owner_id=run.owner_id, status=run.status)
    record.owner_id = run.owner_id
    record.tool_id = run.tool_id
    record.tool_name = run.tool.name if run.tool else ""
    record.tool_version = run.tool_version
    record.status = run.status
    record.cpus = run.cpus
    record.params = dict(run.params or {})
    record.name = run.name
    record.tags = list(run.tags or [])
    record.data = [item.model_dump() for item in (run.data or [])]
    record.param_files = dict(run.param_files or {})
    record.duration_seconds = (
        (run.finished_at - run.started_at).total_seconds()
        if run.started_at is not None and run.finished_at is not None
        else None
    )
    (
        record.n_input_files,
        record.input_bytes,
        record.input_file_types,
        record.input_files,
    ) = _input_facts(session, _leaf_ids(run))
    record.facts_version = FACTS_VERSION
    record.created_at = run.created_at
    record.started_at = run.started_at
    record.finished_at = run.finished_at
    session.add(record)
    return record
