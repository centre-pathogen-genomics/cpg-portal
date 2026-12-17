import asyncio
import uuid

from sqlmodel import Session

import app.tasks
from app.conda import CondaEnvManger
from app.core.config import settings
from app.models import File, Run, RunStatus, Tool, ToolStatus
from app.tasks import install_tool, run_tool, update_tool
from tests.utils.user import create_random_user
from tests.utils.utils import random_lower_string


def _create_tool(db: Session, status: ToolStatus) -> Tool:
    tool = Tool(
        name=f"tool-{random_lower_string()}",
        command="echo hello",
        post_install="echo update",
        enabled=True,
        status=status,
        conda_env={
            "channels": ["conda-forge"],
            "dependencies": ["python=3.11"],
        },
    )
    db.add(tool)
    db.commit()
    db.refresh(tool)
    return tool


def test_update_tool_task_reruns_only_the_post_install(
    db: Session, monkeypatch
) -> None:
    tool = _create_tool(db, ToolStatus.update_queued)
    calls = {"updated": False, "removed": False, "dispatched": False, "running": False}

    async def fake_update(self) -> str:  # noqa: ARG001
        calls["updated"] = True
        # The queued status becomes the running one before the work starts.
        db.refresh(tool)
        calls["running"] = tool.status == ToolStatus.updating
        return "post-install ran"

    async def fake_remove(self) -> None:  # noqa: ARG001
        calls["removed"] = True

    async def fake_dispatch(session) -> list:  # noqa: ARG001
        calls["dispatched"] = True
        return []

    monkeypatch.setattr(CondaEnvManger, "update", fake_update)
    monkeypatch.setattr(CondaEnvManger, "remove", fake_remove)
    monkeypatch.setattr("app.tasks.dispatch_pending_runs", fake_dispatch)

    assert asyncio.run(update_tool(tool_id=tool.id, session=db)) is True

    db.refresh(tool)
    assert tool.status == ToolStatus.installed
    assert tool.installation_log == "post-install ran"
    # The environment is reused rather than rebuilt, and the runs that waited
    # for it are woken.
    assert calls == {
        "updated": True,
        "removed": False,
        "dispatched": True,
        "running": True,
    }


def test_update_tool_task_skips_a_tool_that_is_not_updating(
    db: Session, monkeypatch
) -> None:
    tool = _create_tool(db, ToolStatus.installed)
    calls: list[str] = []

    async def fake_update(self) -> str:  # noqa: ARG001
        calls.append("update")
        return "ran"

    monkeypatch.setattr(CondaEnvManger, "update", fake_update)

    assert asyncio.run(update_tool(tool_id=tool.id, session=db)) is False
    assert calls == []


def test_run_tool_duplicate_delivery_is_a_no_op(
    db: Session, monkeypatch, tmp_path
) -> None:
    """Two deliveries of the same run: one executes, the other never runs."""
    marker = tmp_path / "marker.txt"
    # A real but cheap run: no sandbox, no conda env, no metrics sampling.
    monkeypatch.setattr(settings, "SANDBOX_ENABLED", False)
    monkeypatch.setattr(settings, "TMP_PATH", str(tmp_path))
    monkeypatch.setattr(settings, "RUN_METRICS_INTERVAL", 0)

    async def fake_broadcast(*args, **kwargs):  # noqa: ANN002, ANN003, ARG001
        return None

    async def fake_dispatch(session) -> list:  # noqa: ARG001
        return []

    monkeypatch.setattr("app.wsmanager.manager.broadcast", fake_broadcast)
    monkeypatch.setattr("app.tasks.dispatch_pending_runs", fake_dispatch)

    owner = create_random_user(db)
    # No conda env: the run must not depend on a conda environment existing.
    tool = Tool(
        name=f"tool-{random_lower_string()}",
        command="echo hello",
        enabled=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()
    run = Run(
        status=RunStatus.pending,
        command=f"echo ran >> {marker}",
        params={},
        tool_id=tool.id,
        owner_id=owner.id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    # First delivery: the run executes and completes.
    assert asyncio.run(run_tool(run.id, run.command, session=db)) is True
    db.refresh(run)
    assert run.status == RunStatus.completed
    assert marker.read_text().splitlines() == ["ran"]

    # The duplicate delivery is a clean no-op: the command is not executed
    # again and the completed run is never flipped to failed.
    assert asyncio.run(run_tool(run.id, run.command, session=db)) is False
    db.refresh(run)
    assert run.status == RunStatus.completed
    assert marker.read_text().splitlines() == ["ran"]


def test_run_tool_follows_undecodable_and_overlong_output(
    db: Session, monkeypatch, tmp_path
) -> None:
    """Output that is not UTF-8, or a line longer than the stream buffer, must
    not end the run's tracking while the command keeps running."""
    monkeypatch.setattr(settings, "SANDBOX_ENABLED", False)
    monkeypatch.setattr(settings, "TMP_PATH", str(tmp_path))
    monkeypatch.setattr(settings, "RUN_METRICS_INTERVAL", 0)

    async def fake_broadcast(*args, **kwargs):  # noqa: ANN002, ANN003, ARG001
        return None

    async def fake_dispatch(session) -> list:  # noqa: ARG001
        return []

    monkeypatch.setattr("app.wsmanager.manager.broadcast", fake_broadcast)
    monkeypatch.setattr("app.tasks.dispatch_pending_runs", fake_dispatch)

    owner = create_random_user(db)
    tool = Tool(
        name=f"tool-{random_lower_string()}",
        command="echo hello",
        enabled=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()
    run = Run(
        status=RunStatus.pending,
        command=(
            "printf 'bad \\377 byte\\n'; head -c 200000 /dev/zero | tr '\\0' x; "
            "echo; echo done"
        ),
        params={},
        tool_id=tool.id,
        owner_id=owner.id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    assert asyncio.run(run_tool(run.id, run.command, session=db)) is True
    db.refresh(run)
    assert run.status == RunStatus.completed
    lines = run.stdout.splitlines()
    assert lines[0] == "bad \ufffd byte"
    assert "".join(lines[1:-1]) == "x" * 200000
    assert lines[-1] == "done"


def test_run_tool_fails_the_run_when_finishing_it_cannot_be_saved(
    db: Session, monkeypatch, tmp_path
) -> None:
    """A database error while saving the finished run marks it failed; it
    must not leave the run `running` for good, holding its CPUs."""
    monkeypatch.setattr(settings, "SANDBOX_ENABLED", False)
    monkeypatch.setattr(settings, "TMP_PATH", str(tmp_path))
    monkeypatch.setattr(settings, "RUN_METRICS_INTERVAL", 0)

    async def fake_broadcast(*args, **kwargs):  # noqa: ANN002, ANN003, ARG001
        return None

    async def fake_dispatch(session) -> list:  # noqa: ARG001
        return []

    real_record_run = app.tasks.record_run
    calls: list[str] = []

    def failing_once(session: Session, run: Run):  # noqa: ANN202
        calls.append(str(run.status))
        if len(calls) == 1:
            # Breaks the commit that sets the run's final status, like the
            # stats row that overflowed INTEGER did.
            session.add(File(name="x", file_type="txt", owner_id=uuid.uuid4()))
            return None
        return real_record_run(session, run)

    monkeypatch.setattr("app.wsmanager.manager.broadcast", fake_broadcast)
    monkeypatch.setattr("app.tasks.dispatch_pending_runs", fake_dispatch)
    monkeypatch.setattr("app.tasks.record_run", failing_once)

    owner = create_random_user(db)
    tool = Tool(
        name=f"tool-{random_lower_string()}",
        command="echo hello",
        enabled=True,
        status=ToolStatus.installed,
    )
    db.add(tool)
    db.commit()
    run = Run(
        status=RunStatus.pending,
        command="echo done",
        params={},
        tool_id=tool.id,
        owner_id=owner.id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    assert asyncio.run(run_tool(run.id, run.command, session=db)) is False
    db.refresh(run)
    assert calls == ["completed", "failed"]
    assert run.status == RunStatus.failed
    assert "An unexpected error occurred" in run.stdout


def test_install_tool_refuses_an_environment_breaking_the_policy(
    db: Session, monkeypatch
) -> None:
    """A tool saved before the channel rules existed is not installed."""
    tool = _create_tool(db, ToolStatus.install_queued)
    tool.conda_env = {"channels": ["attacker"], "dependencies": ["python=3.11"]}
    db.add(tool)
    db.commit()

    async def must_not_create(self) -> str:  # noqa: ARG001
        raise AssertionError("the environment must not be created")

    monkeypatch.setattr(CondaEnvManger, "create", must_not_create)

    assert asyncio.run(install_tool(tool.id, session=db)) is False
    db.refresh(tool)
    assert tool.status == ToolStatus.failed
    assert "Install refused" in (tool.installation_log or "")
    assert "attacker" in (tool.installation_log or "")


def test_install_tool_logs_all_output_when_the_post_install_fails(
    db: Session, monkeypatch, tmp_path
) -> None:
    """A failed post-install keeps the environment's output and its exit status:
    a command killed or exiting silently has printed nothing else."""
    tool = _create_tool(db, ToolStatus.install_queued)

    async def fake_mamba(self, cmd, cwd=None, env=None) -> tuple[int, str]:  # noqa: ARG001
        self.path.mkdir()
        return 0, "Transaction finished"

    async def killed_post_install(prefix, command) -> tuple[int, str]:  # noqa: ARG001
        return 137, "[INFO] Will now try install dependencies."

    monkeypatch.setattr(settings, "CONDA_PATH", str(tmp_path))
    monkeypatch.setattr(CondaEnvManger, "_run_command", fake_mamba)
    monkeypatch.setattr("app.tasks.post_install_runner", lambda: killed_post_install)

    assert asyncio.run(install_tool(tool.id, session=db)) is False

    db.refresh(tool)
    assert tool.status == ToolStatus.failed
    log = tool.installation_log or ""
    assert "Transaction finished" in log
    assert "Will now try install dependencies" in log
    assert "exit code 137, killed by SIGKILL" in log
    assert not (tmp_path / str(tool.id)).exists()
