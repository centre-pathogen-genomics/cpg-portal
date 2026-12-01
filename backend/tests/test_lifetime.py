import asyncio
import threading
import uuid
from datetime import datetime
from types import SimpleNamespace

from sqlalchemy import text
from sqlmodel import Session

from app import lifetime
from app.core.app_settings import get_or_create_app_settings
from app.core.db import engine
from app.models import Run, RunStatus, Tool, ToolStatus
from app.scheduling import DISPATCH_LOCK_KEY
from tests.utils.user import create_random_user
from tests.utils.utils import random_lower_string


async def _fake_data_kiq(version_id: uuid.UUID):
    return SimpleNamespace(task_id=f"data-task-{version_id}")


def test_recover_interrupted_tasks_requeues_and_marks_interrupted(
    monkeypatch, db: Session
) -> None:
    run_task_ids: list[uuid.UUID] = []
    install_task_ids: list[uuid.UUID] = []
    update_task_ids: list[uuid.UUID] = []

    async def fake_run_kiq(run_id: uuid.UUID, _command: str | None):
        run_task_ids.append(run_id)
        return SimpleNamespace(task_id=f"run-task-{run_id}")

    async def fake_install_kiq(tool_id: uuid.UUID):
        install_task_ids.append(tool_id)
        return SimpleNamespace(task_id=f"install-task-{tool_id}")

    async def fake_update_kiq(tool_id: uuid.UUID):
        update_task_ids.append(tool_id)
        return SimpleNamespace(task_id=f"update-task-{tool_id}")

    monkeypatch.setattr("app.tasks.run_tool.kiq", fake_run_kiq)
    monkeypatch.setattr(lifetime.install_tool, "kiq", fake_install_kiq)
    monkeypatch.setattr(lifetime.update_tool, "kiq", fake_update_kiq)
    monkeypatch.setattr(lifetime.install_database_version, "kiq", _fake_data_kiq)

    app_settings = get_or_create_app_settings(db)
    app_settings.queue_paused = False
    app_settings.queue_pause_reason = None
    app_settings.queue_paused_at = None
    db.add(app_settings)
    db.commit()

    owner = create_random_user(db)
    pending_tool = Tool(
        name=f"pending-tool-{random_lower_string()}",
        command="echo pending",
        enabled=True,
        status=ToolStatus.installed,
    )
    running_tool = Tool(
        name=f"running-tool-{random_lower_string()}",
        command="echo running",
        enabled=True,
        status=ToolStatus.installed,
    )
    queued_tool = Tool(
        name=f"queued-install-{random_lower_string()}",
        command="echo install",
        enabled=True,
        status=ToolStatus.install_queued,
        installation_log="old log",
    )
    installing_tool = Tool(
        name=f"installing-tool-{random_lower_string()}",
        command="echo install",
        enabled=True,
        status=ToolStatus.installing,
    )
    updating_tool = Tool(
        name=f"updating-tool-{random_lower_string()}",
        command="echo install",
        post_install="echo update",
        enabled=True,
        status=ToolStatus.updating,
    )
    queued_update_tool = Tool(
        name=f"queued-update-{random_lower_string()}",
        command="echo install",
        post_install="echo update",
        enabled=True,
        status=ToolStatus.update_queued,
        installation_log="Update queued.",
    )
    db.add(pending_tool)
    db.add(running_tool)
    db.add(queued_tool)
    db.add(installing_tool)
    db.add(updating_tool)
    db.add(queued_update_tool)
    db.commit()

    pending_run = Run(
        status=RunStatus.pending,
        created_at=datetime.utcnow(),
        command="echo pending",
        params={},
        tool_id=pending_tool.id,
        owner_id=owner.id,
    )
    running_run = Run(
        status=RunStatus.running,
        created_at=datetime.utcnow(),
        started_at=datetime.utcnow(),
        command="echo running",
        params={},
        tool_id=running_tool.id,
        owner_id=owner.id,
    )
    db.add(pending_run)
    db.add(running_run)
    db.commit()

    asyncio.run(lifetime.recover_interrupted_tasks(db))

    db.refresh(pending_run)
    db.refresh(running_run)
    db.refresh(queued_tool)
    db.refresh(installing_tool)
    db.refresh(updating_tool)

    assert pending_run.id in run_task_ids
    # Membership, not equality: recovery restarts every queued install in the
    # database, and the suite reuses one database across tests.
    assert queued_tool.id in install_task_ids
    assert pending_run.status == RunStatus.pending
    assert pending_run.taskiq_id == f"run-task-{pending_run.id}"
    assert running_run.status == RunStatus.cancelled
    assert running_run.stdout == "Run was cancelled due to server restart."
    assert queued_tool.status == ToolStatus.install_queued
    assert queued_tool.installation_log == (
        f"Tool installation task install-task-{queued_tool.id} "
        "restarted after server startup."
    )
    assert installing_tool.status == ToolStatus.failed
    assert installing_tool.installation_log == (
        "Tool installation was interrupted by server restart. "
        "Please retry installation."
    )
    # An interrupted update may have left partial data behind, so the tool is
    # not trusted until it is updated again.
    assert updating_tool.status == ToolStatus.failed
    assert updating_tool.installation_log == (
        "Tool update was interrupted by server restart and may have left "
        "partial data behind. Please retry the update."
    )
    # An update that never started is handed to the worker again.
    assert queued_update_tool.id in update_task_ids
    assert queued_update_tool.status == ToolStatus.update_queued
    assert queued_update_tool.installation_log == (
        f"Tool update task update-task-{queued_update_tool.id} "
        "restarted after server startup."
    )


def test_recover_interrupted_tasks_does_not_requeue_pending_runs_when_paused(
    monkeypatch, db: Session
) -> None:
    run_task_ids: list[uuid.UUID] = []

    async def fake_run_kiq(run_id: uuid.UUID, _command: str | None):
        run_task_ids.append(run_id)
        return SimpleNamespace(task_id=f"run-task-{run_id}")

    async def fake_install_kiq(tool_id: uuid.UUID):
        return SimpleNamespace(task_id=f"install-task-{tool_id}")

    async def fake_update_kiq(tool_id: uuid.UUID):
        return SimpleNamespace(task_id=f"update-task-{tool_id}")

    monkeypatch.setattr("app.tasks.run_tool.kiq", fake_run_kiq)
    monkeypatch.setattr(lifetime.install_tool, "kiq", fake_install_kiq)
    monkeypatch.setattr(lifetime.update_tool, "kiq", fake_update_kiq)
    monkeypatch.setattr(lifetime.install_database_version, "kiq", _fake_data_kiq)

    app_settings = get_or_create_app_settings(db)
    app_settings.queue_paused = True
    db.add(app_settings)
    db.commit()

    owner = create_random_user(db)
    tool = Tool(
        name=f"paused-pending-tool-{random_lower_string()}",
        command="echo pending",
        enabled=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()

    pending_run = Run(
        status=RunStatus.pending,
        created_at=datetime.utcnow(),
        command="echo pending",
        params={},
        tool_id=tool.id,
        owner_id=owner.id,
    )
    db.add(pending_run)
    db.commit()

    try:
        asyncio.run(lifetime.recover_interrupted_tasks(db))
    finally:
        app_settings.queue_paused = False
        app_settings.queue_pause_reason = None
        app_settings.queue_paused_at = None
        db.add(app_settings)
        db.commit()

    db.refresh(pending_run)

    assert pending_run.taskiq_id is None
    assert pending_run.status == RunStatus.pending
    assert pending_run.id not in run_task_ids


def test_recovery_holds_the_dispatch_lock_while_redispatching(
    monkeypatch, db: Session
) -> None:
    """Two replicas booting at once must not double-dispatch: recovery and
    the re-dispatch run under the advisory dispatch lock."""
    app_settings = get_or_create_app_settings(db)
    app_settings.queue_paused = False
    app_settings.queue_pause_reason = None
    app_settings.queue_paused_at = None
    db.add(app_settings)
    db.commit()

    owner = create_random_user(db)
    tool = Tool(
        name=f"lock-tool-{random_lower_string()}",
        command="echo pending",
        enabled=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()

    pending_run = Run(
        status=RunStatus.pending,
        created_at=datetime.utcnow(),
        command="echo pending",
        params={},
        tool_id=tool.id,
        owner_id=owner.id,
    )
    db.add(pending_run)
    db.commit()

    kiq_called = threading.Event()
    release_kiq = threading.Event()

    async def fake_run_kiq(run_id: uuid.UUID, _command: str | None):
        # Park inside the delivery while the recovery transaction still holds
        # the dispatch lock, so the caller can observe the lock from a
        # separate connection.
        kiq_called.set()
        release_kiq.wait(timeout=10)
        return SimpleNamespace(task_id=f"run-task-{run_id}")

    async def fake_install_kiq(tool_id: uuid.UUID):  # noqa: ARG001
        return SimpleNamespace(task_id=f"install-task-{tool_id}")

    async def fake_update_kiq(tool_id: uuid.UUID):  # noqa: ARG001
        return SimpleNamespace(task_id=f"update-task-{tool_id}")

    monkeypatch.setattr("app.tasks.run_tool.kiq", fake_run_kiq)
    monkeypatch.setattr(lifetime.install_tool, "kiq", fake_install_kiq)
    monkeypatch.setattr(lifetime.update_tool, "kiq", fake_update_kiq)
    monkeypatch.setattr(lifetime.install_database_version, "kiq", _fake_data_kiq)

    errors: list[BaseException] = []

    def _run_recovery() -> None:
        try:
            asyncio.run(lifetime.recover_interrupted_tasks(db))
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    thread = threading.Thread(target=_run_recovery)
    thread.start()
    try:
        assert kiq_called.wait(timeout=10)
        # The recovery is parked mid-dispatch, so its advisory lock is held: a
        # separate connection must not be able to take it.
        with Session(engine) as other:
            taken = other.execute(
                text("SELECT pg_try_advisory_xact_lock(:key)"),
                {"key": DISPATCH_LOCK_KEY},
            ).scalar_one()
        assert taken is False
    finally:
        release_kiq.set()
        thread.join(timeout=10)

    assert not thread.is_alive()
    assert errors == []
    db.refresh(pending_run)
    assert pending_run.taskiq_id == f"run-task-{pending_run.id}"
