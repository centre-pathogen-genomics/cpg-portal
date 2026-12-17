"""The installer follows the pack on disk and uses the shared runtime."""

import hashlib
import threading
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from support import (
    FakeDoctor,
    FakeRuntime,
    make_databases,
    make_runner,
    make_tool,
    wait_for,
)

from cpg_runner.config import Resources
from cpg_runner.installer import Installer
from cpg_runner.state import StateStore


def _installer(
    tmp_path: Path,
    environment_yml: Path | None,
    *,
    runtime: FakeRuntime | None = None,
    tool_id: str = "tool-1",
) -> tuple[Installer, FakeRuntime, StateStore]:
    resources = Resources(
        tool=make_tool(id=tool_id),
        runner=make_runner(),
        environment_yml=environment_yml,
    )
    runtime = runtime or FakeRuntime(runtime_dir=tmp_path / "runtime")
    store = StateStore(
        tmp_path / tool_id / "data",
        tool_name="my tool",
        documents_dir=tmp_path / "docs",
        default_cpus=1,
    )
    installer = Installer(
        resources=resources,
        runtime=runtime,
        doctor=FakeDoctor(),
        store=store,
        databases=make_databases(tmp_path, tool_id=resources.tool.id),
    )
    return installer, runtime, store


def _serve_runtime(monkeypatch, body: bytes, headers: dict[str, str]) -> None:
    class Response:
        def __init__(self) -> None:
            self.headers = httpx.Headers(headers)

        def raise_for_status(self) -> None:
            pass

        def iter_bytes(self, _size):
            yield body

    @contextmanager
    def stream(_method, _url, **_kwargs):
        yield Response()

    monkeypatch.setattr("cpg_runner.installer.httpx.stream", stream)


def _lines(installer: Installer) -> list[str]:
    return [
        message["line"] for message in installer.channel.history() if "line" in message
    ]


def _sandbox_calls(runtime: FakeRuntime) -> list[list[str]]:
    return [args for args in runtime.run_args if args[0] == "bwrap"]


def test_a_runtime_rebuilt_since_the_pack_still_installs(tmp_path, monkeypatch):
    installer, runtime, _ = _installer(tmp_path, None)
    runtime._installed = False
    body = b"rebuilt rootfs"
    served = hashlib.sha256(body).hexdigest()
    assert served != installer.runner.runtime.sha256
    _serve_runtime(monkeypatch, body, {"X-Checksum-SHA256": served})

    installer._install_runtime()

    assert runtime.ensured
    assert installer._runtime_tar().read_bytes() == body
    assert "Downloading Linux runtime…" in _lines(installer)
    assert "Starting Linux runtime…" in _lines(installer)
    assert "Setting up Linux runtime…" in _lines(installer)


def test_runtime_download_uses_pack_checksum_when_header_missing(tmp_path, monkeypatch):
    installer, runtime, _ = _installer(tmp_path, None)
    runtime._installed = False
    body = b"pinned rootfs"
    installer.runner.runtime.sha256 = hashlib.sha256(body).hexdigest()
    _serve_runtime(monkeypatch, body, {})

    installer._install_runtime()

    assert runtime.ensured
    assert installer._runtime_tar().read_bytes() == body


def test_a_runtime_download_that_fails_its_checksum_is_refused(tmp_path, monkeypatch):
    installer, runtime, _ = _installer(tmp_path, None)
    runtime._installed = False
    _serve_runtime(
        monkeypatch,
        b"truncated",
        {"X-Checksum-SHA256": hashlib.sha256(b"whole rootfs").hexdigest()},
    )

    with pytest.raises(RuntimeError, match="checksum mismatch"):
        installer._install_runtime()

    assert not runtime.ensured
    assert not installer._runtime_tar().exists()


def test_runtime_state_tracks_missing_runtime(tmp_path):
    installer, runtime, _ = _installer(tmp_path, None)
    runtime._installed = False
    assert installer.status() == "runtime_missing"
    runtime._installed = True
    assert installer.status() == "installed"


def test_a_removed_environment_is_not_installed(tmp_path):
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, runtime, _store = _installer(tmp_path, environment)

    assert installer.needs_environment is True
    assert installer.status() == "env_missing"
    environment.unlink()
    assert installer.needs_environment is False
    assert installer.status() == "installed"

    installer.start()
    wait_for(lambda: installer.state == "installed")
    assert runtime.ensured
    assert "Linux runtime is already installed." in _lines(installer)
    assert not _sandbox_calls(runtime)


def test_an_environment_on_disk_is_created(tmp_path):
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: [python=3.11]\n")
    installer, runtime, store = _installer(tmp_path, environment)

    installer.start()
    wait_for(lambda: installer.state == "installed")

    assert store.environment_marker(installer.tool.id).is_file()
    (args,) = _sandbox_calls(runtime)
    assert "mamba env create" in " ".join(args)
    assert str(environment) in args
    assert "/pkgs" in args
    assert "/conda/tool-1" in args


def test_an_invisible_environment_is_staged_in_the_runtime_dir(tmp_path):
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")

    class InspectingRuntime(FakeRuntime):
        mounted: Path | None = None

        def guest_path(self, path):
            if Path(path) == environment:
                return None
            return super().guest_path(path)

        def exec(self, args, on_line, name=None):
            if args[0] == "bwrap":
                index = args.index("/tmp/environment.yml")
                self.mounted = Path(args[index - 1])
                assert self.mounted.read_text() == environment.read_text()
            return super().exec(args, on_line, name=name)

    runtime = InspectingRuntime(runtime_dir=tmp_path / "runtime")
    installer, _, _ = _installer(tmp_path, environment, runtime=runtime)
    installer.start()
    wait_for(lambda: installer.state == "installed")

    assert runtime.mounted is not None
    assert runtime.mounted.is_relative_to(runtime.runtime_dir)
    assert not runtime.mounted.exists()


def test_the_install_log_names_the_post_install_command(tmp_path):
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, runtime, store = _installer(tmp_path, environment)
    installer.tool.post_install = "sleep 60"

    installer.start()
    wait_for(lambda: installer.state == "installed")

    assert store.environment_marker(installer.tool.id).is_file()
    assert "Running post-install: sleep 60" in _lines(installer)
    calls = _sandbox_calls(runtime)
    assert len(calls) == 2
    assert "source /opt/conda/bin/activate /conda/tool-1; sleep 60" in calls[1][-1]


def test_post_install_failure_removes_incomplete_environment(tmp_path):
    class FailingPostInstallRuntime(FakeRuntime):
        calls = 0

        def exec(self, args, on_line, name=None):
            if args[0] == "bwrap":
                self.calls += 1
                if self.calls == 2:
                    on_line("post-install failed")
                    return 1
            return super().exec(args, on_line, name=name)

    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, runtime, store = _installer(
        tmp_path,
        environment,
        runtime=FailingPostInstallRuntime(runtime_dir=tmp_path / "runtime"),
    )
    installer.tool.post_install = "false"
    installer.start()
    wait_for(lambda: installer.state == "failed")

    assert any("Post-install failed" in line for line in _lines(installer))
    assert not store.environment_marker(installer.tool.id).exists()
    assert installer.tool.id not in runtime.environments


def test_the_install_log_is_persisted_to_disk(tmp_path):
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, _, _ = _installer(tmp_path, environment)

    installer.start()
    wait_for(lambda: installer.state == "installed")

    log = installer.log_path.read_text(encoding="utf-8")
    assert f"Install log: {installer.log_path}" in log
    assert "line one" in log
    assert "line two" in log


def test_a_failed_environment_install_surfaces_the_output_tail(tmp_path):
    class FailingRuntime(FakeRuntime):
        def exec(self, args, on_line, name=None):
            if args[0] == "bwrap":
                self.returncode = 1
            return super().exec(args, on_line, name=name)

    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, runtime, store = _installer(
        tmp_path, environment, runtime=FailingRuntime(runtime_dir=tmp_path / "runtime")
    )

    installer.start()
    wait_for(lambda: installer.state == "failed")

    failures = [
        line
        for line in _lines(installer)
        if "Tool environment installation failed" in line
    ]
    assert failures
    assert "line one" in failures[0]
    assert "line two" in failures[0]
    assert "line one" in installer.log_path.read_text(encoding="utf-8")
    assert not store.environment_marker(installer.tool.id).exists()
    assert installer.tool.id not in runtime.environments


class BlockingRuntime(FakeRuntime):
    def __init__(self, *, runtime_dir):
        super().__init__(runtime_dir=runtime_dir)
        self.started = threading.Event()
        self.release = threading.Event()

    def exec(self, args, on_line, name=None):
        if args[0] == "bwrap":
            self.started.set()
            self.release.wait(timeout=5)
        return super().exec(args, on_line, name=name)


class CancellingRuntime(BlockingRuntime):
    def kill(self, name):
        self.release.set()
        return super().kill(name)


def test_cancelling_a_running_install_cleans_up(tmp_path):
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, runtime, store = _installer(
        tmp_path,
        environment,
        runtime=CancellingRuntime(runtime_dir=tmp_path / "runtime"),
    )

    installer.start()
    wait_for(runtime.started.is_set)
    installer.cancel()
    wait_for(lambda: installer.state != "installing")

    assert installer.state == "env_missing"
    assert not store.environment_marker(installer.tool.id).exists()
    assert installer.tool.id not in runtime.environments
    assert f"install-{installer.tool.id}" in runtime.removed
    assert "Installation cancelled." in _lines(installer)


def test_cancelling_cache_cleanup_does_not_retry(tmp_path):
    class CleaningRuntime(FakeRuntime):
        def __init__(self, *, runtime_dir):
            super().__init__(runtime_dir=runtime_dir)
            self.started = threading.Event()
            self.release = threading.Event()
            self.creates = 0
            self.clean_name = None

        def exec(self, args, on_line, name=None):
            if args[0] == "bwrap":
                self.creates += 1
                on_line("package cache may be corrupted")
                return 1
            return super().exec(args, on_line, name=name)

        def clean_pkgs(self, config, *, name=None, on_line=None):
            self.clean_name = name
            self.started.set()
            self.release.wait(timeout=5)
            return 130

        def kill(self, name):
            self.release.set()
            return super().kill(name)

    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, runtime, _ = _installer(
        tmp_path, environment, runtime=CleaningRuntime(runtime_dir=tmp_path / "runtime")
    )
    installer.start()
    wait_for(runtime.started.is_set)
    installer.cancel()
    wait_for(lambda: installer.state != "installing")

    assert installer.state == "env_missing"
    assert runtime.clean_name == f"install-{installer.tool.id}"
    assert runtime.creates == 1
    assert installer.tool.id not in runtime.environments
    assert "Installation cancelled." in _lines(installer)


def test_a_corrupt_package_cache_is_cleaned_and_retried(tmp_path):
    class CorruptCacheRuntime(FakeRuntime):
        calls = 0
        cleaned = 0

        def exec(self, args, on_line, name=None):
            if args[0] == "bwrap":
                self.calls += 1
                if self.calls == 1:
                    on_line(
                        "critical libmamba [json.exception.parse_error.101] parse error"
                    )
                    return 1
            return super().exec(args, on_line, name=name)

        def clean_pkgs(self, config, *, name=None, on_line=None):
            self.cleaned += 1
            return 0

    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, runtime, _ = _installer(
        tmp_path,
        environment,
        runtime=CorruptCacheRuntime(runtime_dir=tmp_path / "runtime"),
    )

    installer.start()
    wait_for(lambda: installer.state == "installed")

    assert runtime.calls == 2
    assert runtime.cleaned == 1


def test_env_creation_is_serialized_across_tools(tmp_path):
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    first, first_runtime, _ = _installer(
        tmp_path,
        environment,
        runtime=BlockingRuntime(runtime_dir=tmp_path / "runtime"),
        tool_id="tool-a",
    )
    second, second_runtime, _ = _installer(tmp_path, environment, tool_id="tool-b")

    first.start()
    wait_for(first_runtime.started.is_set)
    second.start()
    wait_for(lambda: "Waiting for another tool's install to finish…" in _lines(second))
    assert not _sandbox_calls(second_runtime)

    first_runtime.release.set()
    wait_for(lambda: first.state == "installed")
    wait_for(lambda: second.state == "installed")
    assert _sandbox_calls(second_runtime)


def test_removing_environment_keeps_shared_runtime(tmp_path):
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, runtime, store = _installer(tmp_path, environment)
    runtime.environments.add(installer.tool.id)
    store.write_environment_marker(installer.tool.id, {"tool_id": installer.tool.id})
    archive = installer._runtime_tar()
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(b"shared")

    assert installer.remove() == "env_missing"
    assert installer.tool.id not in runtime.environments
    assert not store.environment_marker(installer.tool.id).exists()
    assert archive.read_bytes() == b"shared"
    assert runtime.installed(installer.runner.runtime)
