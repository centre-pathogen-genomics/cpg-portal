"""The installer follows the pack on disk, not the one read at startup."""

import hashlib
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from cpg_runner.config import Resources
from cpg_runner.installer import Installer
from cpg_runner.state import StateStore
from support import (
    BlockingDocker,
    FakeDocker,
    FakeDoctor,
    make_databases,
    make_runner,
    make_tool,
    wait_for,
)


def _installer(
    tmp_path: Path, environment_yml: Path | None
) -> tuple[Installer, FakeDocker, StateStore]:
    resources = Resources(
        tool=make_tool(),
        runner=make_runner(),
        environment_yml=environment_yml,
    )
    docker = FakeDocker()
    store = StateStore(
        tmp_path / "data",
        tool_name="my tool",
        documents_dir=tmp_path / "docs",
        default_cpus=1,
    )
    installer = Installer(
        resources=resources,
        docker=docker,
        doctor=FakeDoctor(),
        store=store,
        databases=make_databases(tmp_path, tool_id=resources.tool.id),
    )
    return installer, docker, store


def _serve_runtime(monkeypatch, body: bytes, headers: dict[str, str]) -> None:
    """Answer the runtime image download with ``body`` and ``headers``."""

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


def test_a_runtime_rebuilt_since_the_pack_still_installs(tmp_path, monkeypatch):
    """The pack pins the checksum of the image served when it was downloaded;
    a runtime released since then is verified against what is served now."""
    installer, docker, _ = _installer(tmp_path, None)
    docker._image_present = False
    body = b"rebuilt image"
    served = hashlib.sha256(body).hexdigest()
    assert served != installer.runner.runtime_image.sha256
    _serve_runtime(monkeypatch, body, {"X-Checksum-SHA256": served})

    installer._install_image()

    assert len(docker.loaded) == 1


def test_a_runtime_download_that_fails_its_checksum_is_refused(tmp_path, monkeypatch):
    installer, docker, _ = _installer(tmp_path, None)
    docker._image_present = False
    _serve_runtime(
        monkeypatch,
        b"truncated",
        {"X-Checksum-SHA256": hashlib.sha256(b"whole image").hexdigest()},
    )

    with pytest.raises(RuntimeError, match="checksum mismatch"):
        installer._install_image()

    assert docker.loaded == []
    assert not installer._runtime_tar().exists()


def test_a_removed_environment_is_not_installed(tmp_path):
    """A pack re-imported without its environment must not mount the old file."""
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, docker, _store = _installer(tmp_path, environment)

    assert installer.needs_environment is True
    assert installer.status() == "env_missing"

    environment.unlink()

    assert installer.needs_environment is False
    assert installer.status() == "installed"

    installer.start()
    wait_for(lambda: installer.state == "installed")

    assert docker.run_args == []


def test_an_environment_on_disk_is_created(tmp_path):
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: [python=3.11]\n")
    installer, docker, store = _installer(tmp_path, environment)

    installer.start()
    marker = store.environment_marker(installer.tool.id)
    wait_for(marker.is_file)

    assert len(docker.run_args) == 1
    assert "mamba env create" in " ".join(docker.run_args[0])


def test_the_environment_is_built_from_a_staged_copy(tmp_path):
    """Docker Desktop can lose sight of a pack file under Application Support,
    so the install binds a temp copy that exists for the run and is removed."""
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")

    class InspectingDocker(FakeDocker):
        def __init__(self) -> None:
            super().__init__()
            self.mounted: list[Path] = []

        def run(self, args, on_line) -> int:
            mount = next(part for part in args if part.startswith("type=bind,source="))
            path = Path(mount.split("source=", 1)[1].split(",", 1)[0])
            self.mounted.append(path)
            assert path.is_file()
            assert path.read_text() == environment.read_text()
            return super().run(args, on_line)

    docker = InspectingDocker()
    store = StateStore(
        tmp_path / "data",
        tool_name="my tool",
        documents_dir=tmp_path / "docs",
        default_cpus=1,
    )
    installer = Installer(
        resources=Resources(
            tool=make_tool(), runner=make_runner(), environment_yml=environment
        ),
        docker=docker,
        doctor=FakeDoctor(),
        store=store,
        databases=make_databases(tmp_path, tool_id="tool-1"),
    )

    installer.start()
    wait_for(lambda: store.environment_marker(installer.tool.id).is_file())

    assert len(docker.mounted) == 1
    staged = docker.mounted[0]
    assert staged != environment
    assert "cpg-runner-environment-" in staged.parent.name
    assert not staged.parent.exists()


def test_the_install_log_names_the_post_install_command(tmp_path):
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, docker, store = _installer(tmp_path, environment)
    installer.tool.post_install = "sleep 60"

    installer.start()
    marker = store.environment_marker(installer.tool.id)
    wait_for(marker.is_file)

    assert any("Running post-install: sleep 60" == line for line in _lines(installer))
    assert len(docker.run_args) == 2


def test_the_install_log_is_persisted_to_disk(tmp_path):
    """Every line the sidecar emits is appended to a durable per-tool file, so
    a failed install can be inspected after the dialog and its stream are gone."""
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, docker, store = _installer(tmp_path, environment)

    installer.start()
    marker = store.environment_marker(installer.tool.id)
    wait_for(marker.is_file)

    log = installer.log_path.read_text(encoding="utf-8")
    assert f"Install log: {installer.log_path}" in log
    assert "line one" in log
    assert "line two" in log


def test_a_failed_environment_install_surfaces_the_output_tail(tmp_path):
    """A failing mamba env create must report *why*, not a bare generic
    message. The recent output is included in the failure the dashboard shows."""
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    installer, docker, store = _installer(tmp_path, environment)
    docker.returncode = 1

    installer.start()
    wait_for(lambda: installer.state == "failed")

    failures = [
        line
        for line in _lines(installer)
        if "Tool environment installation failed" in line
    ]
    assert failures, "the failure must be logged"
    assert "line one" in failures[0]
    assert "line two" in failures[0]
    # And it is preserved on disk for later inspection.
    assert "line one" in installer.log_path.read_text(encoding="utf-8")


class CancellingDocker(BlockingDocker):
    """Blocks like a real install; cancel() removes the container to unblock it."""

    def rm_force(self, name: str) -> int:
        self.release.set()
        return super().rm_force(name)


def test_cancelling_a_running_install_cleans_up(tmp_path):
    """Cancel must stop the blocked docker command, not report a failure, and
    remove the half-built environment so Retry starts from a clean slate."""
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    resources = Resources(
        tool=make_tool(), runner=make_runner(), environment_yml=environment
    )
    docker = CancellingDocker()
    store = StateStore(
        tmp_path / "data",
        tool_name="my tool",
        documents_dir=tmp_path / "docs",
        default_cpus=1,
    )
    installer = Installer(
        resources=resources,
        docker=docker,
        doctor=FakeDoctor(),
        store=store,
        databases=make_databases(tmp_path, tool_id=resources.tool.id),
    )

    installer.start()
    wait_for(docker.started.is_set)

    installer.cancel()
    wait_for(lambda: installer.state != "installing")

    assert installer.state != "failed"
    assert not store.environment_marker(installer.tool.id).exists()
    assert f"cpg-runner-install-{installer.tool.id}" in docker.removed
    assert "Installation cancelled." in _lines(installer)


class CorruptCacheDocker(FakeDocker):
    """Fails the first env create the way libmamba does on a corrupt cache."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.calls = 0

    def run(self, args, on_line) -> int:
        self.calls += 1
        self.run_args.append(args)
        if self.calls == 1:
            on_line(
                "critical libmamba [json.exception.parse_error.101] parse error "
                "at line 1, column 1"
            )
            return 1
        on_line("done")
        return 0


def test_a_corrupt_package_cache_is_cleaned_and_retried(tmp_path):
    """libmamba cannot recover from a corrupt shared cache itself; the installer
    must clean it with mamba and build the environment again instead of failing."""
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")
    resources = Resources(
        tool=make_tool(), runner=make_runner(), environment_yml=environment
    )
    docker = CorruptCacheDocker()
    store = StateStore(
        tmp_path / "data",
        tool_name="my tool",
        documents_dir=tmp_path / "docs",
        default_cpus=1,
    )
    installer = Installer(
        resources=resources,
        docker=docker,
        doctor=FakeDoctor(),
        store=store,
        databases=make_databases(tmp_path, tool_id=resources.tool.id),
    )

    installer.start()
    wait_for(store.environment_marker(installer.tool.id).is_file)

    assert docker.calls == 3
    assert any("mamba clean" in " ".join(args) for args in docker.run_args)


def test_env_creation_is_serialized_across_tools(tmp_path):
    """Every tool has its own sidecar but they share one package-cache volume;
    two env creates must not run at the same time."""
    environment = tmp_path / "environment.yml"
    environment.write_text("channels: [conda-forge]\ndependencies: []\n")

    def build(tool_id: str, docker) -> Installer:
        resources = Resources(
            tool=make_tool(id=tool_id),
            runner=make_runner(),
            environment_yml=environment,
        )
        store = StateStore(
            tmp_path / tool_id / "data",
            tool_name="my tool",
            documents_dir=tmp_path / "docs",
            default_cpus=1,
        )
        return Installer(
            resources=resources,
            docker=docker,
            doctor=FakeDoctor(),
            store=store,
            databases=make_databases(tmp_path, tool_id=resources.tool.id),
        )

    first = build("tool-a", BlockingDocker())
    second = build("tool-b", FakeDocker())

    first.start()
    wait_for(first.docker.started.is_set)
    second.start()
    wait_for(lambda: "Installing tool environment…" in _lines(second))

    # The first install holds the shared lock, so the second has not started.
    assert second.docker.run_args == []

    first.docker.release.set()
    wait_for(first.store.environment_marker(first.tool.id).is_file)
    wait_for(second.store.environment_marker(second.tool.id).is_file)

    assert second.docker.run_args


def _lines(installer: Installer) -> list[str]:
    return [
        message["line"] for message in installer.channel.history() if "line" in message
    ]
