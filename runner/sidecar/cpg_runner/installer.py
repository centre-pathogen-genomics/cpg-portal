"""Download the Linux runtime and build the tool's conda environment."""

import hashlib
import posixpath
import shlex
import shutil
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx

from .config import Resources
from .databases import (
    DatabaseError,
    DatabaseStore,
    DatabaseView,
    InstallCancelled,
)
from .doctor import Doctor
from .events import EventChannel
from .filelock import exclusive_lock
from .runtime import Runtime
from .sandbox import build_sandbox
from .state import StateStore

DOWNLOAD_CHUNK = 1024 * 256
DOWNLOAD_LOG_STEP = 10 * 1024 * 1024
# Lines kept in memory so a failure can show why it happened even after the
# log file is truncated by the next attempt.
FAILURE_TAIL_LINES = 200
# The portal sends the checksum of the archive it currently serves.
RUNTIME_SHA256_HEADER = "X-Checksum-SHA256"


class InstallBlocked(Exception):
    def __init__(self, report: dict) -> None:
        super().__init__("The Linux runtime is not ready")
        self.report = report


class InstallAlreadyRunning(Exception):
    pass


class Installer:
    def __init__(
        self,
        *,
        resources: Resources,
        runtime: Runtime,
        doctor: Doctor,
        store: StateStore,
        databases: DatabaseStore,
    ) -> None:
        self.resources = resources
        self.tool = resources.tool
        self.runner = resources.runner
        self.runtime = runtime
        self.doctor = doctor
        self.store = store
        self.databases = databases
        self.channel = EventChannel()
        # Durable install log: every line the sidecar emits is appended here, so
        # a failed install can always be inspected after the dialog closes and
        # the in-memory stream is gone. Per tool, under the tool's data dir.
        self.log_path = self.store.data_dir / "environments" / "install.log"
        # Ring buffer of recent lines, included in a raised failure so the UI
        # shows why an install failed instead of a bare "installation failed".
        self._recent: deque[str] = deque(maxlen=FAILURE_TAIL_LINES)
        # Injected by tests to keep the heartbeat quick.
        self.heartbeat_seconds = 5.0
        self._lock = threading.Lock()
        self._installing = False
        self._failure: str | None = None
        self._thread: threading.Thread | None = None
        # Set by cancel(): the install thread checks it between steps and the
        # running sandbox is killed, so a cancel takes effect promptly.
        self._cancel = threading.Event()
        self._environment_started = False

    # -- state -------------------------------------------------------------

    @property
    def needs_environment(self) -> bool:
        """Whether the pack on disk still carries a conda environment.

        Read live: importing a pack replaces its files, and a tool whose
        environment was removed must not keep installing the old one.
        """
        path = self.resources.environment_yml
        return path is not None and path.is_file()

    @property
    def state(self) -> str:
        if self._installing:
            return "installing"
        if self._failure is not None:
            return "failed"
        return self.status()

    def status(self) -> str:
        if not self.runtime.available() or not self.runtime.installed(
            self.runner.runtime
        ):
            return "runtime_missing"
        if self.needs_environment and not self._env_installed():
            return "env_missing"
        return "installed"

    def _env_installed(self) -> bool:
        if not self.store.environment_marker(self.tool.id).is_file():
            return False
        return self.runtime.env_installed(self.tool.id)

    def env_installed(self) -> bool:
        return self._env_installed() if self.needs_environment else True

    # -- operations --------------------------------------------------------

    def start(self, databases: list[tuple[str, dict[str, str]]] | None = None) -> str:
        """Install the tool; ``databases=None`` installs each required
        database's default version, leaving the choice to the user otherwise.
        """
        selection = (
            [
                (view.key, {})
                for view in self.databases.views()
                if view.required and view.is_default and view.status != "installed"
            ]
            if databases is None
            else list(databases)
        )
        known = {view.key for view in self.databases.views()}
        unknown = sorted(key for key, _ in selection if key not in known)
        if unknown:
            raise DatabaseError(f"Unknown databases: {', '.join(unknown)}")
        with self._lock:
            if self._installing:
                raise InstallAlreadyRunning("Installation already running")
            report = self.doctor.diagnose()
            if not report["ready"]:
                raise InstallBlocked(report)
            self._installing = True
            self._failure = None
            self.runtime.reset_cancellation(
                f"install-{self.tool.id}", f"data-{self.tool.id}"
            )
            self._cancel.clear()
            self._environment_started = False
            self._recent.clear()
            self.channel.reset()
        # Outside the state lock: file I/O and logging both take the lock
        # themselves, and re-entering a plain Lock here would deadlock.
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self.log_path.write_text("", encoding="utf-8")
        except OSError:
            pass
        self._log(f"Install log: {self.log_path}")
        self._publish_state("installing")
        self._thread = threading.Thread(
            target=self._install, args=(selection,), daemon=True
        )
        self._thread.start()
        return "installing"

    def remove(self) -> str:
        with self._lock:
            if self._installing:
                raise InstallAlreadyRunning("Installation already running")
            if self.runtime.remove_env(self.tool.id) != 0:
                raise RuntimeError("Could not remove the tool environment")
            self.store.environment_marker(self.tool.id).unlink(missing_ok=True)
            self._failure = None
            state = self.status()
        self._publish_state(state)
        return state

    def cancel(self) -> str:
        """Stop a running install.

        The install thread may be blocked reading sandbox output. Killing the
        named process unblocks it; downloads stop at the next chunk.
        """
        with self._lock:
            if not self._installing:
                return self.state
            self._cancel.set()
        self._log("Cancelling installation…")
        self.runtime.kill(f"install-{self.tool.id}")
        self.runtime.kill(f"data-{self.tool.id}")
        return "cancelling"

    def _check_cancelled(self) -> None:
        if self._cancel.is_set():
            raise InstallCancelled()

    def _cleanup_partial(self) -> None:
        """Remove a partially created environment, leaving shared state intact."""
        if self._environment_started:
            if self.runtime.remove_env(self.tool.id) != 0:
                self._log("Could not remove the incomplete tool environment.")
            self.store.environment_marker(self.tool.id).unlink(missing_ok=True)
            self._environment_started = False

    def _finish_cancelled(self) -> None:
        self._log("Installation cancelled.")
        self._cleanup_partial()
        with self._lock:
            self._failure = None
            self._installing = False
        self._publish_state(self.status())

    def _runtime_tar(self) -> Path:
        config = self.runner.runtime
        return (
            self.runtime.runtime_dir
            / "downloads"
            / f"{config.arch}-{config.sha256[:16]}.rootfs.tar.gz"
        )

    def _install(self, selection: list[tuple[str, dict[str, str]]]) -> None:
        try:
            self._install_runtime()
            self._install_environment()
            self._check_cancelled()
            self._install_databases(selection)
            self._check_cancelled()
        except InstallCancelled:
            self._finish_cancelled()
            return
        except Exception as exc:  # noqa: BLE001 - reported to the UI
            if self._cancel.is_set():
                # The step failed because cancel killed its sandbox: that is
                # a cancellation, not an install failure.
                self._finish_cancelled()
                return
            self._cleanup_partial()
            message = str(exc)
            self._failure = message
            self._log(message)
            with self._lock:
                self._installing = False
            self._publish_state("failed")
            return
        with self._lock:
            self._installing = False
        self._publish_state("installed")

    def _install_databases(self, selection: list[tuple[str, dict[str, str]]]) -> None:
        """Install the selected databases; a failure does not fail the tool.

        The tool's own environment is usable without its optional data, and a
        required one that failed is visible in the Databases panel, so the
        loop carries on and names what failed.
        """
        if not selection:
            return
        labels = {
            view.key: f"{view.database.name} v{view.version}"
            for view in self.databases.views()
        }
        failed = False
        for key, values in selection:
            self._check_cancelled()
            try:
                self.databases.install(
                    key,
                    values,
                    force=False,
                    runtime=self.runtime,
                    config=self.runner.runtime,
                    log=self._log,
                    cancelled=self._check_cancelled,
                )
            except Exception as exc:  # noqa: BLE001 - reported, loop continues
                self._log(f"Database {labels.get(key, key)} failed: {exc}")
                failed = True
            # install() turns a cancel into a failure; this restores it.
            self._check_cancelled()
        if failed:
            self._log(
                "Some databases failed to install; retry them from the Databases panel."
            )

    def install_databases(
        self,
        selection: list[tuple[str, dict[str, str]]],
        *,
        force: bool,
    ) -> list[DatabaseView]:
        """Install databases from the Databases panel."""
        known = {view.key for view in self.databases.views()}
        unknown = sorted(key for key, _ in selection if key not in known)
        if unknown:
            raise DatabaseError(f"Unknown databases: {', '.join(unknown)}")

        def action() -> list[DatabaseView]:
            views: list[DatabaseView] = []
            for key, values in selection:
                self._check_cancelled()
                views.append(
                    self.databases.install(
                        key,
                        values,
                        force=force,
                        runtime=self.runtime,
                        config=self.runner.runtime,
                        log=self._log,
                        cancelled=self._check_cancelled,
                    )
                )
            return views

        return self._database_action(action)

    def update_database(
        self,
        key: str,
        values: dict[str, str],
        *,
        create_new: bool,
        version: str | None = None,
        install_command: str | None = None,
        size_bytes: int | None = None,
    ) -> DatabaseView:
        """Create a new version, or re-install over the current one."""
        view = next((view for view in self.databases.views() if view.key == key), None)
        if view is None:
            raise DatabaseError(f"Unknown databases: {key}")

        def action() -> list[DatabaseView]:
            # A rolling database has no upstream version to replace: every
            # install becomes a new dated version, keeping the old one.
            if create_new or view.database.versioning != "pinned":
                return [
                    self.databases.install_new_version(
                        key,
                        values,
                        version=version,
                        install_command=install_command,
                        size_bytes=size_bytes,
                        runtime=self.runtime,
                        config=self.runner.runtime,
                        log=self._log,
                        cancelled=self._check_cancelled,
                    )
                ]
            return [
                self.databases.install(
                    key,
                    values,
                    force=True,
                    runtime=self.runtime,
                    config=self.runner.runtime,
                    log=self._log,
                    cancelled=self._check_cancelled,
                )
            ]

        return self._database_action(action)[-1]

    def _database_action(
        self, action: Callable[[], list[DatabaseView]]
    ) -> list[DatabaseView]:
        """Run a database action on the install log channel.

        Shares the channel with the tool install, so `/api/install/logs` shows
        the progress of a per-database install too.
        """
        with self._lock:
            if self._installing:
                raise InstallAlreadyRunning("Installation already running")
            self._installing = True
            self._failure = None
            self.runtime.reset_cancellation(
                f"install-{self.tool.id}", f"data-{self.tool.id}"
            )
            self._cancel.clear()
            self._recent.clear()
            self.channel.reset()
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self.log_path.write_text("", encoding="utf-8")
        except OSError:
            pass
        self._log(f"Install log: {self.log_path}")
        self._publish_state("installing")
        views: list[DatabaseView] = []
        cancelled = False
        try:
            views = action()
        except InstallCancelled:
            # A database-only install must not tear down the tool's
            # environment, which a cancelled tool install cleans up.
            cancelled = True
        finally:
            with self._lock:
                self._installing = False
        if cancelled:
            self._log("Installation cancelled.")
            self._publish_state(self.state)
            # Tell the waiting request that this was a cancel, not an install
            # that happened to produce nothing.
            raise InstallCancelled()
        self._publish_state("installed")
        return views

    def _install_runtime(self) -> None:
        config = self.runner.runtime
        tar = self._runtime_tar()
        if self.runtime.installed(config):
            self._ensure_runtime(tar, installed=True)
            return
        if not config.url:
            raise RuntimeError("Linux runtime download URL is missing")
        tar.parent.mkdir(parents=True, exist_ok=True)
        # A separate download lock protects the shared archive until ensure has
        # finished using it. ensure takes its own lock for runtime state.
        with exclusive_lock(tar.with_suffix(tar.suffix + ".lock")):
            self._check_cancelled()
            if self.runtime.installed(config):
                self._ensure_runtime(tar, installed=True)
                return
            self._log("Downloading Linux runtime…")
            digest = hashlib.sha256()
            downloaded = 0
            logged = 0
            temporary: Path | None = None
            try:
                with httpx.stream(
                    "GET", config.url, follow_redirects=True, timeout=360
                ) as response:
                    response.raise_for_status()
                    published = response.headers.get(RUNTIME_SHA256_HEADER, "")
                    with tempfile.NamedTemporaryFile(
                        dir=tar.parent, delete=False
                    ) as handle:
                        temporary = Path(handle.name)
                        for chunk in response.iter_bytes(DOWNLOAD_CHUNK):
                            self._check_cancelled()
                            handle.write(chunk)
                            digest.update(chunk)
                            downloaded += len(chunk)
                            if downloaded - logged >= DOWNLOAD_LOG_STEP:
                                logged = downloaded
                                megabytes = downloaded // (1024 * 1024)
                                self._log(f"Downloading Linux runtime … {megabytes} MB")
                self._check_cancelled()
                expected = (published or config.sha256).strip().lower()
                if not expected or digest.hexdigest() != expected:
                    raise RuntimeError("Linux runtime checksum mismatch")
                temporary.replace(tar)
                self._ensure_runtime(tar, installed=False)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)

    def _ensure_runtime(self, tar: Path, *, installed: bool) -> None:
        self._check_cancelled()
        self._log("Starting Linux runtime…")
        if not installed:
            self._log("Setting up Linux runtime…")
        self.runtime.ensure(
            self.runner.runtime, tar, self._log, name=f"install-{self.tool.id}"
        )
        self._check_cancelled()
        if installed:
            self._log("Linux runtime is already installed.")

    def _install_environment(self) -> None:
        if not self.needs_environment:
            return
        if self._env_installed():
            self._log("Tool environment is already installed.")
            return
        environment_yml = self.resources.environment_yml
        assert environment_yml is not None
        config = self.runner.runtime
        target = f"/conda/{self.tool.id}"
        guest_env = posixpath.join(self.runtime.state, "conda", self.tool.id)
        guest_pkgs = posixpath.join(self.runtime.state, "pkgs")
        staging: Path | None = None
        try:
            source = self.runtime.guest_path(environment_yml)
            if source is None:
                # Stage inaccessible paths under the app-owned runtime directory.
                self.runtime.runtime_dir.mkdir(parents=True, exist_ok=True)
                staging = Path(
                    tempfile.mkdtemp(
                        prefix="environment-", dir=self.runtime.runtime_dir
                    )
                )
                staged = staging / "environment.yml"
                shutil.copyfile(environment_yml, staged)
                source = self.runtime.guest_path(staged)
                if source is None:
                    raise RuntimeError(
                        "The environment file is not visible to the Linux runtime"
                    )
            self._log("Installing tool environment…")
            # All tools share the same package cache, so creation and cleanup
            # must be serialized even when separate sidecars run concurrently.
            with exclusive_lock(
                self.runtime.runtime_dir / ".install-cache.lock",
                on_wait=lambda: self._log(
                    "Waiting for another tool's install to finish…"
                ),
            ):
                self._check_cancelled()
                self.store.environment_marker(self.tool.id).unlink(missing_ok=True)
                self._environment_started = True
                if self.runtime.remove_env(self.tool.id) != 0:
                    raise RuntimeError("Could not remove the tool environment")
                if self.runtime.exec(["mkdir", "-p", guest_env], self._log) != 0:
                    raise RuntimeError(
                        "Could not create the tool environment directory"
                    )
                args = build_sandbox(
                    self.runtime,
                    config,
                    binds=(
                        ("--bind", guest_env, target),
                        ("--bind", guest_pkgs, "/pkgs"),
                        ("--ro-bind", source, "/tmp/environment.yml"),
                    ),
                    env={"CONDA_PKGS_DIRS": "/pkgs"},
                    command=(
                        "set -euo pipefail; mamba env create --yes "
                        f"-f /tmp/environment.yml -p {shlex.quote(target)}"
                    ),
                )
                returncode = self._run_with_progress(
                    args, "Still installing the environment"
                )
                self._check_cancelled()
                if returncode != 0 and self._package_cache_corrupt():
                    self._log("Package cache looks corrupt; cleaning it and retrying…")
                    self._check_cancelled()
                    clean_result = self.runtime.clean_pkgs(
                        config, name=f"install-{self.tool.id}", on_line=self._log
                    )
                    self._check_cancelled()
                    if clean_result != 0:
                        raise self._raise_with_tail("Package cache cleanup failed")
                    if self.runtime.remove_env(self.tool.id) != 0:
                        raise RuntimeError("Could not remove the tool environment")
                    if self.runtime.exec(["mkdir", "-p", guest_env], self._log) != 0:
                        raise RuntimeError(
                            "Could not create the tool environment directory"
                        )
                    returncode = self._run_with_progress(
                        args, "Still installing the environment"
                    )
                    self._check_cancelled()
            if returncode != 0:
                raise self._raise_with_tail("Tool environment installation failed")
            self._log("Tool environment installed.")
            if self.tool.post_install:
                command = " ".join(self.tool.post_install.split())
                if len(command) > 300:
                    command = command[:297] + "..."
                self._log(f"Running post-install: {command}")
                args = build_sandbox(
                    self.runtime,
                    config,
                    binds=(("--bind", guest_env, target),),
                    command=(
                        "set -euo pipefail; source /opt/conda/bin/activate "
                        f"{shlex.quote(target)}; {self.tool.post_install}"
                    ),
                )
                returncode = self._run_with_progress(args, "Still running post-install")
                self._check_cancelled()
                if returncode != 0:
                    raise self._raise_with_tail("Post-install failed")
                self._log("Post-install finished.")
            self._check_cancelled()
            self.store.write_environment_marker(
                self.tool.id,
                {
                    "tool_id": self.tool.id,
                    "installed_at": datetime.now(UTC).isoformat(),
                },
            )
            self._environment_started = False
        finally:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)

    # -- events ------------------------------------------------------------

    def _run_with_progress(self, args: list[str], label: str) -> int:
        """Run a sandbox command, saying it is still going while it is.

        mamba is quiet for a minute and a tool's post-install may print nothing
        until it exits, which reads as a freeze; a line every few seconds shows
        the install is alive.
        """
        self._check_cancelled()
        stopped = threading.Event()
        started = time.monotonic()

        def beat() -> None:
            while not stopped.wait(self.heartbeat_seconds):
                elapsed = int(time.monotonic() - started)
                self._log(f"{label} ({elapsed}s)")

        thread = threading.Thread(target=beat, daemon=True)
        thread.start()
        try:
            return self.runtime.exec(args, self._log, name=f"install-{self.tool.id}")
        finally:
            stopped.set()
            thread.join(timeout=1.0)

    def _log(self, line: str) -> None:
        with self._lock:
            self._recent.append(line)
            try:
                with open(self.log_path, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                # The stream still shows the line even if the log cannot be
                # written (read-only data dir, full disk, ...).
                pass
        self.channel.publish_threadsafe({"type": "log", "line": line})

    def _package_cache_corrupt(self) -> bool:
        """Whether the last env create failed on a corrupt package cache."""
        with self._lock:
            recent = "\n".join(self._recent).lower()
        return (
            "json.exception.parse_error" in recent
            or "package cache may be corrupted" in recent
        )

    def _raise_with_tail(self, message: str) -> RuntimeError:
        """Wrap a failure with the recent install output so the reason is not
        swallowed: without it a mamba/conda error is invisible (mamba runs with
        --quiet and the dashboard only shows a bare "installation failed")."""
        with self._lock:
            tail = "\n".join(self._recent)
        return RuntimeError(f"{message}\n\n{tail}" if tail else message)

    def _publish_state(self, state: str) -> None:
        self.channel.publish_threadsafe({"type": "state", "state": state})
