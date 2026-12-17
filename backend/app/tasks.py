import asyncio
import json
import os
import shutil
import signal
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated

from sqlalchemy import text
from sqlmodel import Session, select
from taskiq import TaskiqDepends

from app import databases as data_module
from app import sandbox
from app.api.deps import get_db
from app.conda import CondaEnvManger, CondaEnvMangerError, environment_policy_problems
from app.core.app_settings import get_or_create_app_settings
from app.core.config import settings
from app.core.db import engine
from app.crud import save_file
from app.metrics import read_tree
from app.models import (
    Database,
    DatabaseStatus,
    DatabaseVersion,
    File,
    Run,
    RunStatus,
    SetupFile,
    Target,
    Tool,
    ToolNetwork,
    ToolStatus,
)
from app.run_records import is_terminal, record_run
from app.run_spec import (
    input_file_name,
    render_target_path,
    render_template,
    sanitise_shell_input,
    setup_file_values,
)
from app.scheduling import dispatch_pending_runs
from app.tkq import broker
from app.utils import generate_run_finished_email, send_email
from app.wsmanager import manager

SessionDep = Annotated[Session, TaskiqDepends(get_db)]

# Run output is read in chunks of this size. A line longer than
# MAX_LOG_LINE_BYTES is logged in pieces instead of being held until it ends.
LOG_CHUNK_BYTES = 64 * 1024
MAX_LOG_LINE_BYTES = 64 * 1024

WORK_SUBDIR = "work"
INPUTS_SUBDIR = "inputs"
TMP_SUBDIR = "tmp"


@dataclass(frozen=True)
class RunDirs:
    """Directories backing a single run."""

    work: Path
    """Working directory of the tool, bind mounted read-write at /work."""

    inputs: Path
    """Read-only bind mount targets for the run's input files."""

    tmp: Path
    """Scratch directory of the tool, bind mounted read-write at /tmp."""


async def run_command_in_subprocess(
    session: Session, run_id: uuid.UUID, argv: list[str], work_dir: Path
) -> tuple[int, str]:
    """
    Run a command in an asynchronous subprocess, capture its stdout in real time,
    and update logs to the DB as output is generated.

    Args:
        session (Session): Database session.
        run_id (uuid.UUID): Unique ID of the run.
        argv (list[str]): The command to execute, as an argument vector.
        work_dir (Path): Working directory for the subprocess.

    Returns:
        Tuple[int, str]: (Exit code, full concatenated stdout output)
    """
    print(f"Preparing to execute command safely for Run(id={run_id})")

    # Start the subprocess with stdout piped.
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=work_dir,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,  # Prevents orphaned subprocesses
    )

    print(f"Run(id={run_id}) started with PID: {process.pid}")
    log_lines = []  # Buffer to store logs in memory

    def record_line(line: str) -> None:
        print(line)
        log_lines.append(line)

    async def publish_line(run: Run, line: str) -> None:
        # Update the DB immediately
        try:
            session.refresh(run)
            run.stdout = (run.stdout or "") + line + "\n"
            session.add(run)
            session.commit()
            await manager.broadcast(json.dumps({"log": line}), str(run_id))
        except Exception as e:
            print(f"DB update error for Run(id={run_id}): {e}")

    async def read_stdout() -> None:
        assert process.stdout is not None
        run = session.execute(select(Run).where(Run.id == run_id)).scalar_one()
        # Read output as it becomes available. Tool output is not trusted to be
        # UTF-8, nor to end its lines.
        pending = b""
        while True:
            chunk = await process.stdout.read(LOG_CHUNK_BYTES)
            if chunk:
                pending += chunk
                *lines, pending = pending.split(b"\n")
                if len(pending) > MAX_LOG_LINE_BYTES:
                    lines.append(pending)
                    pending = b""
            else:
                lines = [pending] if pending else []
            for raw in lines:
                line = raw.decode(errors="replace").rstrip()
                record_line(line)
                await publish_line(run, line)
            if not chunk:
                break  # EOF reached

    async def monitor_cancellation():
        # Periodically check if the run status has been changed to 'cancelled'
        while process.returncode is None:
            run = session.execute(select(Run).where(Run.id == run_id)).scalar_one()
            session.refresh(run)
            if run.status == "cancelled":
                print(f"Run(id={run_id}) was cancelled. Terminating process group.")
                os.killpg(process.pid, signal.SIGTERM)
                # Give the process a moment to clean up
                await asyncio.sleep(3)
                if process.returncode is None:
                    print(f"Run(id={run_id}) did not terminate; sending SIGKILL.")
                    os.killpg(process.pid, signal.SIGKILL)
                break
            await asyncio.sleep(1)

    async def sample_metrics():
        """Record what the command's process tree is using, until it finishes."""
        interval = settings.RUN_METRICS_INTERVAL
        if interval <= 0:
            return

        started = time.monotonic()
        seen: dict[int, float] = {}
        samples: list[dict] = []
        last = started

        while process.returncode is None:
            await asyncio.sleep(interval)
            if process.returncode is not None:
                break
            now = time.monotonic()
            elapsed = now - last
            if elapsed <= 0:
                continue
            last = now

            reading = await asyncio.to_thread(read_tree, process.pid, seen)
            if reading is None:
                continue

            samples.append(
                {
                    "t": round(now - started, 1),
                    "cpu": round(reading.cpu_seconds / elapsed * 100, 1),
                    "rss": reading.rss_bytes,
                    "procs": reading.processes,
                    "threads": reading.threads,
                    "read": reading.read_bytes,
                    "write": reading.write_bytes,
                }
            )
            if len(samples) >= settings.RUN_METRICS_MAX_SAMPLES:
                # Keep the shape of a long run without growing the row forever.
                del samples[1::2]

            # Its own session: the run's own is busy streaming logs.
            with Session(engine) as metrics_session:
                metrics_run = metrics_session.get(Run, run_id)
                if metrics_run is not None:
                    metrics_run.metrics = list(samples)
                    metrics_session.add(metrics_run)
                    metrics_session.commit()

    # Read the logs, watch for cancellation, and profile the run together.
    try:
        await asyncio.gather(read_stdout(), monitor_cancellation(), sample_metrics())
    finally:
        if process.returncode is None:
            # Following the command failed. The caller marks the run failed and
            # hands its CPUs to the next run, so the command must not go on.
            print(f"Run(id={run_id}) lost its log; killing its process group.")
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()

    # Wait for the process to finish
    await process.wait()
    return_code = process.returncode

    # Optionally, if you want to have the full log output as one string:
    full_log_output = "\n".join(log_lines)

    return return_code, full_log_output


def update_run(session: Session, run: Run, status: RunStatus, message=None):
    """Update the run status and optionally add a message, then commit."""
    print(f"Setting RunStatus Run(id={run.id}): {status}")
    run.status = str(status.value)
    if message:
        print(f"Adding message to Run(id={run.id}): {message}")
        run.stdout += "\n" + message
    if run.email_on_completion and settings.emails_enabled and run.owner.email:
        print(f"Sending email for Run(id={run.id})")
        name = run.tool.name
        if run.name:
            name = f"{name} ({run.name})"
        email_data = generate_run_finished_email(run.tool.name, str(run.id), status)
        send_email(
            email_to=run.owner.email,
            subject=email_data.subject,
            html_content=email_data.html_content,
        )
    # A finished run gets its stats record here, in the same commit that sets the
    # status, so the admin stats keep it after the owner deletes the run.
    if is_terminal(status):
        record_run(session, run)
    session.add(run)
    session.commit()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(
        manager.broadcast(
            json.dumps({"stdout": run.stdout, "status": run.status}),
            str(run.id),
        )
    )


@contextmanager
def create_tmp_dir(run_id: uuid.UUID) -> Iterator[RunDirs]:
    """Context manager to create and clean up the directories of a run."""
    tmp_dir = Path(settings.TMP_PATH) / str(run_id)
    dirs = RunDirs(
        work=tmp_dir / WORK_SUBDIR,
        inputs=tmp_dir / INPUTS_SUBDIR,
        tmp=tmp_dir / TMP_SUBDIR,
    )
    try:
        for directory in (dirs.work, dirs.inputs, dirs.tmp):
            directory.mkdir(parents=True, exist_ok=False)
        yield dirs
    finally:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir)


def link_input_files(session, run, dirs: RunDirs) -> dict[str, Path] | None:
    """Expose the run's input files in the working directory of the tool.

    Returns the mapping of the file name the tool sees to its storage location,
    or None if the run has to be marked as failed.
    """
    input_files: dict[str, Path] = {}
    if not run.input_file_ids:
        return input_files
    try:
        for file_id in run.input_file_ids:
            file = session.get(File, file_id)
            location = Path(file.location)
            # The tool sees the file's own name, not the id-prefixed one it is
            # stored under.
            file_name = input_file_name(file.name)
            if file_name in input_files:
                # The same file can be given to two parameters.
                continue
            print(f"Linking {location} to {dirs.work / file_name}")
            if settings.SANDBOX_ENABLED:
                # The sandbox mounts the file read-only on top of this
                # placeholder, and the working directory links to it so that
                # the tool finds the file name it was given in its command.
                (dirs.inputs / file_name).touch()
                os.symlink(
                    f"{sandbox.CONTAINER_INPUTS_DIR}/{file_name}", dirs.work / file_name
                )
            else:
                os.symlink(location, dirs.work / file_name)
            input_files[file_name] = location
        return input_files
    except Exception as e:
        print(f"Error linking input files: {e}")
        update_run(session, run, RunStatus.failed, "Error linking input files!")
        return None


def write_setup_files(session, run, work_dir):
    """Render and write setup files to the working directory."""
    if not run.tool.setup_files:
        return True
    values = setup_file_values(run.tool.params or [], run.params or {})
    for setup_file_data in run.tool.setup_files:
        try:
            setup_file = SetupFile(**setup_file_data)
            content = render_template(setup_file.content, values)
            file_path = work_dir / setup_file.name
            # "x" refuses an existing name, including the links to the input
            # files, which point at a path only the sandbox has and so look
            # missing to `exists()`.
            with open(file_path, "x") as f:
                print(f"Writing content to {file_path}\n{content}")
                f.write(content)
        except Exception as e:
            print(f"Writing setup file {setup_file_data.get('name')!r} failed: {e}")
            update_run(
                session,
                run,
                RunStatus.failed,
                "Tool setup failed. Please contact an administrator.",
            )
            return False
    return True


def tool_conda_prefix(run) -> Path | None:
    """Path of the tool's conda environment, if the tool has one."""
    if not run.tool.conda_env:
        return None
    return Path(settings.CONDA_PATH) / str(run.tool_id)


def setup_conda_env(session, run, run_command, conda_prefix: Path | None):
    """Prepare the conda environment if required, and update the command accordingly."""
    if conda_prefix is None:
        return run_command
    if not conda_prefix.exists():
        update_run(
            session,
            run,
            RunStatus.failed,
            "Tool environment not found. Please contact an administrator.",
        )
        run.tool.status = "uninstalled"
        return None
    # Prepend the conda activation command.
    return f"{sandbox.conda_activation(conda_prefix)} && {run_command}"


async def run_post_install_in_sandbox(prefix: Path, command: str) -> tuple[int, str]:
    """Run a tool's post-install command in the sandbox.

    The command sees its own environment read-write and nothing else of the
    worker: no other tool's environment, no reference data, no secrets. It
    gets internet access, since post-install steps usually download.
    """
    sandbox.check_sandbox_image(settings.SANDBOX_IMAGE)
    sandbox.check_sandbox_network(sandbox.INTERNET_NETWORK)

    def hand_over() -> None:
        sandbox.unshare_hardlinks(prefix)
        sandbox.give_to_sandbox(prefix)

    await asyncio.to_thread(hand_over)
    scratch_root = Path(settings.TMP_PATH)
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch_root) as scratch:
        sandbox.give_to_sandbox(Path(scratch))
        argv = sandbox.sandbox_install_command(
            image=settings.SANDBOX_IMAGE,
            writable=[prefix],
            tmp_dir=Path(scratch),
            pwd=prefix,
            dns=settings.SANDBOX_DNS,
            command=f"{sandbox.conda_activation(prefix)}; {command}",
        )
        process = await asyncio.create_subprocess_exec(
            *argv,
            env=sandbox.exec_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        stdout, _ = await process.communicate()
    assert process.returncode is not None
    return process.returncode, stdout.decode(errors="replace").strip()


def post_install_runner() -> Callable[[Path, str], Awaitable[tuple[int, str]]] | None:
    """How a tool's post-install command runs: in the sandbox when it is on."""
    return run_post_install_in_sandbox if settings.SANDBOX_ENABLED else None


def sandbox_data_path() -> Path | None:
    """Reference data directory to expose to runs, if the worker has one."""
    path = Path(settings.SANDBOX_DATA_PATH)
    return path if path.is_dir() else None


def build_run_argv(
    *,
    command: str,
    conda_prefix: Path | None,
    dirs: RunDirs,
    input_files: dict[str, Path],
    cpus: int,
    network: str,
    data_mounts: list[tuple[Path, str]] | None = None,
) -> list[str]:
    """Build the argv of the process that executes the command of a run.

    ``network`` is the sandbox mode the run's tool allows: one of "none",
    "internet" or "host", already resolved from the tool's own setting.
    """
    shell_command = f"set -euo pipefail; {command}"
    if not settings.SANDBOX_ENABLED:
        if data_mounts:
            raise sandbox.SandboxError(
                "Data-backed runs require the sandbox; enable SANDBOX_ENABLED"
            )
        return ["/bin/bash", "-c", shell_command]
    sandbox.check_sandbox_image(settings.SANDBOX_IMAGE)
    sandbox.check_sandbox_limits()
    sandbox.check_sandbox_network(network)
    return sandbox.sandbox_exec_command(
        image=settings.SANDBOX_IMAGE,
        work_dir=dirs.work,
        tmp_dir=dirs.tmp,
        inputs_dir=dirs.inputs,
        input_files=input_files,
        conda_prefix=conda_prefix,
        data_path=sandbox_data_path(),
        data_mounts=data_mounts or (),
        cpus=cpus,
        network=network,
        dns=settings.SANDBOX_DNS,
        command=shell_command,
    )


def handle_return_code(session, run, returncode):
    """Handle the subprocess return code and update the run accordingly."""
    if returncode != 0:
        # A container killed by a signal is reported as 128 + signal.
        if returncode in (-signal.SIGTERM, 128 + signal.SIGTERM):
            run.status = RunStatus.cancelled
        else:
            run.status = RunStatus.failed
        update_run(session, run, run.status)
        return False
    return True


def process_targets(session, run, work_dir):
    """Process target files: check their existence and save them."""
    missing_targets = []

    if run.tool.targets:
        for target_data in run.tool.targets:
            target = Target(**target_data)
            print(f"Formatting target path: {target.path}")

            group_name = target.name or ""
            if target.group and not group_name:
                run.stdout += f"\nGroup target '{target.path}' has no name!"
                missing_targets.append(target.path)
                continue

            # Render the template path with the same escaped values the
            # command was rendered with, so user input can't inject path parts
            rendered_path = render_target_path(target.path, run.params or {})

            # Get matching file paths, ignoring anything that resolves outside
            # the working directory (e.g. `..` segments, or the symlinks to the
            # input files that the sandbox mounts read-only)
            work_root = work_dir.resolve()
            matched_files = []
            for match in work_dir.glob(rendered_path):
                if match.resolve().is_relative_to(work_root):
                    matched_files.append(match)
                else:
                    print(f"Skipping target outside run directory: {match}")

            if target.required and not matched_files:
                print(f"No files matched for required target pattern: {rendered_path}")
                run.stdout += f"\nNo files matched pattern '{rendered_path}'!"
                missing_targets.append(rendered_path)
                continue

            # Save all matched files
            saved_files = []
            for target_file in matched_files:
                print(f"Saving target file: {target_file}")
                with open(target_file, "rb") as tf:
                    file_obj = save_file(
                        session=session,
                        name=target_file.name,
                        file=tf,
                        owner_id=run.owner_id,
                        file_type=target.target_type,
                        saved=False,  # the file is not saved to the "my files" section
                        tags=run.tags,
                    )
                saved_files.append(file_obj)

            if target.group:
                if not saved_files:
                    continue
                # The group stands for its files, which are bound to it by
                # parent_id rather than by run_id, so the run lists the group
                # once and the portal shows its members inside it.
                group = File(
                    name=sanitise_shell_input(group_name),
                    owner_id=run.owner_id,
                    file_type=target.target_type,
                    size=sum(file.size or 0 for file in saved_files),
                    saved=False,  # the group is not saved to the "my files" section
                    tags=run.tags,
                    is_group=True,
                    children=saved_files,
                )
                session.add(group)
                session.commit()
                session.refresh(group)
                run.files.append(group)
            else:
                run.files.extend(saved_files)

    if missing_targets:
        update_run(session, run, RunStatus.failed, "Missing required target(s)")
        return False

    return True


@broker.task
async def run_tool(
    run_id: uuid.UUID,
    run_command: str,
    session: Session = TaskiqDepends(get_db),
) -> bool:
    run: Run = session.get(Run, run_id)
    if run is None:
        return False

    # A run that is not pending is already handled: a duplicate delivery must
    # become a no-op, never mark a completed/cancelled run failed.
    if run.status != "pending":
        return False
    app_settings = get_or_create_app_settings(session)
    if app_settings.queue_paused:
        run.taskiq_id = None
        session.add(run)
        session.commit()
        return False
    if run.tool.status != "installed":
        update_run(
            session,
            run,
            RunStatus.failed,
            "Tool must be installed first. Please contact an administrator.",
        )
        return False

    # Claim the run atomically: only the delivery that flips the row from
    # pending gets to start the command. A duplicate delivery (the same task
    # redelivered, or a run re-dispatched after a stale-claim sweep) finds the
    # row no longer pending and becomes a no-op here, instead of racing for the
    # same tmp directory and failing the run.
    claimed = session.execute(
        text("UPDATE run SET status = 'running' WHERE id = :id AND status = 'pending'"),
        {"id": run_id},
    )
    if claimed.rowcount == 0:
        return False

    # Clear previous stdout and update run state to running.
    run.stdout = ""
    run.status = "running"
    run.started_at = datetime.utcnow()
    run.conda_env_pinned = run.tool.conda_env_pinned
    session.add(run)
    session.commit()

    try:
        with create_tmp_dir(run_id) as dirs:
            # Process input files.
            input_files = link_input_files(session, run, dirs)
            if input_files is None:
                return False

            # Write any required setup files.
            if not write_setup_files(session, run, dirs.work):
                return False
            if settings.SANDBOX_ENABLED:
                # The command runs as the sandbox user, not as root.
                sandbox.give_to_sandbox(dirs.work)
                sandbox.give_to_sandbox(dirs.tmp)

            # Set up the conda environment if necessary.
            conda_prefix = tool_conda_prefix(run)
            updated_command = setup_conda_env(session, run, run_command, conda_prefix)
            if updated_command is None:
                return False

            try:
                data_mounts = data_module.mounts_for_run(session, run)
            except data_module.DataNotInstalled as exc:
                update_run(session, run, RunStatus.failed, str(exc))
                return False

            # Run the command in a subprocess.
            try:
                argv = build_run_argv(
                    command=updated_command,
                    conda_prefix=conda_prefix,
                    dirs=dirs,
                    input_files=input_files,
                    cpus=run.cpus,
                    network=(
                        settings.SANDBOX_NETWORK
                        if run.tool.network == ToolNetwork.default
                        else str(run.tool.network)
                    ),
                    data_mounts=data_mounts,
                )
                returncode, stdout = await run_command_in_subprocess(
                    session, run_id, argv, dirs.work
                )
                print(f"Run(id={run_id}) finished with return code: {returncode}")
            except Exception as e:
                print(f"An error occurred: {e}")
                update_run(session, run, RunStatus.failed, f"An error occurred: {e}")
                return False

            run.finished_at = datetime.utcnow()
            run.stdout = stdout

            # Check the result of the subprocess.
            if not handle_return_code(session, run, returncode):
                return False

            # Process any target files.
            if not process_targets(session, run, dirs.work):
                return False

            # Mark the run as completed.
            update_run(session, run, RunStatus.completed)

        print(f"Run(id={run_id}) completed")
        return True

    except FileExistsError:
        update_run(session, run, RunStatus.failed, "Run directory already exists")
        return False
    except Exception as e:
        # A failed flush leaves the session unusable until it is rolled back;
        # without this, marking the run failed raises too and the run stays
        # `running` forever, holding its CPUs.
        session.rollback()
        update_run(session, run, RunStatus.failed, f"An unexpected error occurred: {e}")
        return False
    finally:
        # The CPUs of this run are free again, so start what is waiting for them.
        try:
            await dispatch_pending_runs(session)
        except Exception as e:
            print(f"Error dispatching pending runs: {e}")


@broker.task
async def install_tool(
    tool_id: uuid.UUID,
    session: Session = TaskiqDepends(get_db),
) -> bool:
    tool = session.get(Tool, tool_id)
    if tool is None:
        print(f"Tool(id={tool_id}) not found")
        return False
    if tool.conda_env is None:
        print(f"Tool(id={tool_id}) does not have an environment")
        tool.status = ToolStatus.failed
        session.add(tool)
        session.commit()
        return False
    if tool.status != ToolStatus.install_queued:
        print(
            f"Tool(id={tool_id}) install task skipped because status is {tool.status}"
        )
        return False
    problems = environment_policy_problems(
        tool.conda_env,
        allowed_channels=settings.CONDA_ALLOWED_CHANNELS,
        allowed_git_sources=settings.PIP_ALLOWED_GIT_SOURCES,
    )
    if problems:
        # Saved before the policy existed, or the policy has tightened since.
        tool.status = ToolStatus.failed
        tool.installation_log = "Install refused: " + "; ".join(problems)
        session.add(tool)
        session.commit()
        return False
    tool.status = ToolStatus.installing
    session.add(tool)
    session.commit()
    post_install_command = tool.post_install
    conda_env = CondaEnvManger(
        path=Path(settings.CONDA_PATH) / str(tool_id),
        env_dict=tool.conda_env,
        post_install_command=post_install_command,
        version=tool.version,
        post_install_runner=post_install_runner(),
    )
    try:
        if conda_env.is_created:
            print(
                f"Conda environment for Tool(id={tool_id}) already exists. Removing before install."
            )
            shutil.rmtree(conda_env.path)
        print(f"Creating conda environment for Tool(id={tool_id})")
        stdout = await conda_env.create()
        conda_env_pinned = await conda_env.pin()
    except Exception as e:
        print(f"Installing Tool(id={tool_id}) failed: {e}")
        tool.status = ToolStatus.failed
        tool.installation_log = str(e)
        session.add(tool)
        session.commit()
        if isinstance(e, CondaEnvMangerError):
            # An expected failure, recorded in the installation log.
            return False
        raise

    print(f"Conda environment for Tool(id={tool_id}) created")
    tool.status = ToolStatus.installed
    tool.installation_log = stdout
    tool.conda_env_pinned = conda_env_pinned
    session.add(tool)
    session.commit()
    return True


async def _install_database_version(
    version_id: uuid.UUID,
    secrets_path: str | None,
    session: Session,
) -> bool:
    """Install one database version into its shared artifact.

    The version is shared by every tool that attaches the database, so a
    second tool never downloads it again.
    """
    version = session.get(DatabaseVersion, version_id)
    if version is None:
        print(f"DatabaseVersion(id={version_id}) not found")
        return False
    database = session.get(Database, version.database_id)
    if database is None:
        print(f"Database(id={version.database_id}) not found")
        return False

    # Claim the row atomically: a duplicate delivery or a second request must
    # not run the install command twice.
    claimed = session.execute(
        text(
            "UPDATE database_version SET status = 'installing', installation_log = ''"
            " WHERE id = :version_id"
            " AND status IN ('install_queued', 'failed', 'uninstalled')"
        ),
        {"version_id": version_id},
    )
    session.commit()
    if claimed.rowcount == 0:
        session.refresh(version)
        print(
            f"DatabaseVersion(id={version_id}) install skipped because status is "
            f"{version.status}"
        )
        return False
    session.refresh(version)

    supplied: dict[str, str] = {}
    secret_file = Path(secrets_path) if secrets_path else None
    lines: list[str] = []

    def log(line: str) -> None:
        lines.append(line)
        if len(lines) > 2000:
            del lines[:1000]

    try:
        if secret_file is not None:
            supplied = data_module.read_install_secrets(secret_file)
        path, size, content_sha256 = await data_module.install_version(
            version, database, log, supplied
        )
    except Exception as exc:  # noqa: BLE001 - reported in the version log
        version.status = DatabaseStatus.failed
        version.installation_log = "\n".join([*lines, str(exc)])
        session.add(version)
        session.commit()
        return False
    finally:
        if secret_file is not None:
            secret_file.unlink(missing_ok=True)

    version.status = DatabaseStatus.installed
    version.path = str(path)
    version.installed_at = datetime.utcnow()
    version.installed_size_bytes = size
    version.content_sha256 = content_sha256
    version.installation_log = "\n".join(lines)
    session.add(version)
    session.commit()
    return True


@broker.task
async def install_database_version(
    version_id: uuid.UUID,
    secrets_path: str | None = None,
    session: Session = TaskiqDepends(get_db),
) -> bool:
    """Broker entry point for installing one database version."""
    return await _install_database_version(version_id, secrets_path, session)


@broker.task
async def update_tool(
    tool_id: uuid.UUID,
    session: Session = TaskiqDepends(get_db),
) -> bool:
    """Re-run a tool's post-install command, keeping its environment."""
    tool = session.get(Tool, tool_id)
    if tool is None:
        print(f"Tool(id={tool_id}) not found")
        return False
    if tool.status not in {ToolStatus.update_queued, ToolStatus.updating}:
        print(f"Tool(id={tool_id}) update task skipped because status is {tool.status}")
        return False
    # Mark it as actually running, the way an install does.
    tool.status = ToolStatus.updating
    session.add(tool)
    session.commit()
    conda_env = CondaEnvManger(
        path=Path(settings.CONDA_PATH) / str(tool_id),
        env_dict=tool.conda_env or {},
        post_install_command=tool.post_install,
        version=tool.version,
        post_install_runner=post_install_runner(),
    )
    try:
        stdout = await conda_env.update()
    except CondaEnvMangerError as e:
        print(f"Updating Tool(id={tool_id}) failed: {e}")
        tool.status = ToolStatus.failed
        tool.installation_log = str(e)
        session.add(tool)
        session.commit()
        return False

    print(f"Conda environment for Tool(id={tool_id}) updated")
    tool.status = ToolStatus.installed
    tool.installation_log = stdout
    session.add(tool)
    session.commit()
    # Runs that were waiting for the tool to come back can start now.
    await dispatch_pending_runs(session)
    return True


@broker.task
async def uninstall_tool(
    tool_id: uuid.UUID,
    session: Session = TaskiqDepends(get_db),
) -> bool:
    tool = session.get(Tool, tool_id)
    if tool is None:
        print(f"Tool(id={tool_id}) not found")
        return False
    conda_env = CondaEnvManger(
        path=Path(settings.CONDA_PATH) / str(tool_id),
        env_dict=tool.conda_env or {},
        post_install_command=tool.post_install,
    )
    print(f"Removing conda environment for Tool(id={tool_id})")
    try:
        if conda_env.is_created:
            await conda_env.remove()
            tool.installation_log = "Conda environment removed successfully."
        else:
            tool.installation_log = (
                "Conda environment already absent; tool uninstalled."
            )
    except CondaEnvMangerError as e:
        print(f"Removing conda environment failed: {e}")
        tool.installation_log = str(e)
        tool.status = ToolStatus.failed
        session.add(tool)
        session.commit()
        return False
    tool.status = ToolStatus.uninstalled
    tool.conda_env_pinned = None
    session.add(tool)
    session.commit()
    return True
