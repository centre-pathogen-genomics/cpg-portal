"""The app-owned Linux runtime and its platform-specific transports."""

from __future__ import annotations

import codecs
import json
import ntpath
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any

from .filelock import exclusive_lock

if TYPE_CHECKING:
    from .config import RuntimeConfig


def _decode(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data[:100]:
        return data.decode("utf-16-le", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def _loader(root: str, arch: str) -> list[str]:
    if arch == "linux-arm64":
        triplet, loader = "aarch64-linux-gnu", "ld-linux-aarch64.so.1"
    elif arch == "linux-amd64":
        triplet, loader = "x86_64-linux-gnu", "ld-linux-x86-64.so.2"
    else:
        raise ValueError(f"Unsupported Linux runtime architecture: {arch}")
    library = f"{root}/usr/lib/{triplet}"
    return [f"{library}/{loader}", "--library-path", library, f"{root}/usr/bin/bwrap"]


def _report(
    platform_name: str,
    kind: str,
    blocking: str | None = None,
    error: str | None = None,
    instructions: str = "",
    actions: list[dict[str, str]] | None = None,
    download_url: str | None = None,
) -> dict[str, Any]:
    return {
        "platform": platform_name,
        "kind": kind,
        "ready": blocking is None,
        "blocking": blocking,
        "error": error,
        "instructions": instructions,
        "actions": actions or [],
        "download_url": download_url,
    }


class Runtime:
    kind = "host"

    def __init__(
        self,
        runtime_dir: Path,
        tools_dir: Path | None = None,
        *,
        runner: Callable[..., subprocess.CompletedProcess] | None = None,
    ) -> None:
        self.runtime_dir = Path(runtime_dir).absolute()
        self.tools_dir = Path(tools_dir).absolute() if tools_dir is not None else None
        self.state = str(self.runtime_dir / "state")
        self._runner = runner
        self._config: RuntimeConfig | None = None
        self._process_lock = threading.Lock()
        self._active: set[str] = set()
        self._cancelled: OrderedDict[str, float] = OrderedDict()

    def _environment(self) -> dict[str, str]:
        return os.environ.copy()

    def _command(self, argv: Sequence[str]) -> list[str]:
        return list(map(str, argv))

    def _run(
        self, argv: Sequence[str], *, timeout: float | None = 30
    ) -> subprocess.CompletedProcess:
        return (self._runner or subprocess.run)(
            list(map(str, argv)),
            capture_output=True,
            timeout=timeout,
            check=False,
            env=self._environment(),
        )

    def _probe(
        self, argv: Sequence[str], *, timeout: float | None = 30
    ) -> subprocess.CompletedProcess:
        try:
            return self._run(argv, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            return subprocess.CompletedProcess(list(argv), 1, b"", str(exc).encode())

    def _guest_probe(
        self, argv: Sequence[str], *, timeout: float | None = 30
    ) -> subprocess.CompletedProcess:
        return self._probe(self._command(argv), timeout=timeout)

    def _stream(
        self,
        argv: Sequence[str],
        on_line: Callable[[str], None],
        *,
        guest: bool = True,
    ) -> int:
        command = self._command(argv) if guest else list(map(str, argv))
        if self._runner is not None:
            result = self._probe(command, timeout=None)
            for line in _decode(result.stdout).splitlines():
                on_line(line)
            for line in _decode(result.stderr).splitlines():
                on_line(line)
            return result.returncode
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=self._environment(),
            )
        except OSError as exc:
            on_line(str(exc))
            return 1
        assert process.stdout is not None
        decoder = None
        prefix = b""
        pending = ""
        while chunk := process.stdout.read1(4096):
            if decoder is None:
                prefix += chunk
                if len(prefix) < 4:
                    continue
                if prefix.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
                    encoding = "utf-16"
                elif b"\x00" in prefix[:100]:
                    encoding = "utf-16-le"
                else:
                    encoding = "utf-8-sig"
                decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
                chunk, prefix = prefix, b""
            pending += decoder.decode(chunk)
            lines = pending.split("\n")
            pending = lines.pop()
            for line in lines:
                on_line(line.rstrip("\r"))
        if decoder is not None:
            pending += decoder.decode(b"", final=True)
        elif prefix:
            pending += _decode(prefix)
        if pending:
            on_line(pending.rstrip("\r"))
        process.stdout.close()
        return process.wait()

    def _prune_process_history(self) -> None:
        cutoff = time.monotonic() - 300
        while self._cancelled and (
            len(self._cancelled) > 1024 or next(iter(self._cancelled.values())) < cutoff
        ):
            self._cancelled.popitem(last=False)

    def reset_cancellation(self, *names: str) -> None:
        """Clear pending cancellations before starting a new named operation."""
        with self._process_lock:
            for name in names:
                self._cancelled.pop(name, None)

    def exec(
        self,
        argv: Sequence[str],
        on_line: Callable[[str], None],
        name: str | None = None,
    ) -> int:
        if name is None:
            return self._stream(argv, on_line)
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".", ".."):
            raise ValueError("Invalid process name")
        with self._process_lock:
            self._prune_process_history()
            if self._cancelled.pop(name, None) is not None:
                return 130
            if name in self._active:
                raise RuntimeError(f"Process {name} is already running")
            pidfile = f"{self.state}/pids/{name}"
            # Never signal a pidfile left by an earlier sidecar process.
            if (
                self._guest_probe(
                    ["rm", "-f", "--", pidfile, pidfile + ".cancel"]
                ).returncode
                != 0
            ):
                raise RuntimeError(f"Could not prepare process {name}")
            self._active.add(name)
        # The cancellation marker closes the race between the local launch
        # and the shell writing its guest PID. The shell becomes bwrap.
        script = 'echo $$ > "$1" || exit 1; test ! -f "$1.cancel" || exit 130; shift; exec "$@"'
        try:
            return self._stream(
                ["/bin/sh", "-c", script, "sh", pidfile, *argv], on_line
            )
        finally:
            with self._process_lock:
                self._guest_probe(["rm", "-f", "--", pidfile, pidfile + ".cancel"])
                self._active.remove(name)
                self._prune_process_history()

    def kill(self, name: str) -> int:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".", ".."):
            raise ValueError("Invalid process name")
        pidfile = f"{self.state}/pids/{name}"
        script = (
            'file=$1; touch "$file.cancel" || exit 1; test -f "$file" || exit 0; '
            'read -r pid < "$file"; case "$pid" in ""|*[!0-9]*) exit 1;; esac; '
            'starttime() { stat=$(cat "/proc/$1/stat") || return; stat=${stat##*) }; '
            'set -- $stat; shift 19; printf "%s" "$1"; }; '
            'started=$(starttime "$pid") || exit 0; '
            'kill -TERM "$pid" 2>/dev/null || exit 0; sleep 2; '
            'test -f "$file" || exit 0; read -r current < "$file"; '
            '[ "$current" = "$pid" ] && [ "$(starttime "$pid")" = "$started" ] '
            '&& kill -KILL "$pid" 2>/dev/null || :'
        )
        with self._process_lock:
            self._prune_process_history()
            if name not in self._active:
                self._cancelled.pop(name, None)
                self._cancelled[name] = time.monotonic()
                return 0
            return self._guest_probe(
                ["/bin/sh", "-c", script, "sh", pidfile], timeout=10
            ).returncode

    def guest_path(self, host_path: str | Path) -> str | None:
        return str(Path(host_path).resolve())

    def rootfs(self, config: RuntimeConfig) -> str:
        return f"{self.state}/rootfs/{config.sha256[:16]}"

    def bwrap(self, config: RuntimeConfig) -> list[str]:
        return _loader(self.rootfs(config), config.arch)

    def available(self) -> bool:
        return bool(self.diagnose()["ready"])

    def diagnose(self) -> dict[str, Any]:
        raise NotImplementedError

    def _running(self) -> bool:
        return True

    def _exists(self) -> bool:
        return True

    def _ensure_started(self, download_path: Path, log: Callable[[str], None]) -> None:
        pass

    def _start_existing(self, log: Callable[[str], None]) -> None:
        pass

    def start_if_installed(self, config: RuntimeConfig) -> bool:
        """Start an already-installed runtime, without importing or downloading."""
        with exclusive_lock(self.runtime_dir / ".runtime.lock"):
            if not self.installed(config):
                return False
            if not self._running():
                self._start_existing(lambda _line: None)
            return True

    def stop(self) -> int:
        return 0

    def _check(
        self,
        argv: Sequence[str],
        log: Callable[[str], None],
        what: str,
        *,
        name: str | None = None,
    ) -> None:
        if self.exec(argv, log, name=name) != 0:
            raise RuntimeError(f"Could not {what}")

    def installed(self, config: RuntimeConfig) -> bool:
        self._config = config
        if not self._running():
            return (
                self._exists()
                and (
                    self.runtime_dir / "rootfs" / (config.sha256[:16] + ".ok")
                ).is_file()
            )
        return (
            self._guest_probe(["test", "-f", self.rootfs(config) + ".ok"]).returncode
            == 0
        )

    def ensure(
        self,
        config: RuntimeConfig,
        download_path: str | Path,
        log: Callable[[str], None],
        *,
        name: str | None = None,
    ) -> None:
        self._config = config
        download_path = Path(download_path).absolute()
        with exclusive_lock(
            self.runtime_dir / ".runtime.lock",
            lambda: log("Waiting for the Linux runtime…"),
        ):
            self._ensure_started(download_path, log)
            guest_download = self.guest_path(download_path)
            if guest_download is None:
                raise RuntimeError(
                    f"Runtime download is not visible in Linux: {download_path}"
                )
            self._check(
                [
                    "mkdir",
                    "-p",
                    f"{self.state}/rootfs",
                    f"{self.state}/conda",
                    f"{self.state}/pkgs",
                    f"{self.state}/pids",
                ],
                log,
                "create runtime directories",
            )
            root = self.rootfs(config)
            marker = root + ".ok"
            if self._guest_probe(["test", "-f", marker]).returncode != 0:
                if self._remove(root) != 0:
                    raise RuntimeError("Could not remove the incomplete Linux runtime")
                self._check(
                    ["mkdir", "-p", root], log, "create the root filesystem directory"
                )
                self._check(
                    [
                        "tar",
                        "--no-same-owner",
                        "--no-same-permissions",
                        "--exclude=./dev/*",
                        "--exclude=dev/*",
                        "-xzf",
                        guest_download,
                        "-C",
                        root,
                    ],
                    log,
                    "extract the Linux runtime",
                    name=name,
                )
                self._check(["touch", marker], log, "mark the Linux runtime installed")
            if self.kind != "host":
                host_markers = self.runtime_dir / "rootfs"
                host_markers.mkdir(parents=True, exist_ok=True)
                (host_markers / (config.sha256[:16] + ".ok")).touch()
            if self.tools_dir is not None:
                self._gc_unlocked(self.tools_dir, keep_root=config.sha256[:16])

    def _remove(self, path: str) -> int:
        script = 'if [ -e "$1" ] || [ -L "$1" ]; then chmod -R u+w -- "$1" && rm -rf -- "$1"; fi'
        return self._guest_probe(
            ["/bin/sh", "-c", script, "sh", path], timeout=None
        ).returncode

    def env_installed(self, tool_id: str) -> bool:
        return (
            self._running()
            and self._guest_probe(
                ["test", "-d", f"{self.state}/conda/{tool_id}"]
            ).returncode
            == 0
        )

    def remove_env(self, tool_id: str) -> int:
        return self._remove(f"{self.state}/conda/{tool_id}")

    def clean_pkgs(
        self,
        config: RuntimeConfig,
        *,
        name: str | None = None,
        on_line: Callable[[str], None] | None = None,
    ) -> int:
        from .sandbox import build_sandbox

        cache = f"{self.state}/pkgs"
        args = build_sandbox(
            self,
            config,
            binds=[("--bind", cache, "/pkgs")],
            env={"CONDA_PKGS_DIRS": "/pkgs"},
            network=True,
            command="mamba clean --all --yes",
        )
        return self.exec(args, on_line or (lambda _line: None), name=name)

    def gc(self, tools_dir: str | Path) -> None:
        with exclusive_lock(self.runtime_dir / ".runtime.lock"):
            if self._running():
                self._gc_unlocked(Path(tools_dir))

    def _gc_unlocked(self, tools_dir: Path, keep_root: str | None = None) -> None:
        # If a pack cannot be read, keep all roots rather than deleting one
        # that the pack may still reference.
        tool_ids: set[str] = set()
        roots = {keep_root} if keep_root else set()
        roots_known = True
        if tools_dir.is_dir():
            for tool in tools_dir.iterdir():
                if not tool.is_dir():
                    continue
                tool_ids.add(tool.name)
                try:
                    pack = json.loads(
                        (tool / "pack" / "runner.json").read_text(encoding="utf-8")
                    )
                    digest = pack["runtime"]["sha256"]
                    if not isinstance(digest, str) or not re.fullmatch(
                        r"[0-9a-fA-F]{64}", digest
                    ):
                        raise ValueError("Invalid rootfs checksum")
                    roots.add(digest[:16].lower())
                except (OSError, ValueError, KeyError, TypeError):
                    roots_known = False
        for category, keep in (("conda", tool_ids), ("rootfs", roots)):
            if category == "rootfs" and not roots_known:
                continue
            directory = f"{self.state}/{category}"
            listing = self._guest_probe(
                [
                    "find",
                    directory,
                    "-mindepth",
                    "1",
                    "-maxdepth",
                    "1",
                    "-printf",
                    "%f\\n",
                ]
            )
            if listing.returncode != 0:
                continue
            for name in _decode(listing.stdout).splitlines():
                if category == "rootfs":
                    digest = name.removesuffix(".ok")
                    if not re.fullmatch(r"[0-9a-f]{16}", digest) or digest in keep:
                        continue
                elif name in keep or name in (".", ".."):
                    continue
                if self._remove(f"{directory}/{name}") == 0 and category == "rootfs":
                    (self.runtime_dir / "rootfs" / (digest + ".ok")).unlink(
                        missing_ok=True
                    )


class LimaRuntime(Runtime):
    kind = "lima"

    def __init__(
        self,
        runtime_dir: Path,
        tools_dir: Path | None = None,
        *,
        runner: Callable[..., subprocess.CompletedProcess] | None = None,
        binary: str | None = None,
    ) -> None:
        super().__init__(runtime_dir, tools_dir, runner=runner)
        self.state = "/var/lib/cpg"
        self.binary = binary or os.environ.get("CPG_RUNNER_LIMACTL", "limactl")

    def _environment(self) -> dict[str, str]:
        return {**os.environ, "LIMA_HOME": str(self.runtime_dir / "lima")}

    def _command(self, argv: Sequence[str]) -> list[str]:
        return [
            self.binary,
            "shell",
            "--workdir",
            "/",
            "cpg-runner",
            "--",
            *map(str, argv),
        ]

    def _status(self) -> str | None:
        result = self._probe([self.binary, "list", "--json", "cpg-runner"])
        if result.returncode != 0:
            return None
        for line in _decode(result.stdout).splitlines():
            try:
                value = json.loads(line)
                if isinstance(value, dict):
                    return (
                        str(value.get("status", value.get("Status", ""))).lower()
                        or None
                    )
            except ValueError:
                continue
        return None

    def _running(self) -> bool:
        return self._status() == "running"

    def _exists(self) -> bool:
        return self._status() is not None

    def stop(self) -> int:
        return self._probe([self.binary, "stop", "cpg-runner"], timeout=None).returncode

    def diagnose(self) -> dict[str, Any]:
        release = platform.mac_ver()[0]
        if release:
            try:
                if int(release.split(".")[0]) < 13:
                    return _report(
                        "mac",
                        self.kind,
                        "unsupported_os",
                        f"macOS {release} is not supported",
                        "CPG Runner requires macOS 13 or later.",
                    )
            except ValueError:
                pass
        if shutil.which(self.binary) is None:
            return _report(
                "mac",
                self.kind,
                "runtime_missing_binary",
                "The bundled limactl was not found or is not executable.",
                "Reinstall CPG Runner to restore the bundled Linux runtime.",
            )
        return _report("mac", self.kind)

    def guest_path(self, host_path: str | Path) -> str | None:
        path = Path(host_path).resolve()
        for shared in (Path.home().resolve(), Path("/Volumes").resolve()):
            if path == shared or shared in path.parents:
                return str(path)
        return None

    def _ensure_started(self, download_path: Path, log: Callable[[str], None]) -> None:
        status = self._status()
        if status is None:
            memory_result = self._probe(["sysctl", "-n", "hw.memsize"])
            try:
                gib = int(_decode(memory_result.stdout).strip()) // (2 * 1024**3)
            except ValueError:
                gib = 2
            memory = max(2, min(16, gib))
            template = Path(__file__).parent / "vm" / "cpg-vm.yaml"
            self.runtime_dir.joinpath("lima").mkdir(parents=True, exist_ok=True)
            # Memory and disk are in GiB.
            created = self._stream(
                [
                    self.binary,
                    "create",
                    "--name=cpg-runner",
                    "--tty=false",
                    f"--cpus={os.cpu_count() or 1}",
                    f"--memory={memory}",
                    "--disk=100",
                    str(template),
                ],
                log,
                guest=False,
            )
            if created != 0:
                raise RuntimeError("Could not create the Linux VM")
            status = "stopped"
        if status != "running":
            self._start_existing(log)

    def _start_existing(self, log: Callable[[str], None]) -> None:
        started = self._stream(
            [self.binary, "start", "--tty=false", "cpg-runner"], log, guest=False
        )
        if started != 0:
            raise RuntimeError("Could not start the Linux VM")


class WslRuntime(Runtime):
    kind = "wsl"

    def __init__(
        self,
        runtime_dir: Path,
        tools_dir: Path | None = None,
        *,
        runner: Callable[..., subprocess.CompletedProcess] | None = None,
        binary: str = "wsl.exe",
    ) -> None:
        super().__init__(runtime_dir, tools_dir, runner=runner)
        self.state = "/var/lib/cpg"
        self.binary = binary

    def _environment(self) -> dict[str, str]:
        return {**os.environ, "WSL_UTF8": "1"}

    def _as(self, user: str, argv: Sequence[str]) -> list[str]:
        # `--` would hand the joined command line to the distro's login shell,
        # which expands `$`, backticks and quotes a second time; `--exec`
        # passes argv through intact. The one `sh` keeps PATH lookup.
        return [
            self.binary,
            "-d",
            "cpg-runner",
            "-u",
            user,
            "--cd",
            "/",
            "--exec",
            "/bin/sh",
            "-c",
            'exec "$@"',
            "sh",
            *map(str, argv),
        ]

    def _command(self, argv: Sequence[str]) -> list[str]:
        return self._as("cpg", argv)

    def _distros(self, running: bool = False) -> set[str]:
        args = [self.binary, "-l", "-q"]
        if running:
            args.append("--running")
        result = self._probe(args)
        return {
            line.strip().lstrip("\ufeff")
            for line in _decode(result.stdout).splitlines()
            if line.strip()
        }

    def _running(self) -> bool:
        return "cpg-runner" in self._distros(running=True)

    def _exists(self) -> bool:
        return "cpg-runner" in self._distros()

    def stop(self) -> int:
        return self._probe(
            [self.binary, "--terminate", "cpg-runner"], timeout=None
        ).returncode

    def diagnose(self) -> dict[str, Any]:
        status = self._probe([self.binary, "--status"])
        if status.returncode != 0:
            error = (
                _decode(status.stderr).strip()
                or _decode(status.stdout).strip()
                or "WSL is unavailable."
            )
            return _report(
                "win",
                self.kind,
                "wsl_missing",
                error,
                "Install Windows Subsystem for Linux, then restart Windows and retry.",
                [{"id": "install-wsl", "label": "Install WSL"}],
                "https://learn.microsoft.com/windows/wsl/install",
            )
        # `wsl --status` exits 0 while printing "WSL2 is unable to start" when
        # the Virtual Machine Platform is off; its Host Compute Service is what
        # is missing, and no WSL 2 distro can start without it.
        if self._probe(["sc.exe", "query", "vmcompute"]).returncode != 0:
            return _report(
                "win",
                self.kind,
                "wsl_missing",
                "WSL 2 cannot start: the Virtual Machine Platform is not enabled.",
                "Enable the Virtual Machine Platform, restart Windows, then retry.",
                [{"id": "install-wsl", "label": "Enable WSL"}],
                "https://learn.microsoft.com/windows/wsl/install",
            )
        return _report("win", self.kind)

    def guest_path(self, host_path: str | Path) -> str | None:
        path = PureWindowsPath(ntpath.normpath(str(host_path)))
        drive = path.drive
        if not re.fullmatch(r"[a-zA-Z]:", drive) or not path.is_absolute():
            return None
        return f"/mnt/{drive[0].lower()}/" + "/".join(path.parts[1:])

    def bwrap(self, config: RuntimeConfig) -> list[str]:
        return ["/usr/bin/bwrap"]

    def _start_existing(self, log: Callable[[str], None]) -> None:
        result = self._guest_probe(["true"], timeout=None)
        if result.returncode != 0:
            raise RuntimeError("Could not start the Linux WSL runtime")

    def _ensure_started(self, download_path: Path, log: Callable[[str], None]) -> None:
        report = self.diagnose()
        if not report["ready"]:
            raise RuntimeError(report["error"] or "WSL 2 is not available")
        if "cpg-runner" not in self._distros():
            install_dir = self.runtime_dir / "wsl"
            install_dir.mkdir(parents=True, exist_ok=True)
            result = self._run(
                [
                    self.binary,
                    "--import",
                    "cpg-runner",
                    str(install_dir),
                    str(download_path),
                    "--version",
                    "2",
                ],
                timeout=None,
            )
            for line in (_decode(result.stdout) + _decode(result.stderr)).splitlines():
                log(line)
            if result.returncode != 0:
                # A half-registered distro would make the next attempt skip
                # the import.
                self._probe([self.binary, "--unregister", "cpg-runner"])
                raise RuntimeError("Could not import the Linux runtime into WSL")
        ready = self._probe(self._as("root", ["test", "-f", "/var/lib/cpg/.wsl-ready"]))
        if ready.returncode != 0:
            script = (
                "set -e; id -u cpg >/dev/null 2>&1 || useradd -m -u 1000 -s /bin/bash cpg; "
                "install -d -o cpg /var/lib/cpg; "
                "printf '[user]\\ndefault=cpg\\n[interop]\\nappendWindowsPath=false\\n' > /etc/wsl.conf; "
                "touch /var/lib/cpg/.wsl-ready; chown cpg /var/lib/cpg/.wsl-ready"
            )
            result = self._run(
                self._as("root", ["/bin/sh", "-c", script]), timeout=None
            )
            for line in (_decode(result.stdout) + _decode(result.stderr)).splitlines():
                log(line)
            if result.returncode != 0:
                raise RuntimeError("Could not configure the Linux WSL user")
            result = self._run([self.binary, "--terminate", "cpg-runner"], timeout=None)
            if result.returncode != 0:
                raise RuntimeError("Could not restart the Linux WSL runtime")
        sandbox = self._guest_probe(
            ["/usr/bin/bwrap", "--unshare-user", "--ro-bind", "/", "/", "true"]
        )
        if sandbox.returncode != 0:
            detail = _decode(sandbox.stderr).strip() or _decode(sandbox.stdout).strip()
            raise RuntimeError(f"bubblewrap cannot run in WSL: {detail}")


class HostRuntime(Runtime):
    kind = "host"

    def _system_bwrap(self) -> bool:
        return (
            Path("/usr/bin/bwrap").is_file()
            and self._probe(
                ["/usr/bin/bwrap", "--unshare-user", "--ro-bind", "/", "/", "true"]
            ).returncode
            == 0
        )

    def _fallback(self) -> list[str] | None:
        if self._config is not None:
            root = self.rootfs(self._config)
            if Path(root + ".ok").is_file():
                return _loader(root, self._config.arch)
        base = Path(self.state) / "rootfs"
        if base.is_dir():
            for marker in base.glob("*.ok"):
                root = str(marker)[:-3]
                for arch in ("linux-amd64", "linux-arm64"):
                    command = _loader(root, arch)
                    if Path(command[0]).is_file():
                        return command
        return None

    def diagnose(self) -> dict[str, Any]:
        if self._system_bwrap():
            return _report("linux", self.kind)
        fallback = self._fallback()
        if fallback is not None:
            probe = self._probe(
                [*fallback, "--unshare-user", "--ro-bind", "/", "/", "true"]
            )
        else:
            # Before the first download there is no bundled bwrap to probe.
            # unshare exercises the same kernel/user-namespace permission.
            unshare = shutil.which("unshare")
            if not unshare:
                return _report("linux", self.kind)
            probe = self._probe([unshare, "--user", "--map-root-user", "true"])
        if probe.returncode == 0:
            return _report("linux", self.kind)
        return _report(
            "linux",
            self.kind,
            "userns",
            _decode(probe.stderr).strip() or "User namespaces are unavailable.",
            "Enable unprivileged user namespaces or install bubblewrap. On Ubuntu 23.10 or later, run "
            "`sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0`, then retry.",
        )

    def bwrap(self, config: RuntimeConfig) -> list[str]:
        if self._system_bwrap():
            return ["/usr/bin/bwrap"]
        return _loader(self.rootfs(config), config.arch)


def make_runtime(
    runtime_dir: str | Path, tools_dir: str | Path | None = None
) -> Runtime:
    args = (Path(runtime_dir), Path(tools_dir) if tools_dir is not None else None)
    if sys.platform == "darwin":
        return LimaRuntime(*args)
    if sys.platform == "win32":
        return WslRuntime(*args)
    if sys.platform.startswith("linux"):
        return HostRuntime(*args)
    raise RuntimeError(f"Unsupported operating system: {sys.platform}")
