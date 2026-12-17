"""Shared test doubles."""

import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from cpg_runner.config import RunnerConfig, ToolConfig
from cpg_runner.databases import DatabaseStore, PackDatabase
from cpg_runner.events import EventChannel
from cpg_runner.installer import InstallAlreadyRunning, InstallBlocked
from cpg_runner.runs import (
    TERMINAL_STATUSES,
    RunConflict,
    RunFolderExists,
    RunNotFound,
    RunRecord,
)


def make_tool(**overrides) -> ToolConfig:
    data = {
        "id": "tool-1",
        "name": "my tool",
        "version": "1.2",
        "command": "printf hi > out.txt",
        "params": [],
        "targets": [{"path": "out.txt", "target_type": "text", "required": True}],
        "min_cpus": 1,
    }
    data.update(overrides)
    return ToolConfig.model_validate(data)


def make_runner(**overrides) -> RunnerConfig:
    data = {
        "schema_version": 2,
        "platform": "mac-arm64",
        "runtime": {
            "arch": "linux-arm64",
            "tag": "cpg-runner-rootfs:1",
            "url": "https://portal.example/api/v1/runner/runtime-rootfs/linux-arm64",
            "sha256": "a" * 64,
        },
        "tool_name": "my tool",
    }
    data.update(overrides)
    return RunnerConfig.model_validate(data)


def make_databases(
    tmp_path: Path,
    *,
    tool_id: str = "tool-1",
    entries: list[PackDatabase] | None = None,
) -> DatabaseStore:
    """A store on a temp directory; no pack entries unless a test attaches one."""
    return DatabaseStore(
        databases_dir=tmp_path / "databases",
        tool_id=tool_id,
        pack_entries=list(entries or []),
    )


def make_database(
    *,
    name: str = "mlst",
    version: str = "1",
    versions: list[str] | None = None,
    default_version: str | None = None,
    mount_name: str | None = None,
    required: bool = True,
    versioning: str = "pinned",
    install_vars: list[dict] | None = None,
) -> PackDatabase:
    """One pack entry: a database with the versions the portal published."""
    labels = versions if versions is not None else [version]
    return PackDatabase.model_validate(
        {
            "mount_name": mount_name or name,
            "required": required,
            "default_version": default_version or (labels[-1] if labels else None),
            "database": {
                "name": name,
                "versioning": versioning,
                "install_command": f"echo building {name}",
                "install_vars": install_vars or [],
            },
            "versions": [
                {
                    "version": label,
                    "install_command": f"echo building {name} {label}",
                }
                for label in labels
            ],
        }
    )


class FakeRuntime:
    kind = "host"

    def __init__(
        self, *, runtime_dir=None, available=True, installed=True, returncode=0
    ):
        self._temp_dir = (
            tempfile.TemporaryDirectory(prefix="cpg-test-")
            if runtime_dir is None
            else None
        )
        self.runtime_dir = Path(
            runtime_dir if runtime_dir is not None else self._temp_dir.name
        )
        self.state = str(self.runtime_dir / "state")
        self._available = available
        self._installed = installed
        self.returncode = returncode
        self.environments = set()
        self.removed = []
        self.ensured = []
        self.collected = []
        self.cancelled = set()
        self.run_args = []
        self.names = []
        self.run_lines = ["line one", "line two"]

    def available(self):
        return self._available

    def diagnose(self):
        return FakeDoctor(ready=self._available).diagnose()

    def installed(self, config):
        return self._installed

    def start_if_installed(self, config):
        return self._installed

    def ensure(self, config, download_path, log, *, name=None):
        self.ensured.append(Path(download_path))
        self._installed = True

    def guest_path(self, path):
        return str(path)

    def rootfs(self, config):
        return f"{self.state}/rootfs/{config.sha256[:16]}"

    def bwrap(self, config):
        return ["bwrap"]

    def env_installed(self, tool_id):
        return tool_id in self.environments

    def remove_env(self, tool_id):
        self.environments.discard(tool_id)
        return 0

    def clean_pkgs(self, config, *, name=None, on_line=None):
        return self.returncode

    def reset_cancellation(self, *names):
        self.cancelled.difference_update(names)

    def gc(self, tools_dir):
        self.collected.append(Path(tools_dir))

    def kill(self, name):
        self.removed.append(name)
        self.cancelled.add(name)

    def exec(self, args, on_line, name=None):
        self.run_args.append(list(args))
        self.names.append(name)
        if args[:2] == ["mkdir", "-p"]:
            for path in args[2:]:
                prefix = self.state + "/conda/"
                if str(path).startswith(prefix):
                    self.environments.add(str(path)[len(prefix) :])
        for line in self.run_lines:
            on_line(line)
        return self.returncode


def _mount_source(args, target):
    for index in range(len(args) - 2):
        if args[index] in ("--bind", "--ro-bind") and args[index + 2] == target:
            return Path(args[index + 1])
    return None


class WritingRuntime(FakeRuntime):
    def __init__(self, *, write=True, files=None, **kwargs):
        super().__init__(**kwargs)
        self.write = write
        self.files = files if files is not None else {"out.txt": "hi"}

    def exec(self, args, on_line, name=None):
        work = _mount_source(args, "/work")
        if self.write and work is not None:
            for filename, content in self.files.items():
                path = work / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
        return super().exec(args, on_line, name=name)


class BlockingRuntime(FakeRuntime):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.started = threading.Event()
        self.release = threading.Event()

    def exec(self, args, on_line, name=None):
        self.started.set()
        self.release.wait(5)
        return super().exec(args, on_line, name=name)


class DataRuntime(FakeRuntime):
    def __init__(self, *, files=None, **kwargs):
        super().__init__(**kwargs)
        self.files = files if files is not None else {"data.txt": "db\n"}

    def exec(self, args, on_line, name=None):
        data = _mount_source(args, "/data")
        if data is not None and self.returncode == 0:
            for filename, content in self.files.items():
                path = data / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
        return super().exec(args, on_line, name=name)


def completed(returncode: int = 0, stdout="", stderr="") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


class FakeDoctor:
    def __init__(self, *, ready: bool = True, actions=None) -> None:
        self.ready = ready
        self.actions = list(actions or [])
        self.blocking = None if ready else "wsl_missing"

    def diagnose(self):
        return {
            "platform": "win",
            "kind": "wsl",
            "ready": self.ready,
            "blocking": self.blocking,
            "error": None if self.ready else "WSL is unavailable",
            "actions": self.actions if not self.ready else [],
            "instructions": "" if self.ready else "Install WSL and restart Windows.",
            "download_url": None,
        }

    def run_action(self, action_id, emit):
        emit("action started")


class ActionDoctor(FakeDoctor):
    def __init__(self) -> None:
        super().__init__(
            ready=False, actions=[{"id": "install-wsl", "label": "Install WSL"}]
        )
        self.started = threading.Event()
        self.release = threading.Event()

    def diagnose(self):
        report = super().diagnose()
        report["actions"] = (
            [] if self.ready else [{"id": "install-wsl", "label": "Install WSL"}]
        )
        return report

    def run_action(self, action_id, emit):
        self.started.set()
        self.release.wait(5)
        emit("line one")
        emit("line two")
        self.ready = True


class FakeInstaller:
    def __init__(self) -> None:
        self.needs_environment = False
        self.state = "installed"
        self.channel = EventChannel()
        self.blocked: dict | None = None
        self._running = False

    def status(self) -> str:
        return self.state

    def env_installed(self) -> bool:
        return True

    def start(self, databases=None) -> str:
        if self.blocked is not None:
            raise InstallBlocked(self.blocked)
        if self._running:
            raise InstallAlreadyRunning("Installation already running")
        self._running = True
        self.state = "installing"
        self.selected = databases
        return "installing"

    def remove(self) -> str:
        self._running = False
        self.state = "not_installed"
        return "not_installed"

    def cancel(self) -> str:
        self._running = False
        self.state = "not_installed"
        return "cancelling"


class FakeRunManager:
    def __init__(self) -> None:
        self.records: dict[str, RunRecord] = {}
        self.channels: dict[str, EventChannel] = {}

    def start(
        self, params: dict, cpus: int, *, name: str = "", databases=None
    ) -> RunRecord:
        if params.get("fail"):
            raise ValueError("Missing required parameter: x")
        if params.get("conflict"):
            raise RunFolderExists('A folder named "my run" already exists in /tmp/runs')
        record = RunRecord(
            id=str(uuid.uuid4()),
            name=name or "unnamed-run",
            status="pending",
            params=params,
            cpus=cpus,
            created_at="2026-01-01T00:00:00+00:00",
        )
        self.records[record.id] = record
        return record

    def get(self, run_id: str) -> RunRecord:
        if run_id not in self.records:
            raise RunNotFound(run_id)
        return self.records[run_id]

    def cancel(self, run_id: str) -> RunRecord:
        record = self.get(run_id)
        if record.status in TERMINAL_STATUSES:
            raise RunConflict("Run already finished")
        record.status = "cancelled"
        return record

    def subscribe(self, run_id: str):
        record = self.get(run_id)
        channel = self.channels.setdefault(run_id, EventChannel())
        channel.publish({"type": "status", "status": record.status, "exit_code": None})
        return channel.history(), channel


def wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")
