import uuid
from datetime import UTC, datetime, timedelta

from sqlmodel import Session

from app.api.routes.admin_runs import (
    read_admin_run_breakdown,
    read_admin_run_facts,
    read_admin_runs,
)
from app.models import File, Run, RunStatus, Tool, ToolStatus
from app.run_records import record_run
from tests.utils.user import create_random_user
from tests.utils.utils import random_lower_string


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _create_tool(db: Session, *, name: str | None = None) -> Tool:
    tool = Tool(
        name=name or f"tool-{random_lower_string()}",
        command="echo hello",
        enabled=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()
    db.refresh(tool)
    return tool


def _create_run(
    *,
    db: Session,
    owner_id: uuid.UUID,
    tool: Tool,
    status: RunStatus,
    created_at: datetime,
    name: str,
    cpus: int = 2,
) -> Run:
    run = Run(
        name=name,
        status=status,
        created_at=created_at,
        started_at=created_at,
        finished_at=created_at + timedelta(minutes=4),
        cpus=cpus,
        params={"secret": "value"},
        stdout="raw log output",
        command="echo hello",
        notes="private note",
        metrics=[{"cpu": 1}],
        tool_id=tool.id,
        owner_id=owner_id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    record_run(db, run)
    db.commit()
    return run


def _call_runs(db: Session, **overrides):
    params = {
        "session": db,
        "start": None,
        "end": None,
        "owner_id": None,
        "tool_name": None,
        "statuses": None,
        "name": None,
        "order_by": "-created_at",
        "skip": 0,
        "limit": 50,
    }
    params.update(overrides)
    return read_admin_runs(**params)


def test_ledger_filters_summary_and_breakdown(db: Session) -> None:
    first = create_random_user(db)
    second = create_random_user(db)
    tool_a = _create_tool(db, name=f"tool-a-{random_lower_string()}")
    tool_b = _create_tool(db, name=f"tool-b-{random_lower_string()}")
    now = _utc_now()
    _create_run(
        db=db,
        owner_id=first.id,
        tool=tool_a,
        status=RunStatus.completed,
        created_at=now,
        name=f"alpha-{random_lower_string()}",
    )
    _create_run(
        db=db,
        owner_id=first.id,
        tool=tool_b,
        status=RunStatus.failed,
        created_at=now - timedelta(hours=1),
        name=f"beta-{random_lower_string()}",
    )
    _create_run(
        db=db,
        owner_id=second.id,
        tool=tool_a,
        status=RunStatus.completed,
        created_at=now - timedelta(hours=2),
        name=f"gamma-{random_lower_string()}",
    )

    page = _call_runs(db, owner_id=first.id)
    assert page.count == 2
    assert {row.owner_id for row in page.data} == {first.id}
    assert page.summary.total == 2
    assert page.summary.by_status == {"completed": 1, "failed": 1}
    assert page.summary.success_rate_percent == 50.0
    assert page.summary.p50_duration_seconds == 240.0
    assert page.summary.cpu_seconds == 4

    tool_page = _call_runs(db, tool_name=tool_a.name)
    assert tool_page.count == 2
    assert {row.tool_name for row in tool_page.data} == {tool_a.name}

    failed_page = _call_runs(db, owner_id=first.id, statuses=[RunStatus.failed])
    assert failed_page.count == 1
    assert failed_page.data[0].status == RunStatus.failed

    by_tool = read_admin_run_breakdown(
        session=db,
        group_by="tool",
        start=None,
        end=None,
        owner_id=first.id,
        tool_name=None,
        statuses=None,
        name=None,
        limit=25,
    )
    counts = {item.key: item.count for item in by_tool.items}
    assert counts[tool_a.name] == 1
    assert counts[tool_b.name] == 1
    assert sum(counts.values()) == 2

    by_status = read_admin_run_breakdown(
        session=db,
        group_by="status",
        start=None,
        end=None,
        owner_id=first.id,
        tool_name=None,
        statuses=None,
        name=None,
        limit=25,
    )
    status_counts = {item.key: item.count for item in by_status.items}
    assert status_counts["failed"] == 1
    assert status_counts["completed"] == 1


def test_facts_omit_sensitive_and_live_fields(db: Session) -> None:
    owner = create_random_user(db)
    tool = _create_tool(db)
    now = _utc_now()

    input_file = File(
        name="reads.fastq",
        file_type="fastq",
        size=3_000_000_000,
        owner_id=owner.id,
    )
    db.add(input_file)
    db.commit()
    db.refresh(input_file)

    run = Run(
        name=f"provenance-{random_lower_string()}",
        status=RunStatus.completed,
        created_at=now,
        started_at=now,
        finished_at=now + timedelta(minutes=2),
        cpus=4,
        params={"reads": str(input_file.id), "secret": "value"},
        param_files={"reads": [str(input_file.id)]},
        input_file_ids=[str(input_file.id)],
        stdout="raw log output",
        command="echo hello",
        notes="private note",
        metrics=[{"cpu": 1}],
        tool_id=tool.id,
        owner_id=owner.id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    record_run(db, run)
    db.commit()

    facts = read_admin_run_facts(session=db, run_id=run.id)
    dumped = facts.model_dump()

    assert facts.param_keys == ["reads", "secret"]
    assert facts.n_input_files == 1
    assert facts.input_bytes == 3_000_000_000
    assert facts.input_file_types == ["fastq"]
    assert facts.input_files[0].size == 3_000_000_000
    for forbidden in ("params", "stdout", "command", "notes", "metrics", "files"):
        assert forbidden not in dumped
    assert "value" not in str(dumped["param_keys"])
