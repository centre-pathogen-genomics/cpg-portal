"""Cross-owner run ledger for administrators.

The dashboard's aggregate numbers come from ``stats.py``; this module is the
row-level view behind them. It is read-only and deliberately narrow: rows and
facts never include parameter values, stdout, command lines, notes or file
listings. Opening a run's own page stays owner-or-shared, and mutations stay
with the owner.
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import HTTPException, Query
from sqlalchemy import case
from sqlmodel import Session, SQLModel, func, select

from app.api.deps import SessionDep
from app.api.permission_router import PermissionAPIRouter
from app.models import Run, RunRecord, RunStatus, Tool, User

router = PermissionAPIRouter(resource="runs")

SORT_COLUMNS = {
    "created_at": Run.created_at,
    "started_at": Run.started_at,
    "finished_at": Run.finished_at,
    "name": Run.name,
    "status": Run.status,
}

GroupBy = Literal["owner", "tool", "status", "day"]

# Wall clock of a finished run. Rows still running have no duration.
_DURATION = func.extract("epoch", Run.finished_at) - func.extract(
    "epoch", Run.started_at
)


class AdminRunRow(SQLModel):
    id: uuid.UUID
    name: str | None = None
    tool_id: uuid.UUID
    tool_name: str
    tool_version: str = ""
    owner_id: uuid.UUID
    owner_email: str
    owner_name: str | None = None
    status: RunStatus
    shared: bool = False
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = None
    cpus: int = 1
    # The input snapshot is written when a run finishes; a live run shows none.
    n_input_files: int = 0
    input_bytes: int | None = None
    input_file_types: list[str] = []


class AdminRunsSummary(SQLModel):
    total: int
    by_status: dict[str, int]
    success_rate_percent: float
    average_duration_seconds: float | None = None
    p50_duration_seconds: float | None = None
    p95_duration_seconds: float | None = None
    cpu_seconds: int = 0
    input_bytes: int = 0


class AdminRunsPage(SQLModel):
    data: list[AdminRunRow]
    count: int
    summary: AdminRunsSummary


class AdminBreakdownItem(SQLModel):
    key: str
    label: str
    count: int
    failed: int
    success_rate_percent: float
    average_duration_seconds: float | None = None
    cpu_seconds: int = 0


class AdminRunBreakdown(SQLModel):
    group_by: GroupBy
    items: list[AdminBreakdownItem]


class AdminRunInput(SQLModel):
    id: str
    size: int | None = None
    file_type: str | None = None


class AdminRunFacts(SQLModel):
    id: uuid.UUID
    name: str | None = None
    tool_name: str
    tool_version: str = ""
    owner_email: str
    owner_name: str | None = None
    status: RunStatus
    shared: bool = False
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = None
    cpus: int = 1
    tags: list[str]
    # Database versions the run mounted; their metadata, not its inputs.
    database_selections: list[dict[str, Any]]
    # The parameter names only, never their values.
    param_keys: list[str]
    n_input_files: int
    input_bytes: int | None
    input_file_types: list[str]
    input_files: list[AdminRunInput]


def _filters(
    *,
    start: datetime | None,
    end: datetime | None,
    owner_id: uuid.UUID | None,
    tool_name: str | None,
    statuses: list[RunStatus] | None,
    name: str | None,
) -> list[Any]:
    filters: list[Any] = []
    if start:
        filters.append(Run.created_at >= start)
    if end:
        filters.append(Run.created_at <= end)
    if owner_id:
        filters.append(Run.owner_id == owner_id)
    if tool_name:
        filters.append(Tool.name == tool_name)
    if statuses:
        filters.append(Run.status.in_(statuses))
    if name:
        filters.append(Run.name.icontains(name, autoescape=True))
    return filters


def _validate_range(start: datetime | None, end: datetime | None) -> None:
    if start and end and start > end:
        raise HTTPException(status_code=400, detail="start must be before end")


def _joined():
    """Run with its tool, owner and durable input snapshot."""
    return (
        select(
            Run,
            Tool.name,
            User.email,
            User.full_name,
            RunRecord.n_input_files,
            RunRecord.input_bytes,
            RunRecord.input_file_types,
            RunRecord.duration_seconds,
        )
        .join(Tool, Tool.id == Run.tool_id)
        .join(User, User.id == Run.owner_id)
        .outerjoin(RunRecord, RunRecord.id == Run.id)
    )


def _summary(session: Session, filters: list[Any]) -> AdminRunsSummary:
    totals = session.exec(
        select(
            func.count(Run.id),
            func.sum(Run.cpus),
            func.avg(_DURATION),
            func.percentile_cont(0.5).within_group(_DURATION),
            func.percentile_cont(0.95).within_group(_DURATION),
            func.sum(RunRecord.input_bytes),
        )
        .select_from(Run)
        .join(Tool, Tool.id == Run.tool_id)
        .join(User, User.id == Run.owner_id)
        .outerjoin(RunRecord, RunRecord.id == Run.id)
        .where(*filters)
    ).one()
    total = int(totals[0] or 0)

    by_status = {
        status.value: count
        for status, count in session.exec(
            select(Run.status, func.count(Run.id))
            .select_from(Run)
            .join(Tool, Tool.id == Run.tool_id)
            .join(User, User.id == Run.owner_id)
            .where(*filters)
            .group_by(Run.status)
        ).all()
    }
    finished = by_status.get("completed", 0) + by_status.get("failed", 0)
    success_rate = by_status.get("completed", 0) / finished * 100 if finished else 0.0

    def _seconds(value: float | None) -> float | None:
        return round(float(value), 1) if value is not None else None

    return AdminRunsSummary(
        total=total,
        by_status=by_status,
        success_rate_percent=round(success_rate, 2),
        average_duration_seconds=_seconds(totals[2]),
        p50_duration_seconds=_seconds(totals[3]),
        p95_duration_seconds=_seconds(totals[4]),
        cpu_seconds=int(totals[1] or 0),
        input_bytes=int(totals[5] or 0),
    )


@router.get("/", action="read_all", response_model=AdminRunsPage)
def read_admin_runs(
    session: SessionDep,
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    owner_id: uuid.UUID | None = Query(default=None),
    tool_name: str | None = Query(default=None, min_length=1, max_length=255),
    statuses: list[RunStatus] | None = Query(default=None),
    name: str | None = Query(default=None, min_length=1, max_length=255),
    order_by: str = Query(default="-created_at", pattern=r"^-?[a-zA-Z_]+$"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
) -> AdminRunsPage:
    """
    Page through every user's runs with filters, plus a summary.

    A dedicated ``runs:read_all`` grant covers the row-level view; the
    aggregate stats stay on ``stats:read``.
    """
    _validate_range(start, end)

    descending = order_by.startswith("-")
    column = SORT_COLUMNS.get(order_by[1:] if descending else order_by)
    if column is None:
        raise HTTPException(status_code=400, detail=f"Invalid column: {order_by}")
    order_expression = column.desc() if descending else column.asc()

    filters = _filters(
        start=start,
        end=end,
        owner_id=owner_id,
        tool_name=tool_name,
        statuses=statuses,
        name=name,
    )
    count = session.exec(
        select(func.count(Run.id))
        .select_from(Run)
        .join(Tool, Tool.id == Run.tool_id)
        .join(User, User.id == Run.owner_id)
        .where(*filters)
    ).one()

    rows = session.exec(
        _joined()
        .where(*filters)
        .order_by(order_expression, Run.id)
        .offset(skip)
        .limit(limit)
    ).all()

    data = []
    for row in rows:
        run = row[0]
        duration = row[7]
        if (
            duration is None
            and run.started_at is not None
            and run.finished_at is not None
        ):
            duration = (run.finished_at - run.started_at).total_seconds()
        data.append(
            AdminRunRow(
                id=run.id,
                name=run.name,
                tool_id=run.tool_id,
                tool_name=row[1],
                tool_version=run.tool_version,
                owner_id=run.owner_id,
                owner_email=row[2],
                owner_name=row[3],
                status=run.status,
                shared=run.shared,
                created_at=run.created_at,
                started_at=run.started_at,
                finished_at=run.finished_at,
                duration_seconds=duration,
                cpus=run.cpus,
                n_input_files=row[4] or 0,
                input_bytes=row[5],
                input_file_types=list(row[6] or []),
            )
        )

    return AdminRunsPage(data=data, count=count, summary=_summary(session, filters))


@router.get("/breakdown", action="read_all", response_model=AdminRunBreakdown)
def read_admin_run_breakdown(
    session: SessionDep,
    group_by: GroupBy = Query(default="owner"),
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    owner_id: uuid.UUID | None = Query(default=None),
    tool_name: str | None = Query(default=None, min_length=1, max_length=255),
    statuses: list[RunStatus] | None = Query(default=None),
    name: str | None = Query(default=None, min_length=1, max_length=255),
    limit: int = Query(default=25, ge=1, le=100),
) -> AdminRunBreakdown:
    """
    Group the filtered runs by owner, tool, status or day.

    The same filters as the ledger, so a clicked group narrows to its rows.
    """
    _validate_range(start, end)
    filters = _filters(
        start=start,
        end=end,
        owner_id=owner_id,
        tool_name=tool_name,
        statuses=statuses,
        name=name,
    )
    failed = func.sum(case((Run.status == RunStatus.failed, 1), else_=0))

    if group_by == "owner":
        query = (
            select(
                Run.owner_id,
                User.email,
                User.full_name,
                func.count(Run.id),
                failed,
                func.avg(_DURATION),
                func.sum(Run.cpus),
            )
            .select_from(Run)
            .join(Tool, Tool.id == Run.tool_id)
            .join(User, User.id == Run.owner_id)
            .where(*filters)
            .group_by(Run.owner_id, User.email, User.full_name)
            .order_by(func.count(Run.id).desc())
            .limit(limit)
        )
        items = [
            AdminBreakdownItem(
                key=str(row[0]),
                label=row[2] or row[1],
                count=int(row[3]),
                failed=int(row[4] or 0),
                success_rate_percent=0.0,
                average_duration_seconds=float(row[5]) if row[5] is not None else None,
                cpu_seconds=int(row[6] or 0),
            )
            for row in session.exec(query).all()
        ]
    elif group_by == "tool":
        query = (
            select(
                Tool.name,
                func.count(Run.id),
                failed,
                func.avg(_DURATION),
                func.sum(Run.cpus),
            )
            .select_from(Run)
            .join(Tool, Tool.id == Run.tool_id)
            .join(User, User.id == Run.owner_id)
            .where(*filters)
            .group_by(Tool.name)
            .order_by(func.count(Run.id).desc())
            .limit(limit)
        )
        items = [
            AdminBreakdownItem(
                key=row[0],
                label=row[0],
                count=int(row[1]),
                failed=int(row[2] or 0),
                success_rate_percent=0.0,
                average_duration_seconds=float(row[3]) if row[3] is not None else None,
                cpu_seconds=int(row[4] or 0),
            )
            for row in session.exec(query).all()
        ]
    elif group_by == "status":
        query = (
            select(Run.status, func.count(Run.id), func.sum(Run.cpus))
            .select_from(Run)
            .join(Tool, Tool.id == Run.tool_id)
            .join(User, User.id == Run.owner_id)
            .where(*filters)
            .group_by(Run.status)
        )
        items = [
            AdminBreakdownItem(
                key=row[0].value,
                label=row[0].value,
                count=int(row[1]),
                failed=int(row[1]) if row[0] == RunStatus.failed else 0,
                success_rate_percent=0.0,
                cpu_seconds=int(row[2] or 0),
            )
            for row in session.exec(query).all()
        ]
        items.sort(key=lambda item: item.count, reverse=True)
    else:
        day = func.date_trunc("day", Run.created_at).label("day")
        query = (
            select(
                day, func.count(Run.id), failed, func.avg(_DURATION), func.sum(Run.cpus)
            )
            .select_from(Run)
            .join(Tool, Tool.id == Run.tool_id)
            .join(User, User.id == Run.owner_id)
            .where(*filters)
            .group_by(day)
            .order_by(day.asc())
            .limit(limit)
        )
        items = [
            AdminBreakdownItem(
                key=row[0].date().isoformat(),
                label=row[0].date().isoformat(),
                count=int(row[1]),
                failed=int(row[2] or 0),
                success_rate_percent=0.0,
                average_duration_seconds=float(row[3]) if row[3] is not None else None,
                cpu_seconds=int(row[4] or 0),
            )
            for row in session.exec(query).all()
        ]

    for item in items:
        finished = item.count
        item.success_rate_percent = (
            round((finished - item.failed) / finished * 100, 2) if finished else 0.0
        )

    return AdminRunBreakdown(group_by=group_by, items=items)


@router.get("/{run_id}/facts", action="read_all", response_model=AdminRunFacts)
def read_admin_run_facts(
    session: SessionDep,
    run_id: uuid.UUID,
) -> AdminRunFacts:
    """
    One run's facts for the ledger's detail panel.

    Names, timings, sizes and parameter keys; never values, stdout, the
    command, notes, metrics or output files.
    """
    row = session.exec(
        select(Run, Tool.name, User.email, User.full_name, RunRecord)
        .join(Tool, Tool.id == Run.tool_id)
        .join(User, User.id == Run.owner_id)
        .outerjoin(RunRecord, RunRecord.id == Run.id)
        .where(Run.id == run_id)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Run not found")

    run, tool_name, owner_email, owner_name, record = row
    duration = record.duration_seconds if record else None
    if duration is None and run.started_at is not None and run.finished_at is not None:
        duration = (run.finished_at - run.started_at).total_seconds()

    input_files = [
        AdminRunInput(
            id=str(item.get("id", "")),
            size=item.get("size") if isinstance(item.get("size"), int) else None,
            file_type=(
                str(item["file_type"]) if item.get("file_type") is not None else None
            ),
        )
        for item in (record.input_files if record else []) or []
    ]

    return AdminRunFacts(
        id=run.id,
        name=run.name,
        tool_name=tool_name,
        tool_version=run.tool_version,
        owner_email=owner_email,
        owner_name=owner_name,
        status=run.status,
        shared=run.shared,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_seconds=duration,
        cpus=run.cpus,
        tags=list(run.tags or []),
        database_selections=[item.model_dump() for item in (run.data or [])],
        param_keys=sorted((run.params or {}).keys()),
        n_input_files=record.n_input_files if record else 0,
        input_bytes=record.input_bytes if record else None,
        input_file_types=list(record.input_file_types or []) if record else [],
        input_files=input_files,
    )
