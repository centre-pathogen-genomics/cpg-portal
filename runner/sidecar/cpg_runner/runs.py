"""Local runs: state machine, Docker invocation and output collection."""

import os
import shutil
import sys
import threading
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.run_spec import (
    input_file_name,
    render_command,
    render_target_path,
    render_template,
)
from app.sandbox import CONTAINER_INPUTS_DIR, conda_activation

from .config import ToolConfig
from .databases import DatabaseStore
from .docker_args import build_run_args, run_container_name
from .docker_cli import Docker
from .events import EventChannel
from .params import _path_list, resolve_params
from .state import StateStore

TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
# Where a run works, inside the output folder the settings name.
WORK_DIR_NAME = ".cpg_work"
# The work folder's own directories, each bind-mounted into the container.
WORK_SUBDIRS = ("work", "tmp")
# Where the files its targets name end up, next to the run's report.
RESULTS_DIR_NAME = "results"
MAX_CPUS = 1024
# Docker Desktop on macOS cannot mount a file inside another bind mount: runc
# rejects the mountpoint as "outside of rootfs" (docker/desktop-feedback#420).
# Inputs are therefore mounted beside /work and linked into it, the layout of
# the portal's sandbox. Windows keeps them mounted inside /work, where nesting
# works and a symlink would need Developer Mode.
LINK_INPUTS = sys.platform != "win32"


def _remove(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        path.unlink()
    else:
        shutil.rmtree(path)


def _empty_dir(path: Path, keep: tuple[str, ...] = ()) -> None:
    """Remove everything inside ``path``, keeping ``path`` and the ``keep`` dirs.

    Docker Desktop's file sharing approves the directories a container mounts
    and remembers them. A directory deleted and re-created at the same path
    stays invisible to the daemon until the share is approved again, so the
    next run fails with ``bind source path does not exist``. The run folder
    and the work directories are therefore emptied in place, never replaced.
    """
    for child in path.iterdir():
        if child.name in keep and child.is_dir() and not child.is_symlink():
            continue
        _remove(child)


def _empty_work_dir(work_root: Path) -> None:
    """Empty ``.cpg_work``, keeping the directories a run mounts."""
    if not work_root.is_dir() or work_root.is_symlink():
        return
    _empty_dir(work_root, keep=WORK_SUBDIRS)
    for name in WORK_SUBDIRS:
        subdir = work_root / name
        if subdir.is_dir() and not subdir.is_symlink():
            _empty_dir(subdir)


def _reset_run_folder(output_dir: Path) -> None:
    """Empty a run folder for reuse, keeping every directory a run mounts."""
    _empty_dir(output_dir, keep=(WORK_DIR_NAME,))
    _empty_work_dir(output_dir / WORK_DIR_NAME)


def _first_missing(path: Path) -> Path | None:
    """The topmost of ``path`` and its ancestors that does not exist yet."""
    missing = None
    for candidate in (path, *path.parents):
        if candidate.exists():
            break
        missing = candidate
    return missing


def _link_inputs(work_dir: Path, input_files: list[tuple[Path, str]]) -> None:
    """Link each input's name in the work directory to its read-only mount.

    The links only resolve inside the container. They stay after the run, as
    in the portal; target collection skips them because they point outside
    the work directory.
    """
    for _, name in input_files:
        (work_dir / name).symlink_to(f"{CONTAINER_INPUTS_DIR}/{name}")


class RunFile(BaseModel):
    name: str
    path: str
    size: int
    # The type the tool's target declared, e.g. "text" or "bam". The runner
    # knows it from the target pattern, so nothing has to guess from suffixes.
    file_type: str = "unknown"
    # The group a group target put this file in, so related outputs are listed
    # together. None for a plain target.
    group: str | None = None


class RunRecord(BaseModel):
    id: str
    name: str = ""
    status: str = "pending"
    params: dict[str, Any] = Field(default_factory=dict)
    # The files the user picked, by parameter, so a rerun can offer the same.
    param_files: dict[str, list[str]] = Field(default_factory=dict)
    cpus: int = 1
    command: str = ""
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    exit_code: int | None = None
    stdout: str = ""
    error: str | None = None
    work_dir: str | None = None
    output_dir: str | None = None
    files: list[RunFile] = Field(default_factory=list)
    # The databases this run mounted: mount name, version and container path.
    data: list[dict[str, Any]] = Field(default_factory=list)


class RunNotFound(KeyError):
    pass


class RunConflict(Exception):
    pass


class RunFolderExists(Exception):
    """The run's output folder is already there and may not be replaced."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Characters that cannot appear in a folder name on macOS, Windows or Linux.
_UNSAFE_FOLDER_CHARS = frozenset('/\\:*?"<>|')


def folder_name(name: str) -> str:
    """A run name as a folder name: no separators, no control characters."""
    cleaned = "".join(
        "_" if char in _UNSAFE_FOLDER_CHARS or ord(char) < 32 else char for char in name
    ).strip()
    return cleaned.strip(".") or "run"


def default_name(tool: ToolConfig, records: dict[str, RunRecord]) -> str:
    """Name for a run left unnamed, e.g. ``Sleep-20261023-001``."""
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    runs_today = sum(
        1 for record in records.values() if record.created_at.startswith(today)
    )
    return f"{tool.name}-{now:%Y%m%d}-{runs_today + 1:03d}"


def resolve_cpus(
    tool: ToolConfig,
    params: dict[str, Any],
    requested: int,
) -> int:
    """The CPUs a local run gets.

    The tool's ``max_cpus`` bounds the portal's scheduler, not this computer:
    locally the user may give a run every CPU the machine has.
    """
    minimum = max(1, tool.min_cpus)
    scaled = 0
    for param in tool.params:
        if str(param["param_type"]) != "file":
            continue
        per_file = int(param.get("cpus_per_file") or 0)
        if per_file <= 0:
            continue
        value = params.get(param["name"])
        if isinstance(value, str):
            count = 1 if value else 0
        elif isinstance(value, list):
            count = len(value)
        else:
            count = 0
        scaled += per_file * count
    return max(minimum, scaled, requested)


class RunManager:
    def __init__(
        self,
        *,
        tool: ToolConfig,
        runner: Any,
        docker: Docker,
        store: StateStore,
        resources_dir: Path,
        databases: DatabaseStore,
    ) -> None:
        self.tool = tool
        self.runner = runner
        self.docker = docker
        self.store = store
        self.resources_dir = Path(resources_dir)
        self.databases = databases
        environment_yml = self.resources_dir / "environment.yml"
        self.environment_yml: Path | None = (
            environment_yml if environment_yml.is_file() else None
        )

        self._records: dict[str, RunRecord] = {}
        self._channels: dict[str, EventChannel] = {}
        self._file_paths: dict[str, dict[str, list[str]]] = {}
        # The chosen database versions as (host directory, container path),
        # fixed when the run starts so a later default change cannot swap them.
        self._data_mounts: dict[str, list[tuple[str, str]]] = {}
        self._cancelled: set[str] = set()
        self._reported: set[str] = set()
        self._lock = threading.Lock()
        self.recover()

    # -- lifecycle ---------------------------------------------------------

    def recover(self) -> None:
        for raw in self.store.iter_runs():
            try:
                record = RunRecord.model_validate(raw)
            except ValueError:
                continue
            if record.status in {"pending", "running"}:
                record.status = "failed"
                record.error = "Runner was closed before the run finished"
                record.finished_at = _now()
                self.store.write_run(record.model_dump())
                self.docker.rm_force(run_container_name(record.id))
            self._records[record.id] = record

    def start(
        self,
        submitted: dict[str, Any],
        cpus: int,
        *,
        name: str = "",
        databases: Mapping[str, str] | None = None,
    ) -> RunRecord:
        missing = self.databases.required_missing()
        if missing:
            raise ValueError("Required database not installed: " + ", ".join(missing))
        plan = self.databases.mount_plan(databases)
        file_paths: dict[str, list[str]] = {}
        for param in self.tool.params:
            if str(param["param_type"]) != "file":
                continue
            paths = _path_list(submitted.get(param["name"]))
            if paths:
                file_paths[param["name"]] = paths

        resolved = resolve_params(self.tool, submitted, file_paths)
        actual_cpus = resolve_cpus(self.tool, resolved, cpus)

        run_id = str(uuid.uuid4())
        record_name = name.strip()[:255] or default_name(self.tool, self._records)
        self._check_output_dir(record_name)
        record = RunRecord(
            id=run_id,
            name=record_name,
            status="pending",
            params=resolved,
            param_files={name: list(paths) for name, paths in file_paths.items()},
            cpus=actual_cpus,
            created_at=_now(),
            data=[
                {
                    "name": item.mount_name,
                    "version_id": None,
                    "version": item.version,
                    "path": item.path,
                    "content_sha256": None,
                }
                for item in plan
            ],
        )
        channel = EventChannel()
        with self._lock:
            self._records[run_id] = record
            self._channels[run_id] = channel
            self._file_paths[run_id] = file_paths
            self._data_mounts[run_id] = [(str(item.host), item.path) for item in plan]
        self._persist(record)
        channel.publish({"type": "status", "status": "pending", "exit_code": None})
        thread = threading.Thread(target=self._execute, args=(run_id,), daemon=True)
        thread.start()
        return record

    def get(self, run_id: str) -> RunRecord:
        record = self._records.get(run_id)
        if record is None:
            raise RunNotFound(run_id)
        return record

    def cancel(self, run_id: str) -> RunRecord:
        record = self.get(run_id)
        if record.status in TERMINAL_STATUSES:
            raise RunConflict("Run already finished")
        self._cancelled.add(run_id)
        self.docker.rm_force(run_container_name(run_id))
        self._finish(record, "cancelled")
        return record

    def subscribe(self, run_id: str) -> tuple[list[dict[str, Any]], EventChannel]:
        record = self.get(run_id)
        channel = self._channels.get(run_id)
        if channel is None:
            # A record restored from disk has no live stream.
            channel = EventChannel()
            for line in record.stdout.splitlines():
                channel.publish({"type": "log", "line": line})
            channel.publish(
                {
                    "type": "status",
                    "status": record.status,
                    "exit_code": record.exit_code,
                }
            )
            self._channels[run_id] = channel
        return channel.history(), channel

    # -- execution ---------------------------------------------------------

    def _execute(self, run_id: str) -> None:
        record = self.get(run_id)
        if run_id in self._cancelled:
            return
        try:
            # The topmost directory this run has to create. If a folder there
            # was deleted outside the app, Docker Desktop must look at its
            # parent again before it can mount anything below it.
            created = _first_missing(
                Path(self.store.load_settings().output_dir)
                / folder_name(record.name)
                / WORK_DIR_NAME
            )
            output_dir = self._new_output_dir(record)
            record.output_dir = str(output_dir)
            dirs = self._prepare_dirs(record, output_dir)
            input_files = self._input_files(record)
            self._write_setup_files(record, dirs["work"])
            if LINK_INPUTS:
                _link_inputs(dirs["work"], input_files)
            command = self._render_command(record)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            self._finish(record, "failed", error=str(exc))
            return

        record.command = command
        if run_id in self._cancelled:
            self._finish(record, "cancelled")
            return
        self._set_status(record, "running", started_at=_now())

        argv = build_run_args(
            docker_bin=self.docker.binary,
            run_id=run_id,
            cpus=record.cpus,
            network=bool(self.store.load_settings().network),
            work_dir=dirs["work"],
            tmp_dir=dirs["tmp"],
            input_files=[(str(path), name) for path, name in input_files],
            nested_inputs=not LINK_INPUTS,
            data_mounts=self._data_mounts.get(run_id, []),
            image_tag=self.runner.runtime_image.tag,
            shell_command=f"set -euo pipefail; {command}",
            tool_id=self.tool.id if self.environment_yml is not None else None,
        )
        try:
            if created is not None:
                self.docker.refresh_share(created.parent, self.runner.runtime_image.tag)
            exit_code = self.docker.run(argv, lambda line: self._log(record, line))
        except Exception as exc:  # noqa: BLE001 - e.g. docker disappeared
            self._finish(record, "failed", error=str(exc))
            return

        if run_id in self._cancelled or record.status == "cancelled":
            self._finish(record, "cancelled", exit_code=exit_code)
            return
        if exit_code != 0:
            self._finish(record, "failed", exit_code=exit_code)
            return

        try:
            matched = self._collect_targets(record, dirs["work"])
            self._write_outputs(record, matched, output_dir)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            self._finish(record, "failed", exit_code=exit_code, error=str(exc))
            return

        self._finish(record, "completed", exit_code=exit_code)

    def _check_output_dir(self, name: str) -> None:
        """Refuse a run whose folder is already there, before it starts."""
        settings = self.store.load_settings()
        folder = Path(settings.output_dir) / folder_name(name)
        if folder.exists() and not settings.overwrite_output:
            raise RunFolderExists(
                f'A folder named "{folder.name}" already exists in '
                f"{folder.parent} — rename the run, or turn on "
                '"Overwrite existing folder"'
            )

    def _new_output_dir(self, record: RunRecord) -> Path:
        """The folder this run owns: its outputs, report and work folder.

        It carries the run's name, so a second run of that name either replaces
        what is already there or does not start at all. Replacing empties the
        folder in place: its work directories are bind-mounted, and Docker
        Desktop stops seeing a mount path that was deleted and re-created.
        """
        settings = self.store.load_settings()
        output_dir = Path(settings.output_dir) / folder_name(record.name)
        if output_dir.exists():
            if not settings.overwrite_output:
                raise RuntimeError(
                    f'A folder named "{output_dir.name}" already exists in '
                    f"{output_dir.parent}"
                )
            try:
                if output_dir.is_symlink() or not output_dir.is_dir():
                    output_dir.unlink()
                else:
                    _reset_run_folder(output_dir)
            except OSError as exc:
                raise RuntimeError(
                    f"Could not replace the folder: {output_dir}"
                ) from exc
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RuntimeError(
                f"Could not write to output folder: {settings.output_dir}"
            ) from exc
        return output_dir

    def _prepare_dirs(self, record: RunRecord, output_dir: Path) -> dict[str, Path]:
        base = output_dir / WORK_DIR_NAME
        dirs = {
            "work": base / "work",
            "tmp": base / "tmp",
        }
        try:
            for path in dirs.values():
                path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RuntimeError(
                f"Could not write to output folder: {output_dir}"
            ) from exc
        record.work_dir = str(base)
        return dirs

    def _input_files(self, record: RunRecord) -> list[tuple[Path, str]]:
        """The chosen files as (host path, name the tool sees).

        They are mounted, not copied: locally the file is already on this
        computer, and duplicating a genome next to the run is a waste.
        """
        files: list[tuple[Path, str]] = []
        seen: set[str] = set()
        for sources in self._file_paths.get(record.id, {}).values():
            for source in sources:
                path = Path(source).expanduser().resolve()
                name = input_file_name(path.name)
                if name in seen:
                    continue
                seen.add(name)
                files.append((path, name))
        return files

    def _write_setup_files(self, record: RunRecord, work_dir: Path) -> None:
        for setup_file in self.tool.setup_files:
            name = str(setup_file["name"])
            path = work_dir / name
            if path.exists():
                raise RuntimeError(f"Setup file already exists: {name}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                render_template(str(setup_file.get("content", "")), record.params),
                encoding="utf-8",
            )

    def _render_data(self, record: RunRecord) -> list[dict[str, str]]:
        """The databases as the command template's ``database``/``databases``."""
        return [
            {
                "name": str(entry["name"]),
                "version": str(entry["version"]),
                "path": str(entry["path"]),
            }
            for entry in record.data
        ]

    def _render_command(self, record: RunRecord) -> str:
        command = render_command(
            self.tool.command,
            record.params,
            record.cpus,
            self._render_data(record),
        )
        if self.environment_yml is not None:
            command = f"{conda_activation(Path(f'/conda/{self.tool.id}'))} && {command}"
        return command

    def _collect_targets(
        self, record: RunRecord, work_dir: Path
    ) -> list[tuple[Path, str, str | None]]:
        """The files the targets matched, with their type and group name."""
        work_root = work_dir.resolve()
        matched: list[tuple[Path, str, str | None]] = []
        seen: set[Path] = set()
        missing: list[str] = []
        for target in self.tool.targets:
            rendered = render_target_path(str(target["path"]), record.params)
            file_type = str(target.get("target_type") or "unknown")
            group = None
            if target.get("group"):
                group = str(target.get("name") or "").strip()
                if not group:
                    raise RuntimeError(f"Group target '{rendered}' has no name")
            matches = []
            for path in work_dir.glob(rendered):
                resolved = path.resolve()
                if not resolved.is_relative_to(work_root):
                    continue
                if not path.is_file():
                    continue
                matches.append(path)
            if target.get("required", True) and not matches:
                missing.append(rendered)
                continue
            for path in matches:
                if path.resolve() in seen:
                    continue
                seen.add(path.resolve())
                matched.append((path, file_type, group))
        if missing:
            raise RuntimeError(f"Missing required target(s): {', '.join(missing)}")
        return matched

    def _write_outputs(
        self,
        record: RunRecord,
        matched: list[tuple[Path, str, str | None]],
        output_dir: Path,
    ) -> None:
        settings = self.store.load_settings()
        files: list[RunFile] = []
        # The tool's files go in their own folder, so the run folder stays a
        # report: results, provenance and the work folder, each in its place.
        results_dir = output_dir / RESULTS_DIR_NAME
        try:
            results_dir.mkdir(parents=True, exist_ok=True)
            for path, file_type, group in matched:
                destination = results_dir / path.name
                shutil.copy2(path, destination)
                files.append(
                    RunFile(
                        name=destination.name,
                        path=str(destination),
                        size=os.path.getsize(destination),
                        file_type=file_type,
                        group=group,
                    )
                )
        except OSError as exc:
            raise RuntimeError(
                f"Could not write to output folder: {settings.output_dir}"
            ) from exc
        record.files = files

    def _write_report(self, record: RunRecord, status: str) -> None:
        """The provenance of the run, in its own output folder.

        A run that failed has no outputs, and the folder is where its log and
        command are the only way to see what happened, so every finished run
        writes one. Files the tool itself produced are never overwritten.
        """
        if record.output_dir is None or record.id in self._reported:
            return
        self._reported.add(record.id)
        output_dir = Path(record.output_dir)
        settings = self.store.load_settings()

        def write(name: str, text: str, *, mode: int | None = None) -> None:
            path = output_dir / name
            if path.exists():
                return
            path.write_text(text, encoding="utf-8")
            if mode is not None:
                path.chmod(mode)

        try:
            write("command.sh", self._command_script(record), mode=0o755)
            write("log.txt", record.stdout)
            if self.environment_yml is not None:
                environment = output_dir / "environment.yml"
                if not environment.exists():
                    shutil.copy2(self.environment_yml, environment)
                write("install.sh", self._install_script(), mode=0o755)
            write(
                "README.md",
                self._readme(
                    record, output_dir, status=status, network=settings.network
                ),
            )
        except OSError:
            self._log(record, "Could not write the run report to the output folder.")

    def _command_script(self, record: RunRecord) -> str:
        """The command this run executed, runnable in this folder.

        The container's activation (``/conda/<tool id>``) gives way to
        ``./env``, which ``install.sh`` builds here, so the folder reproduces
        the run with the environment it saved.
        """
        lines = [
            "#!/usr/bin/env bash",
            "# The command this run executed, on the run's own inputs.",
            "set -euo pipefail",
            'cd "$(dirname "$0")"',
            'if [ -d env ]; then export PATH="$PWD/env/bin:$PATH"; fi',
            "",
            render_command(
                self.tool.command,
                record.params,
                record.cpus,
                self._render_data(record),
            ),
        ]
        return "\n".join(lines) + "\n"

    def _method_line(self) -> str:
        """The method in one line: the tool, and where to read more about it."""
        name = f"`{self.tool.name}`"
        parts = [f"{name} {self.tool.version}".strip()]
        if self.tool.docs_url:
            parts.append(f"[docs]({self.tool.docs_url})")
        if self.tool.github_repo:
            parts.append(f"[source](https://github.com/{self.tool.github_repo})")
        elif self.tool.url:
            parts.append(f"[home]({self.tool.url})")
        if self.tool.paper_doi:
            parts.append(f"[DOI](https://doi.org/{self.tool.paper_doi})")
        if self.tool.license:
            parts.append(self.tool.license)
        return " · ".join(parts)

    def _install_script(self) -> str:
        """A script that rebuilds the run's environment next to the outputs."""
        lines = [
            "#!/usr/bin/env bash",
            "# Recreates the environment this run used, then runs the tool's",
            "# post-install step. Needs conda or mamba on PATH:",
            "# https://conda-forge.org/download/",
            "set -euo pipefail",
            'cd "$(dirname "$0")"',
            "",
            'CONDA_BIN="$(command -v mamba || command -v conda || true)"',
            'if [ -z "$CONDA_BIN" ]; then',
            '  echo "Conda or mamba is required to recreate this environment." >&2',
            "  exit 1",
            "fi",
            "",
            "# A prefix next to these files, so nothing global is touched.",
            "if [ ! -d env ]; then",
            '  "$CONDA_BIN" env create --yes --file environment.yml --prefix ./env',
            "fi",
            "",
            "# The post-install step expects the environment to be active.",
            'export PATH="$PWD/env/bin:$PATH"',
        ]
        if self.tool.post_install:
            lines += ["", self.tool.post_install.strip()]
        return "\n".join(lines) + "\n"

    def _readme_inputs(self, record: RunRecord) -> list[str]:
        """The analysis as it was set up: every parameter and its value."""
        rows: list[str] = []
        for param in self.tool.params:
            name = str(param["name"])
            if name not in record.params:
                continue
            if str(param["param_type"]) == "file":
                files = record.param_files.get(name) or []
                value = ", ".join(f"`{path}`" for path in files) if files else "—"
            else:
                text = str(record.params[name]).replace("|", "\\|")
                value = f"`{text}`" if text else "—"
            rows.append(f"| `{name}` | {value} |")
        return rows

    def _readme(
        self, record: RunRecord, output_dir: Path, *, status: str, network: bool
    ) -> str:
        """The run as an analysis: what went in, how, and what came out.

        The tool is the method here, named with its version and sources; its
        picture, badges and blurb describe the software, not this analysis, so
        they stay on the portal.
        """
        title = record.name.strip() or self.tool.name
        facts = (
            f"{datetime.now().astimezone():%Y-%m-%d %H:%M} · "
            f"{record.cpus} {'CPU' if record.cpus == 1 else 'CPUs'} · "
            f"{'network access on' if network else 'offline'}"
        )
        lines = [
            f"# {title}",
            "",
            f"**Method** — {self._method_line()}",
            "",
            f"**Run** — {facts}",
        ]
        inputs = self._readme_inputs(record)
        if inputs:
            lines += [
                "",
                "## Inputs",
                "",
                "| Parameter | Value |",
                "| --- | --- |",
                *inputs,
            ]
        explanation = (self.tool.explanation_of_results_markdown or "").strip()
        if status == "completed":
            lines += [
                "",
                "## Results",
                "",
                explanation or "This tool does not describe its results.",
            ]
        else:
            lines += [
                "",
                f"## {'Cancelled' if status == 'cancelled' else 'Failure'}",
                "",
                record.error or f"The run {status} before it produced its results.",
                "",
                "`log.txt` holds everything the tool printed.",
            ]
        lines += ["", "## Reproducing this run", ""]
        if self.environment_yml is not None:
            lines += [
                "```bash",
                "./install.sh   # builds ./env from environment.yml, then runs the post-install step",
                "./command.sh",
                "```",
            ]
        else:
            lines += [
                "```bash",
                "./command.sh",
                "```",
                "",
                "This tool needs no conda environment: the command runs in the"
                " runtime image, whose tools it uses.",
            ]
        if any(str(param["param_type"]) == "file" for param in self.tool.params):
            lines += [
                "",
                "Input files are read from this folder, so put them here first;"
                " the work folder is cleaned up unless the setting says otherwise.",
            ]
        lines += ["", "## Files", ""]
        for file in record.files:
            lines.append(f"- `{RESULTS_DIR_NAME}/{file.name}` — what the run produced")
        descriptions = {
            "log.txt": "everything the run printed",
            "command.sh": "the command that produced these files, runnable here",
            "environment.yml": "the conda environment it ran in",
            "install.sh": "builds that environment and runs the post-install step",
        }
        for name, description in descriptions.items():
            if (output_dir / name).is_file():
                lines.append(f"- `{name}` — {description}")
        return "\n".join(lines) + "\n"

    # -- state helpers -----------------------------------------------------

    def _persist(self, record: RunRecord) -> None:
        self.store.write_run(record.model_dump())

    def _publish(self, record: RunRecord, message: dict[str, Any]) -> None:
        channel = self._channels.get(record.id)
        if channel is not None:
            channel.publish_threadsafe(message)

    def _log(self, record: RunRecord, line: str) -> None:
        record.stdout += line + "\n"
        self._publish(record, {"type": "log", "line": line})

    def _set_status(self, record: RunRecord, status: str, **fields: Any) -> None:
        record.status = status
        for key, value in fields.items():
            setattr(record, key, value)
        self._persist(record)
        self._publish(
            record,
            {
                "type": "status",
                "status": record.status,
                "exit_code": record.exit_code,
            },
        )

    def _finish(
        self,
        record: RunRecord,
        status: str,
        *,
        exit_code: int | None = None,
        error: str | None = None,
    ) -> None:
        if exit_code is not None:
            record.exit_code = exit_code
        if error is not None:
            record.error = error
        if record.finished_at is None:
            record.finished_at = _now()
        # The report and the cleanup happen before the status flips, so a
        # terminal status means the folder is already as it will stay.
        self._write_report(record, status)
        self._clean_work_dir(record)
        self._set_status(record, status)

    def _clean_work_dir(self, record: RunRecord) -> None:
        """Empty the run's work folder when the settings ask for it.

        The outputs and the report sit next to it in the run's own folder, so
        what goes is only the inputs, the command's temp files and whatever
        else it left in ``.cpg_work``. The folder and its ``work``/``tmp``
        directories stay: they are bind-mounted, and Docker Desktop stops
        seeing a mount path that was deleted and re-created.
        """
        if record.work_dir is None:
            return
        if not self.store.load_settings().clean_work_dir:
            return
        try:
            _empty_work_dir(Path(record.work_dir))
        except OSError:
            pass
        record.work_dir = None
